"""Store observations of the bundled site, separate from agent runs and grading."""

from datetime import datetime, timedelta
import http.client
import json
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool

from desktop_agent.protocol import unique_pairs
from lab.site import collect_local_exercise


MAX_IMPORT_BYTES = 32 * 1024
EXPECTED = {'/': 200, '/health': 200, '/staff': 403, '/missing': 404}
local_capture = Lock()


class ReportFields(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True,
                              allow_inf_nan=False)


class Observation(ReportFields):
    path: str = Field(min_length=1, max_length=32)
    expected_status: int
    status: int = Field(ge=100, le=599)
    elapsed_ms: float = Field(ge=0, le=120_000)


class ScenarioEvent(ReportFields):
    label: str = Field(min_length=1, max_length=100)
    detail: str = Field(min_length=1, max_length=500)


class ExerciseReport(ReportFields):
    version: Literal['lab-exercise/v1'] = Field(alias='schema')
    id: str = Field(min_length=36, max_length=36)
    started_at: str = Field(min_length=20, max_length=40)
    site: str = Field(min_length=1, max_length=100)
    scenario: Literal['normal', 'maintenance'] | None = None
    observations: list[Observation] = Field(min_length=4, max_length=4)
    scenario_events: list[ScenarioEvent] = Field(max_length=24)

    @field_validator('id')
    @classmethod
    def canonical_id(cls, value):
        return str(UUID(value))

    @field_validator('started_at')
    @classmethod
    def utc_timestamp(cls, value):
        normalized = value[:-1] + '+00:00' if value.endswith('Z') else value
        instant = datetime.fromisoformat(normalized)
        if instant.utcoffset() != timedelta(0) or value[10] != 'T':
            raise ValueError('측정 시각에는 UTC 날짜와 시간이 필요합니다.')
        return instant.isoformat()

    @field_validator('observations')
    @classmethod
    def fixed_checks(cls, rows):
        if {row.path: row.expected_status for row in rows} != EXPECTED:
            raise ValueError('예제 사이트의 네 경로와 예상 응답을 확인하세요.')
        return rows


def save_report(report, origin, connect):
    data = report.model_dump(by_alias=True, exclude_none=True)
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)
    # Depending on permissions and retention, a user may import a JSON copy of
    # a previous local capture. A duplicate must keep the original provenance.
    with connect() as con:
        con.execute("""INSERT INTO lab_reports(id, started_at, site, origin, payload)
                       VALUES(?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                    (data['id'], data['started_at'], data['site'], origin, payload))
        row = con.execute('SELECT origin, payload FROM lab_reports WHERE id=?',
                          (data['id'],)).fetchone()
        if payload != row['payload']:
            raise HTTPException(409, '같은 ID로 다른 내용의 실습 기록이 이미 있습니다.')
        return {'origin': row['origin'], 'report': data}


def _capture(connect, scenario):
    if not local_capture.acquire(blocking=False):
        raise HTTPException(409, '로컬 실습을 측정 중입니다.')
    try:
        try:
            report = ExerciseReport.model_validate(collect_local_exercise(scenario=scenario))
        except (OSError, http.client.HTTPException) as exc:
            raise HTTPException(503, '예제 사이트의 HTTP 측정을 마치지 못했습니다.') from exc
        return save_report(report, 'local', connect)
    finally:
        local_capture.release()


def report_routes(connect, authorize):
    routes = APIRouter(prefix='/api/lab', dependencies=[Depends(authorize)])

    @routes.get('/example')
    def example():
        path = Path(__file__).resolve().parents[1] / 'examples' / 'lab-vm-report.json'
        report = ExerciseReport.model_validate_json(path.read_bytes())
        return {'origin': 'example', 'report': report.model_dump(by_alias=True, exclude_none=True)}

    @routes.get('/reports')
    def list_reports():
        with connect() as con:
            rows = con.execute("""SELECT id, started_at, site, origin FROM lab_reports
                                  ORDER BY rowid DESC LIMIT 100""")
            return [dict(row) for row in rows]

    @routes.get('/reports/{report_id}')
    def read_report(report_id: UUID):
        with connect() as con:
            row = con.execute('SELECT origin, payload FROM lab_reports WHERE id=?',
                              (str(report_id),)).fetchone()
            if not row:
                raise HTTPException(404, '실습 기록을 찾을 수 없습니다.')
            return {'origin': row['origin'], 'report': json.loads(row['payload'])}

    @routes.post('/local')
    async def local(request: Request, scenario: Literal['normal', 'maintenance'] = 'normal'):
        if any(key != 'scenario' for key in request.query_params) or len(request.query_params.getlist('scenario')) > 1:
            raise HTTPException(422, '로컬 측정에는 하나의 시나리오만 지정할 수 있습니다.')
        async for chunk in request.stream():
            if chunk:
                raise HTTPException(422, '로컬 측정은 요청 본문 없이 시작합니다.')
        return await run_in_threadpool(_capture, connect, scenario)

    @routes.post('/import')
    async def import_report(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_IMPORT_BYTES:
                raise HTTPException(413, '실습 JSON은 32 KiB까지 가져올 수 있습니다.')
            body.extend(chunk)
        try:
            report = ExerciseReport.model_validate(
                json.loads(body.decode('utf-8-sig'), object_pairs_hook=unique_pairs))
            # JSON escapes can encode invalid Unicode (e.g. an unpaired surrogate).
            report.model_dump_json()
        except (ValueError, RecursionError) as exc:
            raise HTTPException(422, 'lab-exercise/v1 보고서의 형식과 관찰값을 확인하세요.') from exc
        return await run_in_threadpool(save_report, report, 'vm_import', connect)

    return routes
