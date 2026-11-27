import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from dashboard import app as api
from dashboard.lab_reports import MAX_IMPORT_BYTES, local_capture


def request(method, url, chunks=(), *, token=True):
    """Drive the HTTP boundary, including streaming bodies, without an ASGI test dependency."""
    parts = urlsplit(url)
    messages = []
    body = iter(chunks)

    async def receive():
        chunk = next(body, None)
        return {'type': 'http.request', 'body': chunk or b'', 'more_body': chunk is not None}

    async def send(msg):
        messages.append(msg)

    scope = {
        'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
        'method': method, 'scheme': 'http', 'path': parts.path,
        'query_string': parts.query.encode(),
        'headers': [(b'x-ctf-token', api.CONTROL_TOKEN.encode())] if token else [],
        'client': ('127.0.0.1', 3184), 'server': ('127.0.0.1', 80),
    }
    asyncio.run(api.app(scope, receive, send))
    return messages[0]['status'], b''.join(m.get('body', b'') for m in messages[1:])


class LabReportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = patch.object(api, 'DB', Path(tmp.name) / 'lab.sqlite3')
        db.start()
        self.addCleanup(db.stop)
        api.init_db()

    def test_local_measurements_import_provenance_and_conflicting_id(self):
        code, raw = request('POST', '/api/lab/local?scenario=maintenance')
        self.assertEqual(code, 200, raw)
        saved = json.loads(raw)
        report = saved['report']
        self.assertEqual(saved['origin'], 'local')
        health = next(row for row in report['observations'] if row['path'] == '/health')
        self.assertEqual((health['expected_status'], health['status']), (200, 503))
        self.assertEqual(request('GET', '/api/lab/reports/' + report['id'])[0], 200)
        body = json.dumps(report).encode()
        code, copy = request('POST', '/api/lab/import', [body[:10], body[10:]])
        self.assertEqual((code, json.loads(copy)), (200, saved))
        report['site'] = '다른 기록'
        self.assertEqual(request('POST', '/api/lab/import', [json.dumps(report).encode()])[0], 409)
        report['id'] = str(uuid4())
        code, imported = request('POST', '/api/lab/import', [json.dumps(report).encode()])
        self.assertEqual((code, json.loads(imported)['origin']), (200, 'vm_import'))
        rows = json.loads(request('GET', '/api/lab/reports')[1])
        self.assertEqual([r['origin'] for r in rows], ['vm_import', 'local'])
        self.assertEqual(api.runs(), [])

    def test_no_capture_or_data_access_without_authorization(self):
        fake_id = str(uuid4())
        with patch('dashboard.lab_reports.collect_local_exercise') as capture:
            for method, url in [('POST', '/api/lab/local'), ('POST', '/api/lab/import'), ('GET', '/api/lab/example'),
                                ('GET', '/api/lab/reports'), ('GET', '/api/lab/reports/' + fake_id)]:
                self.assertEqual(request(method, url, token=False)[0], 403)
            for query in ('?scenario=unknown', '?target=example.invalid'):
                self.assertEqual(request('POST', '/api/lab/local' + query)[0], 422)
            with local_capture:
                self.assertEqual(request('POST', '/api/lab/local')[0], 409)
            capture.assert_not_called()
        self.assertEqual(request('GET', '/api/lab/reports/' + fake_id)[0], 404)

    def test_viewing_bundled_vm_example_preserves_empty_history(self):
        with patch('dashboard.lab_reports.collect_local_exercise') as capture:
            code, body = request('GET', '/api/lab/example')
            self.assertEqual(code, 200)
            saved = json.loads(body)
            self.assertEqual(saved['origin'], 'example')
            health = next(row for row in saved['report']['observations'] if row['path'] == '/health')
            self.assertEqual((health['expected_status'], health['status']), (200, 503))
            self.assertEqual(json.loads(request('GET', '/api/lab/reports')[1]), [])
            capture.assert_not_called()

    def test_invalid_reports_leave_history_empty(self):
        from dashboard.lab_reports import EXPECTED

        base = {'schema': 'lab-exercise/v1', 'id': str(uuid4()), 'site': 'VM 실습',
                'started_at': '2026-11-19T01:23:45Z', 'scenario_events': [],
                'observations': [dict(path=path, expected_status=status, status=status, elapsed_ms=1)
                                 for path, status in EXPECTED.items()]}
        for change in [dict(origin='local'), dict(started_at='2026-11-19T01:23:45'),
                       dict(observations=base['observations'][:3]),
                       dict(observations=[base['observations'][0]] * 4),
                       dict(observations=[dict(row, elapsed_ms='1') for row in base['observations']])]:
            with self.subTest(change=change):
                raw = json.dumps({**base, **change}).encode()
                self.assertEqual(request('POST', '/api/lab/import', [raw])[0], 422)
        self.assertEqual(request('POST', '/api/lab/import', [b' ' * MAX_IMPORT_BYTES, b'x'])[0], 413)
        self.assertEqual(json.loads(request('GET', '/api/lab/reports')[1]), [])

    def test_site_preview_serves_fixed_site_resources(self):
        code, page = request('GET', '/lab/site/', token=False)
        self.assertEqual(code, 200)
        self.assertIn(b'href="/lab"', page)
        self.assertNotIn(b'href="./exercise.json"', page)
        self.assertEqual(request('GET', '/lab/site/health', token=False)[0], 200)
        self.assertEqual(request('GET', '/lab/site/staff', token=False)[0], 403)
        self.assertEqual(request('GET', '/lab/site/exercise.json', token=False)[0], 404)


if __name__ == '__main__':
    unittest.main()
