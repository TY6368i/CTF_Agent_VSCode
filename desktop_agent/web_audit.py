"""Bounded read-only website/Supabase check through the configured Kali SSH."""
import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .budget import check_stop
from .protocol import new_id, now, write_json
from .ssh_transport import SSHTransport


def target_url(value):
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('웹 포트 형식 오류') from None
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or port not in (None, 443) or parsed.path not in ('', '/')
            or parsed.query or parsed.fragment):
        raise ValueError('웹 점검은 HTTPS 도메인만 입력하세요. 예: /웹점검 https://capstone12.duckdns.org')
    host = parsed.hostname.lower().rstrip('.')
    if not re.fullmatch(r'(?=.{4,253}$)[a-z0-9-]+(?:\.[a-z0-9-]+)+', host):
        raise ValueError('웹 도메인 형식 오류')
    try:
        ipaddress.ip_address(host)
        raise ValueError('IP 주소 대신 소유한 웹 도메인을 입력하세요.')
    except ValueError as exc:
        if str(exc).startswith('IP 주소 대신'):
            raise
    return 'https://' + host


class WebAudit:
    def __init__(self, url, settings, budget, folder, log=None, transport=None):
        self.url = target_url(url)
        self.host = urlsplit(self.url).hostname
        self.settings, self.budget, self.folder = settings, budget, Path(folder)
        self.log = log or (lambda value: None)
        self.transport = transport or SSHTransport(settings)

    def run(self):
        session = self.folder / 'web-audit-session.json'
        if session.exists():
            raise RuntimeError('이미 시도한 웹 점검입니다. 자동 재실행하지 않습니다.')
        state = {'schema': 'web-audit/v1', 'target': self.url, 'started_at': now(),
                 'pending': None, 'history': []}
        write_json(session, state)
        checks = [
            ('nmap_web_ports', ['nmap', '-sT', '-Pn', '-n', '-T2', '-p', '80,443',
                                 '--max-retries', '1', '--host-timeout', '45s', self.host], 60),
            ('public_http_and_db_read', ['python3', '-c',
                Path(__file__).with_name('web_probe.py').read_text(encoding='utf-8'), self.url], 65),
        ]
        findings = {}
        for name, argv, seconds in checks:
            check_stop(self.budget)
            ident = new_id()
            step = {'argv': argv, 'cwd': '/tmp', 'timeout_seconds': seconds}
            # The Python source is fixed local code, not a model-generated command.
            state['pending'] = {'id': ident, 'check': name, 'at': now()}
            write_json(session, state)
            folder = self.folder / ident
            result = self.transport.execute(step, ident, folder, self.budget)
            check_stop(self.budget)
            state['history'].append({'id': ident, 'check': name,
                                     'returncode': result['returncode'],
                                     'timed_out': result['timed_out']})
            state['pending'] = None
            write_json(session, state)
            if name == 'nmap_web_ports':
                findings['nmap'] = {'returncode': result['returncode'],
                    'ports': {port: (re.search(r'^' + port + r'/tcp\s+(\S+)',
                            result['stdout'], re.M).group(1) if re.search(
                            r'^' + port + r'/tcp\s+(\S+)', result['stdout'], re.M) else 'unknown')
                            for port in ('80', '443')},
                    'note': 'CDN/Vercel 포트 상태는 웹 앱 취약점의 증거가 아닙니다.'}
                self.log('nmap: 80=' + findings['nmap']['ports']['80'] +
                         ', 443=' + findings['nmap']['ports']['443'])
            else:
                if result['returncode'] != 0 or result['timed_out']:
                    findings['web'] = {'error': 'Kali의 읽기 점검이 완료되지 않았습니다.'}
                else:
                    try:
                        obj = json.loads(result['stdout'].strip())
                        if not isinstance(obj, dict) or obj.get('origin') != self.url:
                            raise ValueError('origin mismatch')
                        findings['web'] = obj
                    except (ValueError, TypeError):
                        findings['web'] = {'error': 'HTTP 점검 응답 형식 오류'}
                write_json(self.folder / 'web-findings.json', findings)
        web = findings['web']
        exposed = [r['table'] for r in web.get('database_checks', []) if r.get('row_exposed')]
        if exposed:
            status = 'completed'
            reason = '익명 키로 DB 식별자 한 행을 읽었습니다: ' + ', '.join(exposed) + '. 관리자 권한 획득을 뜻하지 않습니다.'
            assessment = 'anonymous_row_exposed'
        else:
            checks = web.get('database_checks', [])
            valid = [row for row in checks if row.get('http_status') == 200]
            unavailable = [row for row in checks if row.get('http_status') not in (200, 404)]
            if valid and all(row.get('empty_or_denied') for row in valid) and not unavailable:
                status = 'completed'
                assessment = 'no_anonymous_row_observed'
                reason = ('익명 DB 조회 점검 완료: 존재하는 테이블은 모두 빈 배열을 반환했습니다. '
                          '이 경로에서 행 노출이 관찰되지 않았으며 RLS 차단과 빈 테이블은 구분할 수 없습니다.')
            else:
                status = 'needs_user'
                assessment = 'inconclusive'
                reason = '익명 DB 행 노출을 확인하지 못했습니다. 응답 상태와 연결 오류를 기록에서 확인하세요.'
        if web.get('error') or web.get('errors'):
            reason += ' HTTP/Supabase 연결 상태와 오류 유형은 web-findings.json을 확인하세요.'
        return {'status': status, 'assessment': assessment, 'reason': reason, 'findings': findings}
