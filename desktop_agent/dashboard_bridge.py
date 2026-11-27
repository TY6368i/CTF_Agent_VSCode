"""Best-effort observation sink. Dashboard failures never drive execution."""
from collections import Counter
import json
from pathlib import Path
import re


_KNOWN_TOOLS = {'python', 'python3', 'objdump', 'readelf', 'strings', 'r2',
                'radare2', 'gdb', 'gcc', 'curl', 'nc', 'ncat', 'ssh', 'file',
                'grep', 'rg', 'cat', 'xxd', 'hexdump', 'od', 'sed'}


def _safe_reason(value, limit=320):
    """Keep a short hypothesis while removing common secret and target forms."""
    if not isinstance(value, str):
        return ''
    text = value[:2000]
    text = re.sub(r'\b[\w.-]{1,32}\{[^}\n]{0,256}\}', '[Flag 숨김]', text)
    text = re.sub(r'(?i)\b(?:Bearer|Basic)\s+\S+', '[인증 정보 숨김]', text)
    text = re.sub(r'(?i)\b(?:--)?(?:password|passwd|token|secret|api[_-]?key|authorization)'
                  r'\s*(?:[:=]\s*|\s+)\S+', '[인증 정보 숨김]', text)
    text = re.sub(r'(?i)\b(?:AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{12,})\b',
                  '[인증 정보 숨김]', text)
    text = re.sub(r'(?i)https?://\S+', '[주소 숨김]', text)
    text = re.sub(r'(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?\b', '[호스트 숨김]', text)
    text = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b', '[주소 숨김]', text)
    text = re.sub(r'(?i)\b[A-Z]:\\\S+|/(?:home|Users|tmp)/\S+', '[경로 숨김]', text)
    text = re.sub(r'\b[A-Za-z0-9+/_=-]{28,}\b', '[긴 토큰 숨김]', text)
    return ' '.join(text.split())[:limit]


def _safe_title(value):
    return _safe_reason(str(value), 150) or '미완료 실행'


def _recent_unique(items, limit):
    seen, latest = set(), []
    for item in reversed(items):
        if item not in seen:
            seen.add(item)
            latest.append(item)
        if len(latest) == limit:
            break
    return list(reversed(latest))


def _tool_name(command):
    """Record only a known executable name, never raw commands or arguments."""
    if not isinstance(command, str):
        return '기타'
    match = re.match(r'\s*([\w./\\-]+)', command)
    if not match:
        return '기타'
    name = Path(match.group(1).replace('\\', '/')).name.lower()
    return name if name in _KNOWN_TOOLS else '기타'


def _failure_type(row):
    value = row['error_type'] or ''
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', value):
        return value
    observed = ' '.join(str(row[key] or '') for key in ('reason', 'stderr', 'output')).lower()
    for phrase, label in (('mte tag mismatch', 'mte_tag_mismatch'),
                          ('timed out', 'timeout'), ('timeout', 'timeout'),
                          ('connection refused', 'connection_refused'),
                          ('connection reset', 'connection_reset'),
                          ('segmentation fault', 'process_crash')):
        if phrase in observed:
            return label
    return '원인 미분류'


