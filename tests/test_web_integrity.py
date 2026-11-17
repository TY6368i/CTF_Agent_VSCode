import io
import json
import tempfile
import unittest
from unittest.mock import patch

from desktop_agent.budget import RunBudget
from desktop_agent.web_integrity import WebIntegrity
from desktop_agent import web_integrity_probe


class FakeResponse:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, limit):
        return b''


class Transport:
    def __init__(self):
        self.calls = []

    def execute(self, step, ident, folder, budget):
        self.calls.append(step)
        program = step['argv'][2]
        compile(program, '<kali-remote>', 'exec')
        return {'returncode': 0, 'timed_out': False,
                'stdout': json.dumps({'origin': step['argv'][3],
                                      'record_id': step['argv'][4],
                                      'marker': step['argv'][5],
                                      'status': 'accepted', 'http_status': 201}),
                'stderr': ''}


class IntegrityTests(unittest.TestCase):
    def test_only_exact_owned_origin(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                WebIntegrity('https://other.example', {}, RunBudget(seconds=20), root,
                             transport=Transport())

    def test_single_request_and_synthetic_marker(self):
        transport = Transport()
        with tempfile.TemporaryDirectory() as root:
            result = WebIntegrity('https://capstone12.duckdns.org', {},
                                  RunBudget(seconds=20), root, transport=transport).run()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['assessment'], 'anonymous_claim_insert_accepted')
        self.assertEqual(len(transport.calls), 1)
        self.assertTrue(result['marker'].startswith('ctf-agent-audit-'))
        self.assertNotIn('eyJ', json.dumps(result))

    def test_probe_one_post_without_receiving_rows(self):
        key = 'eyJ' + 'a' * 35 + '.' + 'b' * 35 + '.' + 'c' * 35
        responses = [(200, b'<script src="/assets/index.js"></script>', False),
                     (200, ('https://wmefctpemvxkqjsgzfkc.supabase.co ' + key).encode(), False)]
        calls = []

        def fake_open(req, timeout):
            calls.append(req)
            return FakeResponse()

        with patch.object(web_integrity_probe, 'read', side_effect=responses), \
             patch.object(web_integrity_probe.opener, 'open', side_effect=fake_open):
            result = web_integrity_probe.main('https://capstone12.duckdns.org',
                                              '00000000-0000-4000-8000-000000000001',
                                              'ctf-agent-audit-test')
        self.assertEqual(result['status'], 'accepted')
        self.assertEqual(len(calls), 1)
        body = json.loads(calls[0].data)
        self.assertEqual(body['action'], 'submit')
        self.assertEqual(body['recaptcha_score'], 1.0)
        self.assertTrue(body['recaptcha_ok'])
        self.assertEqual(body['recaptcha_hostname'], 'audit.invalid')
        self.assertEqual(body['meta']['audit_marker'], 'ctf-agent-audit-test')
        self.assertNotIn(key, json.dumps(result))


if __name__ == '__main__':
    unittest.main()
