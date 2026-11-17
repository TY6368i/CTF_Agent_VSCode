"""One bounded anonymous data-integrity test against the user's owned site."""
import json
from pathlib import Path
from uuid import uuid4

from .budget import check_stop
from .protocol import new_id, now, write_json
from .ssh_transport import SSHTransport
from .web_audit import target_url

ORIGIN = 'https://capstone12.duckdns.org'


class WebIntegrity:
    def __init__(self, url, settings, budget, folder, log=None, transport=None):
        self.url = target_url(url)
        if self.url != ORIGIN:
            raise ValueError('무결성 점검 대상은 사용자가 지정한 capstone12.duckdns.org로 제한됩니다.')
        self.settings, self.budget, self.folder = settings, budget, Path(folder)
        self.log = log or (lambda value: None)
        self.transport = transport or SSHTransport(settings)

    def run(self):
        session = self.folder / 'web-integrity-session.json'
        if session.exists():
            raise RuntimeError('이미 시도한 무결성 점검입니다. 자동 재실행하지 않습니다.')
        ident = new_id()
        record_id = str(uuid4())
        marker = 'ctf-agent-audit-' + uuid4().hex[:16]
        state = {'schema': 'web-integrity/v1', 'origin': self.url, 'started_at': now(),
                 'record_id': record_id, 'marker': marker,
                 'pending': {'id': ident, 'at': now()}, 'history': []}
        write_json(session, state)
        check_stop(self.budget)
        base = Path(__file__).parent
        source = (base / 'web_probe.py').read_text(encoding='utf-8').replace(
            "if __name__ == '__main__':", "if False and __name__ == '__main__':")
        addon = (base / 'web_integrity_probe.py').read_text(encoding='utf-8').replace(
            'from .web_probe import read, opener  # Removed when appended to web_probe.py for Kali.', '')
        step = {'argv': ['python3', '-c', source + '\n' + addon, self.url, record_id, marker],
                'cwd': '/tmp', 'timeout_seconds': 60}
        response = self.transport.execute(step, ident, self.folder / ident, self.budget)
        check_stop(self.budget)
        if response['returncode'] != 0 or response['timed_out']:
            return {'status': 'needs_user', 'reason': '원격 요청의 실행 여부가 불명확합니다. 기록 ID를 관리자 화면에서 확인하세요.',
                    'record_id': record_id, 'marker': marker}
        try:
            result = json.loads(response['stdout'].strip())
            if (not isinstance(result, dict) or result.get('origin') != self.url
                    or result.get('record_id') != record_id or result.get('marker') != marker
                    or result.get('status') not in ('not_attempted', 'attempted', 'accepted', 'rejected', 'uncertain')
                    or type(result.get('http_status')) not in (int, type(None))):
                raise ValueError('response mismatch')
        except (ValueError, TypeError):
            return {'status': 'needs_user', 'reason': '응답 형식 오류. 중복 삽입을 막기 위해 자동 재시도하지 않습니다.',
                    'record_id': record_id, 'marker': marker}
        write_json(self.folder / 'web-integrity-result.json', result)
        state['history'].append({'id': ident, 'http_status': result['http_status'],
                                 'status': result['status']})
        state['pending'] = None if result['status'] in ('not_attempted', 'accepted', 'rejected') else state['pending']
        write_json(session, state)
        if result['status'] == 'accepted':
            return {'status': 'completed', 'assessment': 'anonymous_claim_insert_accepted',
                    'reason': ('익명 권한으로 검증되지 않은 reCAPTCHA 성공·점수 주장을 담은 테스트 기록 1건이 수용됐습니다. '
                               '관리자 화면에서 표식 ID를 확인해야 저장 사실이 완전히 입증됩니다. 관리자 권한 획득은 아닙니다.'),
                    'record_id': record_id, 'marker': marker}
        if result['status'] in ('uncertain', 'attempted'):
            return {'status': 'needs_user', 'assessment': 'inconclusive',
                    'reason': '응답이 불명확합니다. 재시도 전에 관리자 화면에서 표식 ID를 확인하세요.',
                    'record_id': record_id, 'marker': marker}
        return {'status': 'completed', 'assessment': 'insert_not_accepted',
                'reason': '한 건의 무결성 테스트 요청이 수용되지 않았습니다. HTTP 상태를 기록에서 확인하세요.',
                'record_id': record_id, 'marker': marker}
