"""Serve the sample archive and collect observations from this process's listener."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from html import escape
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import threading
from time import perf_counter
from uuid import uuid4


SITE_NAME = '별빛 자료관'
CHECKS = (('/', 200), ('/health', 200), ('/staff', 403), ('/missing', 404))
PRIVATE_NETWORKS = tuple(IPv4Network(subnet) for subnet in (
    '127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def _bind_address(raw):
    try:
        address = IPv4Address(raw)
        if any(address in network for network in PRIVATE_NETWORKS):
            return str(address)
    except ValueError:
        pass
    raise ValueError('이 컴퓨터에 설정된 사설 IPv4 주소 또는 루프백 주소를 입력하세요.')


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


@lru_cache(maxsize=1)
def _portal_template():
    return Path(__file__).with_name('index.html').read_text(encoding='utf-8')


def portal_html(report_link='./exercise.json', report_label='관찰 보고서 받기'):
    preview = report_link != './exercise.json'
    return (_portal_template().replace('{{report_link}}', escape(report_link, quote=True))
            .replace('{{report_label}}', escape(report_label))
            .replace('{{report_tag}}', 'Dashboard' if preview else '/exercise.json')
            .replace('{{report_detail}}', '미리보기를 마치고 실습 화면으로 돌아갑니다.' if preview else
                     '지금 측정한 응답 기록 네 건을 JSON으로 저장합니다.'))


def portal_resource(path, scenario='normal'):
    if path == '/':
        return 200, portal_html().encode('utf-8'), 'text/html; charset=utf-8'
    json_type = 'application/json; charset=utf-8'
    if path == '/health':
        if scenario == 'maintenance':
            return 503, _json_bytes({'site': SITE_NAME, 'status': 'maintenance'}), json_type
        return 200, _json_bytes({'site': SITE_NAME, 'status': 'ok'}), json_type
    if path == '/staff':
        return 403, _json_bytes({'message': '직원 전용 자료입니다.'}), json_type
    return 404, _json_bytes({'message': '등록되지 않은 자료입니다.'}), json_type

def _observe(server):
    started = datetime.now(timezone.utc).isoformat()
    observations = []
    for path, expected in CHECKS:
        # Use the address actually bound by this process, regardless of client headers.
        host, port = server.server_address[:2]
        client = HTTPConnection(host, port, timeout=3)
        try:
            before = perf_counter()
            client.request('GET', path)
            with client.getresponse() as response:
                response.read()
                elapsed_ms = round((perf_counter() - before) * 1000, 2)
                observations.append({'path': path, 'expected_status': expected,
                                     'status': response.status, 'elapsed_ms': elapsed_ms})
        finally:
            client.close()
    if server.scenario == 'maintenance':
        events = [
            {'label': '점검 상황 접수', 'detail': '훈련용 상황 카드에 서비스 정기 점검이 등록됐습니다.'},
            {'label': '영향 범위 검토', 'detail': '모의 관제 담당자가 공개 자료와 상태 페이지의 응답 차이를 검토합니다.'},
            {'label': '복구 확인 인계', 'detail': '훈련 기록에 점검이 끝난 뒤 확인할 항목을 남깁니다.'},
        ]
    else:
        events = [
            {'label': '접근 알림 접수', 'detail': '훈련용 상황 카드에 직원 전용 자료 요청이 접수됐습니다.'},
            {'label': '담당자 검토', 'detail': '모의 관제 담당자가 접근 정책과 서비스 상태를 대조합니다.'},
            {'label': '상황 기록', 'detail': '훈련 기록을 마감하고 HTTP 관찰 결과를 보고서에 첨부합니다.'},
        ]
    return {'schema': 'lab-exercise/v1', 'id': str(uuid4()), 'started_at': started,
            'site': SITE_NAME, 'scenario': server.scenario, 'observations': observations,
            'scenario_events': events}


class ArchiveSite(ThreadingHTTPServer):
    def __init__(self, bind, port, scenario):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError('포트는 0~65535 범위의 정수여야 합니다.')
        if scenario not in ('normal', 'maintenance'):
            raise ValueError('실습 상태를 normal 또는 maintenance로 선택하세요.')
        self.scenario = scenario
        self.observation_lock = threading.Lock()
        super().__init__((_bind_address(bind), port), ArchiveHandler)

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(5)
        return conn, address


class ArchiveHandler(BaseHTTPRequestHandler):
    server_version = 'ArchiveLab/1'
    sys_version = ''

    def log_message(self, *_args):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            # Browsers can cancel a download or close a speculative connection.
            pass

    def _reply(self, status, body, content_type='application/json; charset=utf-8', *, download=False):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        if download:
            self.send_header('Content-Disposition', 'attachment; filename="lab-report.json"')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/exercise.json':
            if not self.server.observation_lock.acquire(blocking=False):
                self._reply(409, _json_bytes({'message': '이미 자료관 응답을 확인하고 있습니다.'}))
                return
            try:
                try:
                    body = _json_bytes(_observe(self.server))
                except (OSError, HTTPException):
                    self._reply(503, _json_bytes({'message': '자료관 응답 관찰을 완료하지 못했습니다.'}))
                    return
                self._reply(200, body, download=True)
            finally:
                self.server.observation_lock.release()
        else:
            self._reply(*portal_resource(self.path, self.server.scenario))


@contextmanager
def _running_site(bind, port, scenario):
    with ArchiveSite(bind, port, scenario) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05},
                                  name='archive-lab')
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def collect_local_exercise(scenario='normal'):
    """Start an ephemeral local archive, observe four fixed routes, close it."""
    with _running_site('127.0.0.1', 0, scenario) as server:
        return _observe(server)


def main(argv=None):
    parser = argparse.ArgumentParser(description='별빛 자료관 가상 사이트와 HTTP 관찰 기록')
    parser.add_argument('--bind', default='127.0.0.1', help='VM에 설정된 사설 IPv4 주소')
    parser.add_argument('--port', type=int, default=8080, help='사이트 포트, 0은 자동 선택')
    parser.add_argument('--scenario', choices=('normal','maintenance'), default='normal',
                        help='정상 또는 서비스 정기 점검 상태')
    parser.add_argument('--report', type=Path, help='시작할 때 관찰 결과를 저장할 새 JSON 파일')
    parser.add_argument('--once', action='store_true', help='현재 응답을 측정한 후 종료')
    args = parser.parse_args(argv)
    try:
        with _running_site(args.bind, args.port, args.scenario) as server:
            if args.report or args.once:
                report = _json_bytes(_observe(server))
                if args.report:
                    with args.report.open('xb') as target:
                        target.write(report)
                else:
                    print(report.decode('utf-8'), end='')
            if not args.once:
                host, port = server.server_address
                print(f'{SITE_NAME}  http://{host}:{port}/  ·  Ctrl+C로 종료', flush=True)
                stop = threading.Event()
                while not stop.wait(0.5):
                    pass
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, HTTPException) as exc:
        parser.exit(2, f'자료관 실행 오류 · {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
