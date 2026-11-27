import base64
import hashlib
import tempfile
import unittest
from pathlib import Path
from threading import Event

from desktop_agent.ctf_attachments import prepare_attachments


class VerifiedTransport:
    def __init__(self, fail=False):
        self.fail = fail
        self.sent = []

    def invoke(self, payload, folder, stop, seconds):
        data = base64.b64decode(payload['data'])
        self.sent.append((payload['name'], data))
        return {'id': 'wrong' if self.fail else payload['id'],
                'offset': payload['offset'] + len(data),
                'sha256': payload['sha256'],
                'complete': True,
                'path': '/tmp/ctf-upload/' + payload['name']}


class CtfAttachmentTests(unittest.TestCase):
    def test_non_source_notes_do_not_open_kali_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'selected'
            selected.mkdir()
            (selected / 'notes.md').write_text('challenge notes', encoding='utf-8')
            result = prepare_attachments(selected,
                lambda: self.fail('transport must remain unused'), root / 'run', Event(),
                lambda *_: self.fail('no pending upload'),
                lambda *_: self.fail('no completed upload'))
            self.assertEqual(result['uploaded_count'], 0)
            self.assertEqual(result['previews'][0]['text'], 'challenge notes')

    def _folder(self, root):
        selected = root / 'selected'
        (selected / 'deploy').mkdir(parents=True)
        (selected / 'Dockerfile').write_text('FROM example\n', encoding='utf-8')
        (selected / 'flag').write_text('DH{local_sample}', encoding='utf-8')
        (selected / 'client.pem').write_text('PRIVATE KEY SAMPLE', encoding='utf-8')
        (selected / 'secrets').mkdir()
        (selected / 'secrets' / 'not_named_secret.py').write_text('PRIVATE CHILD', encoding='utf-8')
        (selected / 'deploy' / 'prob').write_bytes(b'\x7fELF' + b'\0' * 40)
        (selected / 'deploy' / 'prog.bin').write_bytes(b'\x01\0\x02\0')
        return selected

    def test_selected_binary_files_uploaded_and_local_flag_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = self._folder(root)
            transport = VerifiedTransport()
            pending = []
            completed = []
            result = prepare_attachments(selected, lambda: transport, root / 'run',
                Event(), lambda ident, path: pending.append((ident, path)),
                lambda ident, path, upload: completed.append((ident, path, upload)))
            self.assertEqual(result['uploaded_count'], 3)
            self.assertEqual({name for name, _ in transport.sent}, {'Dockerfile', 'prob', 'prog.bin'})
            self.assertEqual(len(pending), 3)
            self.assertEqual([(ident, path) for ident, path, _ in completed], pending)
            self.assertNotIn('DH{local_sample}', str(result))
            self.assertNotIn('PRIVATE KEY SAMPLE', str(result))
            self.assertNotIn('PRIVATE CHILD', str(result))
            self.assertIn('Dockerfile', [row['path'] for row in result['previews']])
            self.assertTrue(any(row.get('remote_path') for row in result['previews']))
            for _, _, upload in completed:
                data = next(body for name, body in transport.sent
                            if name == Path(upload['path']).name)
                self.assertEqual(upload['sha256'], hashlib.sha256(data).hexdigest())

    def test_single_selected_source_file_does_not_include_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'challenge.c'
            selected.write_text('int main(void) { return 0; }\n', encoding='utf-8')
            (root / 'unrelated.c').write_text('private sibling', encoding='utf-8')
            transport = VerifiedTransport()
            result = prepare_attachments(selected, lambda: transport, root / 'run',
                Event(), lambda *_: None, lambda *_: None)
            self.assertEqual(result['selection'], str(selected.resolve()))
            self.assertEqual([entry['path'] for entry in result['manifest']], ['challenge.c'])
            self.assertEqual([name for name, _ in transport.sent], ['challenge.c'])
            self.assertNotIn('private sibling', str(result))

    def test_bad_upload_reply_keeps_pending_and_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = self._folder(root)
            transport = VerifiedTransport(fail=True)
            pending = []
            completed = []
            with self.assertRaisesRegex(ValueError, '검증하지 못했습니다'):
                prepare_attachments(selected, lambda: transport, root / 'run',
                    Event(), lambda ident, path: pending.append((ident, path)),
                    lambda ident, path, upload: completed.append((ident, path, upload)))
            self.assertEqual(len(transport.sent), 1)
            self.assertEqual(len(pending), 1)
            self.assertEqual(completed, [])


if __name__ == '__main__':
    unittest.main()
