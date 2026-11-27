import base64
import hashlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from desktop_agent.folder_agent import FolderAgent, validate
from desktop_agent.folder_workspace import FolderWorkspace, MAX_FILE
from desktop_agent.guest_upload import receive_upload
from desktop_agent.protocol import new_id, extract_json


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inputs = self.root / 'inputs'
        self.inputs.mkdir()
        (self.inputs / '문제.txt').write_text('분석 자료\nhello', encoding='utf-8')
        self.stop = threading.Event()
        self.workspace = FolderWorkspace(self.inputs, self.stop)

    def test_read_unicode_and_reject_escape(self):
        self.assertIn('hello', self.workspace.read('문제.txt')['text'])
        with self.assertRaises(ValueError):
            self.workspace.bytes('../secret')

    def test_single_selected_file_excludes_siblings(self):
        (self.inputs / 'other.txt').write_text('not selected', encoding='utf-8')
        workspace = FolderWorkspace(self.inputs / '문제.txt', self.stop)
        self.assertEqual(list(workspace.files), ['문제.txt'])
        self.assertIn('hello', workspace.read('문제.txt')['text'])
        with self.assertRaises(ValueError):
            workspace.read('other.txt')

    def test_changed_file_size_is_checked(self):
        with (self.inputs / '문제.txt').open('wb') as f:
            f.truncate(MAX_FILE + 1)
        with self.assertRaises(ValueError):
            self.workspace.bytes('문제.txt')

    def test_replaced_symlink_rejected(self):
        path = self.inputs / '문제.txt'
        path.unlink()
        try:
            path.symlink_to(self.root / 'outside')
        except OSError:
            self.skipTest('Symlink unavailable')
        with self.assertRaises(ValueError):
            self.workspace.bytes('문제.txt')

    def test_local_completion_never_connects_ssh(self):
        calls = []
        def answer(prompt, schema, folder, stop):
            req = extract_json((folder / 'request.json').read_text(encoding='utf-8'))
            done = bool(req['history'])
            calls.append(done)
            return dict(schema='folder-plan/v1', session_id=req['session_id'], request_id=req['request_id'],
                        action='done' if done else 'read', reason='파일 분석 완료',
                        path='' if done else '문제.txt', offset=0, argv=[], cwd='', timeout_seconds=1,
                        evidence=[req['history'][0]['id']] if done else [])
        class Planner:
            request_json = staticmethod(answer)
        def factory():
            self.fail('Local task must not connect SSH')
        result = FolderAgent(self.inputs, Planner(), factory, self.stop, self.root / 'run',
                             {'max_plans': 4, 'max_actions': 3}).run('파일 내용을 요약해 줘')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(calls, [False, True])

    def test_flag_candidate_requires_actual_evidence_text(self):
        (self.inputs / '문제.txt').write_text('FLAG{observed}', encoding='utf-8')
        def answer(prompt, schema, folder, stop):
            req = extract_json((folder / 'request.json').read_text(encoding='utf-8'))
            done = bool(req['history'])
            return dict(schema='folder-plan/v1', session_id=req['session_id'], request_id=req['request_id'],
                        action='done' if done else 'read',
                        reason='FLAG{observed} 후보' if done else '파일 읽기',
                        path='' if done else '문제.txt', offset=0, argv=[], cwd='', timeout_seconds=1,
                        evidence=[req['history'][0]['id']] if done else [])
        class Planner:
            request_json = staticmethod(answer)
        result = FolderAgent(self.inputs, Planner(), lambda: self.fail('SSH not needed'),
                             self.stop, self.root / 'candidate-run',
                             {'max_plans': 4, 'max_actions': 3}).run('Flag 후보 확인')
        self.assertEqual(result['answer_candidate'], 'FLAG{observed}')
        self.assertFalse(result['platform_verified'])

    def test_stale_id_and_false_evidence_rejected(self):
        req = {'session_id': 's', 'request_id': 'r'}
        value = dict(schema='folder-plan/v1', session_id='old', request_id='r', action='read',
                     reason='읽기', path='문제.txt', offset=0, argv=[], cwd='', timeout_seconds=1, evidence=[])
        with self.assertRaises(ValueError):
            validate(value, req, self.workspace)
        value.update(session_id='s', evidence=['invented'])
        with self.assertRaises(ValueError):
            validate(value, req, self.workspace)

    def test_upload_chunks_digest_and_no_overwrite(self):
        if not hasattr(__import__('os'), 'O_NOFOLLOW'):
            self.skipTest('Linux guest only')
        data = b'abc' * 20000
        request = dict(upload=True, id=new_id(), name='문제.bin', offset=0, size=len(data),
                       sha256=hashlib.sha256(data).hexdigest(), data=base64.b64encode(data[:48000]).decode())
        with patch('desktop_agent.guest_upload.tempfile.gettempdir', return_value=str(self.root)):
            first = receive_upload(request)
            self.assertFalse(first['complete'])
            with self.assertRaises(FileExistsError):
                receive_upload(request)
            request.update(offset=48000, data=base64.b64encode(data[48000:]).decode())
            last = receive_upload(request)
            self.assertTrue(last['complete'])
            self.assertEqual(Path(last['path']).read_bytes(), data)

    def test_cancel_before_local_read(self):
        self.stop.set()
        with self.assertRaises(InterruptedError):
            self.workspace.read('문제.txt')


if __name__ == '__main__':
    unittest.main()
