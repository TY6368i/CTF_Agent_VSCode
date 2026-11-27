"""Record supplied challenge material locally. The instance address is display metadata."""
import base64
import binascii
import hashlib
from html import unescape
from pathlib import Path
import re
import time
import uuid

from pydantic import BaseModel, ConfigDict, Field

from .dreamhack_files import MAX_FILE_BYTES, analyze_attachment

MAX_B64 = 4 * ((MAX_FILE_BYTES + 2) // 3)
MAX_BODY = MAX_B64 + 64 * 1024


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=150)
    category: str = Field(pattern='^(web|pwn|rev|misc)$')
    description: str = Field(default='', max_length=2000)
    connection_text: str = Field(default='', max_length=2000)
    filename: str = Field(default='', max_length=255)
    data_b64: str = Field(default='', max_length=MAX_B64)


def instance_label(raw):
    if not raw.strip():
        return '오프라인 자료', ''
    text = unescape(raw).replace('**', '').replace('`', '').strip()
    # Capture a whole host token. An invalid label must not turn into a
    # different hostname just because its suffix matches a regular expression.
    host_pattern = r'([a-z0-9_.-]+)'
    hosts = {h.lower() for h in re.findall(r'\bHost[ \t]*:[ \t]*' + host_pattern
                                           + r'(?=\s|:|$)', text, re.I)}
    ports = set()
    internal = set()
    for external, guest in re.findall(r'\bPort\s*:\s*(\d+)(?:/tcp)?(?:\s*(?:→|->)\s*(\d+)(?:/tcp)?)?', text, re.I):
        ports.add(int(external))
        if guest:
            internal.add(int(guest))
    for pattern in (r'(?<![^\s(<\[])(?:https?://)?' + host_pattern + r':(\d+)(?=[/\s)>\]?#]|$)',
                    r'\bnc[ \t]+' + host_pattern + r'[ \t]+(\d+)(?=\s|$)'):
        for host, port in re.findall(pattern, text, re.I):
            hosts.add(host.lower())
            ports.add(int(port))
    if len(hosts) > 1:
        raise ValueError('서로 다른 Host가 있습니다. 현재 인스턴스의 접속 정보 한 개만 붙여넣으세요.')
    if len(ports) > 1 or len(internal) > 1:
        raise ValueError('포트 값이 서로 다릅니다. 같은 인스턴스에서 복사한 접속 정보를 사용하세요.')
    if not hosts:
        raise ValueError('Host를 찾을 수 없습니다. 문제 페이지의 Host 줄과 Port 줄을 함께 복사해 주세요.')
    if not ports:
        raise ValueError('외부 포트가 없습니다. 문제 페이지의 Port 줄 또는 포트가 포함된 URL을 붙여넣으세요.')
    if any(not 1 <= p <= 65535 for p in ports | internal):
        raise ValueError('포트는 1에서 65535 사이의 숫자여야 합니다.')
    host = hosts.pop()
    if '.' not in host or len(host) > 253 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                              for part in host.split('.')):
        raise ValueError('호스트 이름을 확인해 주세요.')
    port = ports.pop()
    mapping = f'외부 {port}/tcp → 내부 {internal.pop()}/tcp' if internal else f'외부 포트 {port}'
    return f'{host}:{port}', mapping


