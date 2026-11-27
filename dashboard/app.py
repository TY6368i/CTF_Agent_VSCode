import os
import re
import sqlite3
import time
import uuid
import secrets
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from fastapi import Header
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .dreamhack_import import ImportRequest, MAX_BODY, save_import, resolve_import_artifact as _resolve_import_artifact
from .lab_reports import report_routes
from lab.site import portal_html, portal_resource

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("CTF_DB_PATH", str(Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'JevDesktopAgent' / 'ctf_agent.sqlite3')))
app = FastAPI(title="CTF Agent Control Center")
app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
CONTROL_TOKEN = secrets.token_urlsafe(32)
control_handler = None
control_state = {'selected_folder': '', 'selected_kind': '', 'image_names': [],
                 'reference_names': [],
                 'ctf_target': '', 'chat_messages': [], 'busy': False,
                 'goal_dialog': {'status': 'idle', 'mode': 'goal', 'goal': '', 'seconds': None,
                                 'remaining_seconds': None, 'pending_message': ''}}


@contextmanager
def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
          target TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'created',
          started_at REAL NOT NULL, time_limit_seconds INTEGER NOT NULL,
          candidate TEXT, verdict TEXT NOT NULL DEFAULT 'none', verification_source TEXT,
          verification_evidence TEXT, source TEXT NOT NULL DEFAULT 'unknown'
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL REFERENCES runs(id),
          at REAL NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL, step TEXT NOT NULL,
          environment TEXT NOT NULL, command TEXT, output TEXT, exit_code INTEGER,
          reason TEXT NOT NULL, duration_seconds REAL, stderr TEXT, next_plan TEXT,
          error_type TEXT
        );
        CREATE TABLE IF NOT EXISTS knowledge (
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT NOT NULL,
          tags TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL,
          source_run_id TEXT
        );
        CREATE TABLE IF NOT EXISTS lab_reports (
          id TEXT PRIMARY KEY, started_at TEXT NOT NULL, site TEXT NOT NULL,
          origin TEXT NOT NULL CHECK(origin IN ('local','vm_import')), payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dreamhack_import_artifacts (
          import_id TEXT PRIMARY KEY REFERENCES runs(id),
          original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
          sha256 TEXT NOT NULL, size INTEGER NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(title, tags, content, content='knowledge', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge BEGIN
          INSERT INTO knowledge_fts(rowid,title,tags,content) VALUES(new.id,new.title,new.tags,new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge BEGIN
          INSERT INTO knowledge_fts(knowledge_fts,rowid,title,tags,content) VALUES('delete',old.id,old.title,old.tags,old.content);
        END;
        """)
        columns = {row['name'] for row in con.execute('PRAGMA table_info(events)')}
        for name, kind in (('duration_seconds', 'REAL'), ('stderr', 'TEXT'),
                           ('next_plan', 'TEXT'), ('error_type', 'TEXT')):
            if name not in columns:
                con.execute(f'ALTER TABLE events ADD COLUMN {name} {kind}')
        if 'source' not in {row['name'] for row in con.execute('PRAGMA table_info(runs)')}:
            con.execute("ALTER TABLE runs ADD COLUMN source TEXT NOT NULL DEFAULT 'unknown'")
        if 'source_run_id' not in {row['name'] for row in con.execute('PRAGMA table_info(knowledge)')}:
            con.execute('ALTER TABLE knowledge ADD COLUMN source_run_id TEXT')
        con.execute('CREATE UNIQUE INDEX IF NOT EXISTS knowledge_source_run_id '
                    'ON knowledge(source_run_id)')


init_db()


class RunCreate(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    category: str = Field(default="web", pattern="^(web|pwn|rev|misc)$")
    target: str = Field(default="authorized-lab", min_length=1, max_length=150)
    time_limit_seconds: int = Field(default=1200, ge=0, le=86400)


class EventCreate(BaseModel):
    kind: str = Field(pattern="^(analysis|command|result|error|decision|verification)$")
    status: str = Field(pattern="^(pending|running|success|failed|blocked)$")
    step: str = Field(min_length=1, max_length=100)
    environment: str = Field(default="windows", pattern="^(windows|kali|codex|system|knowledge)$")
    command: str | None = Field(default=None, max_length=2000)
    output: str | None = Field(default=None, max_length=12000)
    exit_code: int | None = None
    reason: str = Field(default="", max_length=2000)
    duration_seconds: float | None = Field(default=None, ge=0)
    stderr: str | None = Field(default=None, max_length=12000)
    next_plan: str | None = Field(default=None, max_length=2000)
    error_type: str | None = Field(default=None, max_length=100)


class Candidate(BaseModel):
    candidate: str = Field(min_length=1, max_length=500)
    evidence_event_ids: list[int] = Field(min_length=1)


class Verification(BaseModel):
    passed: bool
    source: str = Field(min_length=3, max_length=200)
    evidence: str = Field(min_length=3, max_length=2000)


class KnowledgeCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(pattern="^(web|pwn|rev|misc)$")
    tags: str = Field(default="", max_length=300)
    content: str = Field(min_length=1, max_length=30000)


def get_run(con, run_id):
    row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Run not found")
    return row


def editable_run(con, run_id):
    row = get_run(con, run_id)
    if row['source'] == 'attachment':
        raise HTTPException(409, '첨부 관찰 기록은 읽기 전용입니다.')
    return row


@app.post('/api/dreamhack/import', status_code=201)
async def import_dreamhack(request: Request, x_ctf_token: str = Header(default='')):
    if not secrets.compare_digest(x_ctf_token, CONTROL_TOKEN):
        raise HTTPException(403, '대시보드를 새로고침한 뒤 다시 시도해 주세요.')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413, '첨부는 8 MiB까지 지원합니다.')
        body.extend(chunk)
    try:
        item = ImportRequest.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, '문제 이름, 유형 및 첨부 크기를 확인해 주세요.') from None
    try:
        return await run_in_threadpool(save_import, item, connect, DB.parent / 'dreamhack_imports')
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/")
def home():
    page = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')
    return HTMLResponse(page.replace('__CONTROL_TOKEN__', CONTROL_TOKEN))


@app.get('/lab', response_class=HTMLResponse)
def lab_view():
    page = (ROOT / 'static' / 'lab.html').read_text(encoding='utf-8')
    return HTMLResponse(page.replace('__CONTROL_TOKEN__', CONTROL_TOKEN),
                        headers={'Cache-Control': 'no-store'})


@app.get('/lab/site/', response_class=HTMLResponse)
def lab_site_preview():
    return HTMLResponse(portal_html(report_link='/lab', report_label='실습 대시보드 열기'))


@app.get('/lab/site/{resource}')
def lab_site_resource(resource: str):
    status, body, media_type = portal_resource('/' + resource)
    return Response(body, status_code=status, headers={'Content-Type': media_type})


def require_lab_token(x_ctf_token: str = Header(default='')):
    if not x_ctf_token.isascii() or not secrets.compare_digest(x_ctf_token, CONTROL_TOKEN):
        raise HTTPException(403, '대시보드를 새로고침한 뒤 다시 시도해 주세요.')


app.include_router(report_routes(connect, require_lab_token))


class ControlRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str = Field(pattern='^(select_folder|select_file|select_image|select_reference|start|start_import|stop|dialog_start|dialog_pause|dialog_resume|dialog_end)$')
    goal: str = Field(default='', max_length=4000)
    import_id: str | None = Field(default=None, pattern='^[0-9a-f]{32}$')
    mode: str | None = Field(default=None, pattern='^(goal|timed)$')
    minutes: int | None = Field(default=None, strict=True, ge=1, le=20)


@app.get('/api/control/state')
def get_control_state(response: Response, x_ctf_token: str = Header(default='')):
    response.headers['Cache-Control'] = 'no-store'
    state = control_state.copy()
    if not x_ctf_token.isascii() or not secrets.compare_digest(x_ctf_token, CONTROL_TOKEN):
        state.pop('chat_messages', None)
        state.pop('goal_dialog', None)
    return {**state, 'controller_connected': control_handler is not None}


def _dialog_payload(item, state):
    status = state['goal_dialog']['status']
    goal = item.goal.strip()
    if any(ord(c) < 32 and c not in '\n\r\t' for c in goal):
        raise HTTPException(422, '메시지에 표시할 수 없는 문자가 있습니다.')
    if item.action != 'dialog_pause' and state['busy']:
        raise HTTPException(409, '현재 답변이 끝난 뒤 시도하세요.')
    if item.action == 'dialog_start':
        if status not in ('idle', 'completed'):
            raise HTTPException(409, '현재 목표를 종료한 뒤 새 목표를 시작하세요.')
        if not goal or not item.mode:
            raise HTTPException(422, '목표와 진행 방식을 선택하세요.')
        if (item.mode == 'timed') != (item.minutes is not None):
            raise HTTPException(422, '시간 지정 모드에서는 1~20분을 입력하세요.')
    elif item.action == 'dialog_resume':
        if status not in ('active', 'paused', 'expired'):
            raise HTTPException(409, '이어갈 대화 목표가 없습니다.')
        if item.mode is not None or (status == 'expired') != (item.minutes is not None):
            raise HTTPException(422, '만료된 대화를 재개하려면 연장할 시간을 입력하세요.')
    else:
        if goal or item.mode is not None or item.minutes is not None:
            raise HTTPException(422, '이 동작에는 추가 입력이 필요하지 않습니다.')
        if item.action == 'dialog_pause' and status != 'active':
            raise HTTPException(409, '진행 중인 대화만 일시정지할 수 있습니다.')
        if item.action == 'dialog_end' and status == 'idle':
            raise HTTPException(409, '종료할 대화 목표가 없습니다.')
    return {'goal': goal, 'mode': item.mode, 'minutes': item.minutes}


@app.post('/api/control')
def control(item: ControlRequest, x_ctf_token: str = Header(default='')):
    if not x_ctf_token.isascii() or not secrets.compare_digest(x_ctf_token, CONTROL_TOKEN):
        raise HTTPException(403, 'Invalid control token')
    if control_handler is None:
        raise HTTPException(503, 'Desktop controller unavailable')
    if item.action == 'start_import':
        if not item.import_id:
            raise HTTPException(422, '저장된 문제 기록 ID가 필요합니다.')
        if control_state['busy']:
            raise HTTPException(409, '현재 작업이 끝난 뒤 시작해 주세요.')
        try:
            from desktop_agent.ctf_agent import parse_dreamhack_command
            target, _ = parse_dreamhack_command(item.goal.strip())
            imported = resolve_import_artifact(item.import_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if imported['target'] != target:
            raise HTTPException(422, '저장된 문제의 인스턴스 주소와 시작 주소가 다릅니다.')
        control_handler('start_import', {'goal': item.goal.strip(), 'import_id': item.import_id})
        return {'queued': True}
    if item.action.startswith('dialog_'):
        control_handler(item.action, _dialog_payload(item, control_state))
        return {'queued': True}
    if item.action == 'start':
        goal = item.goal.strip()
        if not goal:
            raise HTTPException(422, '메시지를 입력해 주세요.')
        if goal.startswith('/') and goal.split(maxsplit=1)[0] not in (
                '/드림핵', '/ctf', '/ignite', '/웹점검', '/무결성점검', '/계속', '/점검', '/칼리점검'):
            raise HTTPException(422, '이 명령은 Windows 작업창에서 입력해 주세요.')
        if control_state['busy']:
            raise HTTPException(409, '현재 작업이 끝난 뒤 메시지를 보내 주세요.')
    control_handler(item.action, item.goal)
    return {'queued': True}


def resolve_import_artifact(import_id: str):
    return _resolve_import_artifact(import_id, connect, DB.parent / 'dreamhack_imports')


@app.get("/api/runs")
def runs():
    with connect() as con:
        # Keep the most recent agent session visible even after many manual records.
        rows = con.execute("""SELECT * FROM runs WHERE id IN
            (SELECT id FROM runs ORDER BY started_at DESC, rowid DESC LIMIT 100)
            OR id=(SELECT id FROM runs WHERE source='agent' ORDER BY started_at DESC, rowid DESC LIMIT 1)
            ORDER BY started_at DESC, rowid DESC""").fetchall()
        return [dict(r) for r in rows]


@app.post("/api/runs", status_code=201)
def create_run(item: RunCreate):
    return insert_run(item, 'manual')


def insert_run(item, source, run_id=None):
    run_id = run_id or uuid.uuid4().hex[:12]
    with connect() as con:
        con.execute("INSERT INTO runs(id,title,category,target,started_at,time_limit_seconds,source) VALUES(?,?,?,?,?,?,?)",
                    (run_id,item.title,item.category,item.target,time.time(),item.time_limit_seconds,source))
        return dict(get_run(con,run_id))


@app.get("/api/runs/{run_id}")
def run_details(run_id: str):
    with connect() as con:
        row = get_run(con,run_id)
        events = con.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
        return {**dict(row), "events":[dict(x) for x in events]}


@app.post("/api/runs/{run_id}/events", status_code=201)
def create_event(run_id: str, event: EventCreate):
    return record_event(run_id, event)


def record_event(run_id, event, *, from_worker=False):
    with connect() as con:
        run = editable_run(con,run_id)
        if run["state"] in ("verified", "stopped", "timed_out"):
            raise HTTPException(409,"Run is closed")
        elapsed = time.time() - run["started_at"]
        if not from_worker and run["time_limit_seconds"] and elapsed > run["time_limit_seconds"]:
            con.execute("UPDATE runs SET state='timed_out' WHERE id=?",(run_id,))
            raise HTTPException(409,"Time limit exceeded")
        state = "running"
        if event.status == "blocked":
            state = "blocked"
        cur = con.execute("""INSERT INTO events(run_id,at,kind,status,step,environment,command,output,exit_code,reason,duration_seconds,stderr,next_plan,error_type)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(run_id,time.time(),event.kind,event.status,event.step,event.environment,
          event.command,event.output,event.exit_code,event.reason,event.duration_seconds,event.stderr,event.next_plan,event.error_type))
        con.execute("UPDATE runs SET state=? WHERE id=?",(state,run_id))
        return {"id":cur.lastrowid,"state":state}


@app.post("/api/runs/{run_id}/validate")
def save_candidate(run_id: str, candidate: Candidate):
    with connect() as con:
        run = editable_run(con,run_id)
        if run["state"] in ("verified", "stopped", "timed_out"):
            raise HTTPException(409,"Run is closed")
        matched = con.execute("SELECT id FROM events WHERE run_id=? AND id IN (%s)" % ",".join("?"*len(candidate.evidence_event_ids)),
                              (run_id,*candidate.evidence_event_ids)).fetchall()
        if len(matched) != len(set(candidate.evidence_event_ids)):
            raise HTTPException(422,"Evidence event does not belong to run")
        con.execute("UPDATE runs SET candidate=?, verdict='candidate', state='awaiting_verification' WHERE id=?",
                    (candidate.candidate,run_id))
        return {"verdict":"candidate", "message":"Not independently verified"}


class RunClose(BaseModel):
    state: str = Field(pattern="^(completed|stopped|timed_out|blocked|error)$")
    reason: str = Field(default="", max_length=2000)


@app.post('/api/runs/{run_id}/close')
def close_run(run_id: str, item: RunClose):
    with connect() as con:
        run = editable_run(con, run_id)
        if run['state'] in ('verified', 'stopped', 'timed_out'):
            raise HTTPException(409, 'Run is closed')
        con.execute('UPDATE runs SET state=? WHERE id=?', (item.state, run_id))
        return {'id': run_id, 'state': item.state}


@app.post("/api/runs/{run_id}/verification")
def verify_run(run_id: str, item: Verification):
    with connect() as con:
        run = editable_run(con,run_id)
        if run["verdict"] != "candidate":
            raise HTTPException(409,"No candidate to verify")
        if run["state"] in ("verified", "stopped", "timed_out"):
            raise HTTPException(409,"Run is closed")
        verdict = "verified" if item.passed else "rejected"
        state = "verified" if item.passed else "running"
        con.execute("UPDATE runs SET verdict=?,state=?,verification_source=?,verification_evidence=? WHERE id=?",
                    (verdict,state,item.source,item.evidence,run_id))
        return {"verdict":verdict,"source":item.source,"state":state}


@app.post("/api/knowledge", status_code=201)
def add_knowledge(item: KnowledgeCreate):
    with connect() as con:
        cur = con.execute("INSERT INTO knowledge(title,category,tags,content,created_at) VALUES(?,?,?,?,?)",
                          (item.title,item.category,item.tags,item.content,time.time()))
        return {"id":cur.lastrowid}


def add_run_knowledge(run_id: str, item: KnowledgeCreate):
    """Save one derived KB note per run, even if finish is called twice."""
    with connect() as con:
        get_run(con, run_id)
        con.execute("""INSERT INTO knowledge
            (title,category,tags,content,created_at,source_run_id)
            VALUES(?,?,?,?,?,?) ON CONFLICT(source_run_id) DO NOTHING""",
            (item.title,item.category,item.tags,item.content,time.time(),run_id))
        row = con.execute('SELECT id FROM knowledge WHERE source_run_id=?', (run_id,)).fetchone()
        return {'id': row['id']}


@app.get("/api/knowledge")
def search_knowledge(q: str = "", category: str = ""):
    with connect() as con:
        if not q.strip():
            rows = con.execute("SELECT * FROM knowledge WHERE (?='' OR category=?) ORDER BY id DESC LIMIT 30",
                               (category,category)).fetchall()
        else:
            # FTS input is tokenized and safely quoted to avoid user-supplied query operators.
            tokens = re.findall(r"[\w가-힣]+", q, flags=re.UNICODE)[:10]
            if not tokens:
                return []
            expression = " OR ".join('"'+tok.replace('"','')+'"' for tok in tokens)
            rows = con.execute("""SELECT k.* FROM knowledge k JOIN knowledge_fts f ON f.rowid=k.id
                WHERE knowledge_fts MATCH ? AND (?='' OR k.category=?) ORDER BY bm25(knowledge_fts) LIMIT 30""",
                (expression,category,category)).fetchall()
        return [dict(r) for r in rows]


@app.post("/api/demo")
def demo():
    r = insert_run(RunCreate(title="DEMO · Web CTF 분석",category="web",target="demo-only"), 'demo')
    rid = r["id"]
    for e in [
        EventCreate(kind="analysis",status="success",step="문제 폴더 분석",environment="codex",reason="문제 유형과 파일 구조 파악"),
        EventCreate(kind="command",status="success",step="파일 형식 확인",environment="kali",command="file challenge",output="ELF 64-bit LSB executable",exit_code=0,reason="기본 정보 수집"),
        EventCreate(kind="decision",status="running",step="다음 분석 계획",environment="codex",reason="보호 기법 확인 필요"),
    ]:
        create_event(rid,e)
    return {"run_id":rid,"demo":True}