def _partial_knowledge(run_id, title, status, rows):
    """Summarize attempted tool families and failure classes without raw I/O."""
    attempts = Counter()
    failures = Counter()
    decisions, failed_reasons = [], []
    for row in rows:
        if row['step'] == '최종 보고':
            continue
        if row['kind'] == 'command':
            attempts[(row['environment'], _tool_name(row['command']))] += 1
        if row['kind'] in ('result', 'error') and row['status'] in ('failed', 'blocked'):
            code = row['exit_code'] if type(row['exit_code']) is int else '없음'
            failures[(row['environment'], _tool_name(row['command']),
                      _failure_type(row), code)] += 1
        reason = _safe_reason(row['reason'])
        if reason and row['kind'] in ('decision', 'analysis'):
            decisions.append(reason)
        elif reason and row['kind'] in ('result', 'error') and row['status'] in ('failed', 'blocked'):
            failed_reasons.append(reason)
    lines = [f'문제/목표: {_safe_title(title)}', f'실행 ID: {run_id}',
             f'종료 상태: {status}',
             '풀이 미완료 · 현재 인스턴스의 Flag 검증 근거 없음.',
             '명령 원문·표준 출력·오류 출력·인증 정보는 이 지식 항목에 복사하지 않았습니다.',
             '시도한 도구:']
    lines.extend(f'- {environment}/{tool}: {count}회'
                 for (environment, tool), count in attempts.most_common(15))
    if not attempts:
        lines.append('- 기록 없음')
    lines.append('실패 원인 분류:')
    lines.extend(f'- {environment}/{tool}: {cause}, 종료 코드 {code}, {count}회'
                 for (environment, tool, cause, code), count in failures.most_common(20))
    if not failures:
        lines.append('- 명시적으로 분류된 실패 없음; 목표 근거 미확보')
    lines.append('최근 가설·분석 이유 (미검증 관찰):')
    lines.extend('- ' + reason for reason in _recent_unique(decisions, 6))
    if not decisions:
        lines.append('- 기록 없음')
    lines.append('실패한 접근의 관찰 이유 (미검증 관찰):')
    lines.extend('- ' + reason for reason in _recent_unique(failed_reasons, 8))
    if not failed_reasons:
        lines.append('- 기록 없음')
    return '\n'.join(lines)[:30000]


def _completed_knowledge(run_id, title, result, run, rows, evidence_ids):
    """Keep the observed candidate and its source without claiming platform acceptance."""
    candidate = run['candidate'] if run else None
    lines = [f'문제/목표: {_safe_title(title)}', f'실행 ID: {run_id}',
             '종료 상태: completed',
             '결과 설명: ' + _safe_reason(result.get('reason'), 500)]
    if candidate:
        lines.append('Flag 후보: ' + json.dumps(candidate[:500], ensure_ascii=False))
        if run['verdict'] == 'verified' and run['verification_source']:
            lines.append('플랫폼 검증: 완료 · ' + _safe_reason(run['verification_source'], 120))
        else:
            lines.append('플랫폼 검증: 미확인 · 원격 출력의 후보만 관찰')
    else:
        lines.append('Flag 후보: 기록 없음')
    sources = [row for row in rows
               if row['id'] in evidence_ids and candidate
               and candidate in str(row['output'] or '')]
    lines.append('후보 출력 근거:')
    for row in sources[:3]:
        lines.append(f"- 이벤트 {row['id']} · {row['environment']}/{_tool_name(row['command'])}"
                     f" · 출력 일부: {_safe_reason(row['output'], 350)}")
    if not sources:
        lines.append('- 대시보드에 연결된 출력 이벤트 없음')
    decisions = [_safe_reason(row['reason'], 350) for row in rows
                 if row['kind'] == 'decision' and row['status'] == 'success'
                 and row['reason']]
    lines.append('실행 접근(계획 이유이며 정답 검증 근거는 아님):')
    lines.extend('- ' + reason for reason in _recent_unique(decisions, 3) if reason)
    if not decisions:
        lines.append('- 기록 없음')
    return '\n'.join(lines)[:30000]


def infer_category(root=None, goal=''):
    names = goal.lower() + ' '
    if root:
        path = Path(root)
        names += (path.name.lower() if path.is_file() else
                  ' '.join(p.name.lower() for p in path.iterdir()))
    if any(word in names for word in ('elf', '.so', 'pwn', 'exploit')):
        return 'pwn'
    if any(word in names for word in ('.exe', '.dll', '.class', 'reverse', 'rev')):
        return 'rev'
    return 'web' if any(word in names for word in ('.html', '.js', '.php', 'web')) else 'misc'