def save_import(item, connect, artifact_root):
    title = item.title.strip()
    if not title:
        raise ValueError('문제 이름을 입력해 주세요.')
    if item.data_b64 and not item.filename:
        raise ValueError('첨부 파일 이름이 필요합니다.')
    target, mapping = instance_label(item.connection_text)
    started = time.time()
    try:
        data = base64.b64decode(item.data_b64, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('첨부를 읽을 수 없습니다. 파일을 다시 선택해 주세요.') from None
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('첨부 파일은 8 MiB 이하만 저장할 수 있습니다.')
    rows = analyze_attachment(item.filename, data) if item.filename else []
    run_id = uuid.uuid4().hex
    artifact_dir = Path(artifact_root) / run_id
    artifact_path = artifact_dir / item.filename if item.filename else None
    digest = hashlib.sha256(data).hexdigest() if artifact_path else None
    if artifact_path:
        artifact_dir.mkdir(parents=True, exist_ok=False)
        try:
            with artifact_path.open('xb') as handle:
                handle.write(data)
        except Exception:
            artifact_dir.rmdir()
            raise
    candidates = {}
    try:
      with connect() as con:
        def event(kind, step, output, reason):
            cur = con.execute("""INSERT INTO events(run_id,at,kind,status,step,environment,output,reason)
                VALUES(?,?,?,'success',?,'system',?,?)""", (run_id,time.time(),kind,step,output,reason))
            return cur.lastrowid

        con.execute("""INSERT INTO runs(id,title,category,target,started_at,time_limit_seconds,source,state)
            VALUES(?,?,?,?,?,0,'attachment','completed')""", (run_id,title,item.category,target,started))
        if artifact_path:
            con.execute("""INSERT INTO dreamhack_import_artifacts
                (import_id,original_name,stored_name,sha256,size)
                VALUES(?,?,?,?,?)""", (run_id,item.filename,item.filename,digest,len(data)))
        event('decision', '문제 정보 등록', item.description, ' · '.join(filter(None, (target,mapping))))
        for row in rows:
            output = [f"이름: {row['name']}", f"형식: {row['kind']} · {row['size']} bytes",
                      f"SHA-256: {row['sha256']}"]
            for hit in row['candidates']:
                output.append(f"byte {hit['offset']}: {hit['value']}")
            event_id = event('result', '첨부 파일 관찰', '\n'.join(output), row['note'])
            for hit in row['candidates']:
                candidates.setdefault(hit['value'], []).append((event_id,hit['offset']))
        if candidates:
            single = len(candidates) == 1
            con.execute('UPDATE runs SET candidate=?, verdict=? WHERE id=?',
                        (next(iter(candidates)) if single else None,
                         'candidate' if single else 'multiple_candidates', run_id))
            evidence = [f'{value} · 이벤트 #{ident}, byte {offset}' for value, hits in candidates.items()
                        for ident, offset in hits]
            event('verification', '첨부에서 관찰한 미검증 후보', '\n'.join(evidence), '파일 바이트 일치 · 플랫폼 채점 전')
        summary = f'파일 관찰 {len(rows)}건 · 미검증 후보 {len(candidates)}종' if rows else '첨부 없이 문제 정보만 저장했습니다.'
        event('result', '자료 기록 완료', '', summary)
    except Exception:
        if artifact_path:
            artifact_path.unlink(missing_ok=True)
            artifact_dir.rmdir()
        raise
    return {'id': run_id, 'artifacts': len(rows), 'candidates': len(candidates),
            'target': target, 'port_mapping': mapping}


def resolve_import_artifact(import_id, connect, artifact_root):
    """Return an app-owned, byte-verified upload for a saved import ID."""
    if not isinstance(import_id, str) or not re.fullmatch(r'[0-9a-f]{32}', import_id):
        raise ValueError('올바른 가져오기 ID가 필요합니다.')
    with connect() as con:
        run = con.execute("SELECT id,title,category,target,source FROM runs WHERE id=?", (import_id,)).fetchone()
        if run is None or run['source'] != 'attachment':
            raise ValueError('저장된 Dreamhack 문제 기록을 찾을 수 없습니다.')
        row = con.execute("""SELECT original_name,stored_name,sha256,size
            FROM dreamhack_import_artifacts WHERE import_id=?""", (import_id,)).fetchone()
    result = {'id': import_id, 'title': run['title'], 'category': run['category'],
              'target': run['target'], 'path': None, 'filename': None, 'sha256': None}
    if row is None:
        return result
    root = Path(artifact_root).resolve()
    parent = (root / import_id).resolve()
    path = (parent / row['stored_name']).resolve()
    if parent.parent != root or path.parent != parent or not path.is_file():
        raise ValueError('저장된 문제 파일 경로가 올바르지 않습니다.')
    if path.stat().st_size != row['size'] or row['size'] > MAX_FILE_BYTES:
        raise ValueError('저장된 문제 파일의 크기가 변경되었습니다.')
    if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
        raise ValueError('저장된 문제 파일의 내용이 변경되었습니다.')
    result.update(path=str(path), filename=row['original_name'], sha256=row['sha256'])
    return result
