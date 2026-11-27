import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop_agent.budget import RunBudget
from desktop_agent.web_audit import WebAudit, target_url
from desktop_agent import web_probe


class FakeTransport:
    def __init__(self, probe):
        self.calls = []
        self.probe = probe

    def execute(self, step, ident, folder, budget):
        self.calls.append(step['argv'])
        if step['argv'][0] == 'nmap':
            stdout = '80/tcp open http\n443/tcp open https\n'
        else:
            stdout = json.dumps(self.probe)
        return {'returncode': 0, 'timed_out': False, 'stdout': stdout, 'stderr': ''}


class WebAuditTests(unittest.TestCase):
    def test_target_is_only_https_domain_root(self):
        self.assertEqual(target_url('https://CAPSTONE12.DUCKDNS.ORG/'),
                         'https://capstone12.duckdns.org')
        for bad in ('http://example.com', 'https://example.com/admin',
                    'https://user:pass@example.com', 'https://example.com:1234',
                    'https://example.com/?x=1', 'https://127.0.0.1',
                    'https://example.com:bad'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                target_url(bad)

    def test_run_reports_one_row_without_value_or_privilege_claim(self):
        url = 'https://capstone12.duckdns.org'
        probe = {'origin': url, 'page_status': 200, 'database_checks': [
            {'table': 'captcha_sessions', 'http_status': 200, 'row_exposed': True}]}
        transport = FakeTransport(probe)
        with tempfile.TemporaryDirectory() as root:
            audit = WebAudit(url, {}, RunBudget(seconds=30), root, transport=transport)
            result = audit.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['assessment'], 'anonymous_row_exposed')
            self.assertIn('관리자 권한 획득을 뜻하지 않습니다', result['reason'])
            self.assertEqual(transport.calls[0][-1], 'capstone12.duckdns.org')
            self.assertIn('80,443', transport.calls[0])
            saved = (Path(root) / 'web-findings.json').read_text(encoding='utf-8')
            self.assertNotIn('apikey', saved)
            self.assertIsNone(json.loads((Path(root) / 'web-audit-session.json').read_text(encoding='utf-8'))['pending'])

    def test_empty_existing_tables_complete_negative_check(self):
        url = 'https://capstone12.duckdns.org'
        probe = {'origin': url, 'page_status': 200, 'database_checks': [
            {'table': 'captcha_sessions', 'http_status': 200, 'row_exposed': False,
             'empty_or_denied': True},
            {'table': 'captcha_pointer_batches', 'http_status': 200, 'row_exposed': False,
             'empty_or_denied': True},
            {'table': 'captcha_attempts', 'http_status': 404, 'row_exposed': False}],
            'errors': []}
        with tempfile.TemporaryDirectory() as root:
            result = WebAudit(url, {}, RunBudget(seconds=30), root,
                              transport=FakeTransport(probe)).run()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['assessment'], 'no_anonymous_row_observed')

    def test_unavailable_supabase_remains_inconclusive(self):
        url = 'https://capstone12.duckdns.org'
        probe = {'origin': url, 'page_status': 200, 'database_checks': [
            {'table': 'captcha_sessions', 'http_status': 503, 'row_exposed': False}]}
        with tempfile.TemporaryDirectory() as root:
            result = WebAudit(url, {}, RunBudget(seconds=30), root,
                              transport=FakeTransport(probe)).run()
        self.assertEqual(result['status'], 'needs_user')
        self.assertEqual(result['assessment'], 'inconclusive')

    def test_probe_redacts_key_and_row_id(self):
        origin = 'https://capstone12.duckdns.org'
        key = 'eyJ' + 'a' * 35 + '.' + 'b' * 35 + '.' + 'c' * 35
        responses = [(200, b'<script src="/assets/index.js"></script>', False),
                     (200, ('https://abcxyz.supabase.co ' + key +
                            ' .from("captcha_sessions") .functions.invoke("recaptcha-verify")'
                            ' /api/validator-full').encode(), False),
                     (200, b'[{"id":"sensitive-row-id"}]', False),
                     (200, b'[]', False), (404, b'', False)]
        with patch.object(web_probe, 'read', side_effect=responses):
            result = web_probe.main(origin)
        report = json.dumps(result)
        self.assertTrue(result['database_checks'][0]['row_exposed'])
        self.assertIn('/api/validator-full', result['same_origin_api_candidates'])
        self.assertIn('recaptcha-verify', result['supabase_function_candidates'])
        self.assertIn('captcha_sessions', result['table_name_candidates'])
        self.assertNotIn(key, report)
        self.assertNotIn('sensitive-row-id', report)


if __name__ == '__main__':
    unittest.main()
