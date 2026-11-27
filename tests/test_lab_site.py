"""Exercise the bundled HTTP service on a real ephemeral loopback listener."""

import io
import json
import unittest
from contextlib import redirect_stderr
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from lab.site import CHECKS, _bind_address, _running_site, collect_local_exercise, main


class ArchiveExerciseTests(unittest.TestCase):
    def test_normal_and_maintenance_capture_actual_route_statuses(self):
        normal = collect_local_exercise()
        maintenance = collect_local_exercise('maintenance')
        self.assertNotEqual(UUID(normal['id']), UUID(maintenance['id']))
        self.assertEqual((normal['scenario'], maintenance['scenario']), ('normal', 'maintenance'))
        self.assertNotEqual(normal['scenario_events'], maintenance['scenario_events'])
        for report, expected in [(normal, [200, 200, 403, 404]),
                                 (maintenance, [200, 503, 403, 404])]:
            self.assertEqual(report['schema'], 'lab-exercise/v1')
            self.assertEqual([o['status'] for o in report['observations']], expected)
            self.assertEqual([(o['path'], o['expected_status']) for o in report['observations']], list(CHECKS))
            self.assertTrue(all(o['elapsed_ms'] >= 0 for o in report['observations']))

    def test_report_download_uses_own_listener_and_only_fixed_routes(self):
        with _running_site('127.0.0.1', 0, 'maintenance') as server:
            conn = HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request('GET', '/exercise.json', headers={'Host': 'unrelated.invalid:12'})
                with conn.getresponse() as result:
                    self.assertEqual(result.status, 200)
                    self.assertIn('attachment', result.getheader('Content-Disposition'))
                    report = json.load(result)
                    self.assertEqual(report['observations'][1]['status'], 503)
                conn.request('GET', '/exercise.json?target=unrelated.invalid')
                with conn.getresponse() as result:
                    self.assertEqual(result.status, 404)
                    result.read()
            finally:
                conn.close()

    def test_cli_exports_an_importable_file_without_overwriting(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'review.json'
            args = ['--port', '0', '--once', '--report', str(path), '--scenario', 'maintenance']
            self.assertEqual(main(args), 0)
            saved = path.read_bytes()
            self.assertEqual(json.loads(saved)['observations'][1]['status'], 503)
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                main(args)
            self.assertEqual(path.read_bytes(), saved)

    def test_bind_is_an_explicit_private_interface_or_loopback(self):
        for bind in ('10.0.0.2','172.16.0.1','192.168.0.2','127.0.0.1'):
            self.assertEqual(_bind_address(bind), bind)
        for bind in ('8.8.8.8','0.0.0.0','169.254.1.2','localhost','::','172.32.0.1','224.0.0.1'):
            with self.subTest(bind=bind), self.assertRaises(ValueError):
                _bind_address(bind)