class DashboardRecorder:
    def __init__(self, title, category, target, seconds, log=None, run_id=None):
        from dashboard import app as api
        self.api = api
        self.log = log or (lambda message: None)
        self.title, self.category = title[:150], category
        self.run_id = api.insert_run(api.RunCreate(
            title=title[:150], category=category, target=target[:150],
            time_limit_seconds=seconds), 'agent', run_id)['id']
        self.evidence = {}
        self._candidate_recorded = None
        self._finished = False

    def emit(self, kind, status, step, environment, *, evidence_id=None, **details):
        try:
            item = self.api.EventCreate(kind=kind, status=status, step=step[:100],
                                        environment=environment, **details)
            event_id = self.api.record_event(self.run_id, item, from_worker=True)['id']
            if evidence_id is not None:
                self.evidence[evidence_id] = event_id
            return event_id
        except Exception as exc:
            self.log('대시보드 기록 오류: ' + str(exc))
            return None

    def candidate(self, value, evidence):
        if not value or not isinstance(evidence, (list, tuple)):
            return
        try:
            ids = [self.evidence[key] for key in evidence if key in self.evidence]
            if ids:
                with self.api.connect() as con:
                    outputs = con.execute(
                        'SELECT output FROM events WHERE run_id=? AND id IN ('
                        + ','.join('?' for _ in ids) + ')',
                        (self.run_id, *ids)).fetchall()
                if not any(value in str(row['output'] or '') for row in outputs):
                    self.log('Flag 후보 기록 보류: 연결된 이벤트 출력에 후보가 없습니다.')
                    return
                self.api.save_candidate(self.run_id, self.api.Candidate(
                    candidate=value[:500], evidence_event_ids=ids))
                self._candidate_recorded = (value, tuple(evidence))
        except Exception as exc:
            self.log('Flag 후보 기록 오류: ' + str(exc))

    def knowledge(self, goal, category):
        try:
            rows = self.api.search_knowledge(goal[:200], category)
            self.emit('analysis', 'success', 'FTS5 지식 검색', 'system',
                      reason=f'검색 결과 {len(rows)}건')
            return [{'title': row['title'], 'content': row['content'][:1200],
                     'tags': row['tags']} for row in rows[:5]]
        except Exception as exc:
            self.emit('analysis', 'failed', 'FTS5 지식 검색', 'system', error_type=type(exc).__name__)
            self.log('지식 검색 오류: ' + str(exc))
            return []

    def finish(self, result):
        if self._finished:
            return
        self._finished = True
        value = result.get('answer_candidate')
        evidence = result.get('evidence')
        if (result.get('status') == 'completed' and value
                and isinstance(evidence, (list, tuple))
                and self._candidate_recorded != (value, tuple(evidence))):
            self.candidate(value, evidence)
        state = {'completed': 'completed', 'checked': 'completed', 'timeout': 'timed_out',
                 'stopped': 'stopped', 'error': 'error',
                 'access_restricted': 'blocked'}.get(result.get('status'), 'blocked')
        event_status = {'completed': 'success', 'error': 'failed'}.get(state, 'blocked')
        self.emit('result', event_status,
                  '최종 보고', 'system', reason=result.get('reason', '')[:2000])
        try:
            self.api.close_run(self.run_id, self.api.RunClose(
                state=state, reason=result.get('reason', '')[:2000]))
        except Exception as exc:
            self.log('대시보드 종료 기록 오류: ' + str(exc))
        try:
            with self.api.connect() as con:
                rows = con.execute('SELECT id,kind,step,status,environment,command,output,stderr,'
                                   'exit_code,reason,error_type FROM events '
                                   'WHERE run_id=? ORDER BY id', (self.run_id,)).fetchall()
                run = con.execute('SELECT candidate,verdict,verification_source FROM runs '
                                  'WHERE id=?', (self.run_id,)).fetchone()
            if result.get('status') == 'completed':
                content = _completed_knowledge(
                    self.run_id, self.title, result, run, rows, set(self.evidence.values()))
                title = self.title[:200]
                tags = 'automatic ' + result.get('status', '')
            else:
                content = _partial_knowledge(self.run_id, self.title,
                                             result.get('status', 'unknown'), rows)
                title = _safe_title(self.title)
                tags = 'automatic partial ' + str(result.get('status', 'unknown'))[:30]
            self.api.add_run_knowledge(self.run_id, self.api.KnowledgeCreate(
                title=title, category=self.category, tags=tags, content=content))
        except Exception as exc:
            self.log('지식 저장 오류: ' + str(exc))
