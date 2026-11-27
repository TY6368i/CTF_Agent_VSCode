"""Continuation must observe old Kali uploads before reusing their paths."""

import base64
import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from threading import Event
from unittest.mock import patch

from desktop_agent.ctf_attachments import verify_prior_attachments
from desktop_agent.ctf_agent import CtfAgent, load_previous_session
from desktop_agent.guest_upload import verify_upload


class Planner:
    def request_json(self, prompt, schema, folder, stop, **kwargs):
        request = json.loads(Path(folder, 'request.json').read_text(encoding='utf-8'))
        return {'schema': 'ctf-plan/v1', 'session_id': request['session_id'],
                'request_id': request['request_id'], 'action': 'need_user',
                'terminal': '', 'reason': '확인 완료', 'command': '', 'input': '',
                'wait_seconds': 5, 'idle_seconds': 2, 'answer': '', 'evidence': []}


class Terminals:
    def status(self):
        return {'terminal1': 'ready', 'terminal2': 'ready'}

    def close(self):
        pass


class ReuseTests(unittest.TestCase):
    def test_guest_helper_checks_existing_missing_and_changed_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp, 'ctf-attachment-' + str(uuid.uuid4()))
            directory.mkdir()
            path = directory / 'prob'
            path.write_bytes(b'original')
            payload = {'verify_upload': True, 'id': str(uuid.uuid4()),
                       'path': str(path), 'sha256': hashlib.sha256(b'original').hexdigest(),
                       'bytes': len(b'original')}
            with patch('desktop_agent.guest_upload.tempfile.gettempdir', return_value=tmp), \
                    patch('desktop_agent.guest_upload.os.getuid',
                          return_value=path.stat().st_uid, create=True):
                self.assertEqual(verify_upload(payload)['state'], 'match')
                path.write_bytes(b'changed')
                self.assertEqual(verify_upload(payload)['state'], 'mismatch')
                path.unlink()
                self.assertEqual(verify_upload(payload)['state'], 'missing')

    def test_verified_digest_reuses_remote_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp, 'prob')
            selected.write_bytes(b'\x7fELFproblem binary')
            digest = hashlib.sha256(selected.read_bytes()).hexdigest()
            remote = '/tmp/ctf-attachment-11111111-1111-1111-1111-111111111111/prob'
            attachments = {'uploaded_count': 1, 'previews': [
                {'path': 'prob', 'remote_path': remote, 'sha256': digest,
                 'bytes': selected.stat().st_size}]}
            pending, completed = [], []

            class Transport:
                def invoke(self, payload, folder, stop, timeout):
                    self_test.assertEqual(payload['path'], remote)
                    return {'id': payload['id'], 'path': remote, 'state': 'match',
                            'sha256': digest, 'bytes': selected.stat().st_size}

            self_test = self
            reused = verify_prior_attachments(attachments, selected, Transport,
                                              Path(tmp), Event(),
                                              lambda *args: pending.append(args),
                                              lambda *args: completed.append(args))
            self.assertTrue(reused)
            self.assertEqual(len(pending), 1)
            self.assertEqual(len(completed), 1)

    def test_missing_remote_file_requires_reupload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'prob'
            selected.write_bytes(b'\x7fELFproblem binary')
            digest = hashlib.sha256(selected.read_bytes()).hexdigest()
            remote = '/tmp/ctf-attachment-11111111-1111-1111-1111-111111111111/prob'
            previous = {'target_ip': 'host3.dreamhack.games:23078',
                        'target_kind': 'dreamhack', 'history': [], 'images': [],
                        'attachments': {'selection': str(selected), 'root': str(root),
                                        'uploaded_count': 1, 'previews': [{
                                            'path': 'prob', 'remote_path': remote,
                                            'sha256': digest, 'bytes': selected.stat().st_size}]}}
            calls = []

            class Transport:
                def invoke(self, payload, folder, stop, timeout):
                    calls.append(payload)
                    if payload.get('verify_upload'):
                        return {'id': payload['id'], 'path': payload['path'],
                                'state': 'missing', 'sha256': '', 'bytes': 0}
                    return {'id': payload['id'], 'path': '/tmp/new/prob',
                            'offset': payload['offset'] + len(base64.b64decode(payload['data'])),
                            'sha256': payload['sha256'], 'complete': True}

            run = root / 'continued'
            result = CtfAgent('host3.dreamhack.games:10686', 'analyze pwn file',
                              Planner(), {}, Event(), run, terminal_factory=Terminals,
                              previous=previous, allow_target_change=True,
                              target_kind='dreamhack', research=lambda _: [],
                              attachment_root=selected,
                              attachment_transport_factory=Transport).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual([bool(p.get('verify_upload')) for p in calls], [True, False])
            state = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(state['attachments']['previews'][0]['remote_path'], '/tmp/new/prob')
            self.assertEqual(len(state['attachment_history']), 1)

    def test_uncertain_verification_keeps_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'prob'
            selected.write_bytes(b'\x7fELFproblem binary')
            digest = hashlib.sha256(selected.read_bytes()).hexdigest()
            previous = {'target_ip': 'host3.dreamhack.games:23078',
                        'target_kind': 'dreamhack', 'history': [], 'images': [],
                        'attachments': {'selection': str(selected), 'root': str(root),
                                        'uploaded_count': 1, 'previews': [{
                                            'path': 'prob', 'remote_path': '/tmp/old/prob',
                                            'sha256': digest, 'bytes': selected.stat().st_size}]}}

            class Transport:
                def invoke(self, payload, folder, stop, timeout):
                    return {'id': 'different', 'path': payload['path'],
                            'state': 'match', 'sha256': digest, 'bytes': selected.stat().st_size}

            run = root / 'continued'
            with self.assertRaisesRegex(ValueError, '다른 파일'):
                CtfAgent('host3.dreamhack.games:10686', 'analyze pwn file',
                         Planner(), {}, Event(), run, terminal_factory=Terminals,
                         previous=previous, allow_target_change=True,
                         target_kind='dreamhack', research=lambda _: [],
                         attachment_root=selected,
                         attachment_transport_factory=Transport).run()
            state = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['pending']['action'], 'verify_upload')
            with self.assertRaisesRegex(ValueError, '불명확'):
                load_previous_session(run)


if __name__ == '__main__':
    unittest.main()
