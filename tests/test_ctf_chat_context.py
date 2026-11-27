import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from desktop_agent.chat_history import ChatHistory
from desktop_agent.ctf_chat_context import CtfChatContext


class CtfChatContextTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.run = self.root / 'runs' / 'sample-run'
        self.run.mkdir(parents=True)
        (self.run / 'dreamhack-session.json').write_text(json.dumps({
            'schema': 'ctf-session/v1', 'problem': 'MTaquitous flag 파일을 찾아줘',
            'pending': None, 'history': []}), encoding='utf-8')
        (self.run / 'result.json').write_text(json.dumps({
            'status': 'paused', 'reason': '실행 한도'}), encoding='utf-8')

    def test_bind_clear_survive_restart_without_resurrecting_older_run(self):
        first = CtfChatContext(self.root)
        self.assertIsNone(first.folder)
        first.bind(self.run)
        self.assertEqual(CtfChatContext(self.root).folder, self.run)
        first.clear()
        self.assertIsNone(CtfChatContext(self.root).folder)
        ChatHistory(self.root / 'conversation.json').add_turn('새 질문', '새 답변')
        self.assertIsNone(CtfChatContext(self.root).folder)

    def test_only_matching_legacy_transcript_can_import_latest_run(self):
        history = ChatHistory(self.root / 'conversation.json')
        history.add_turn('새 주제입니다', '네')
        self.assertIsNone(CtfChatContext(self.root).folder)
        history.add_turn('/드림핵 host3.dreamhack.games:12345 MTaquitous flag 파일을 찾아줘',
                         '실행 한도에 도달했습니다')
        self.assertEqual(CtfChatContext(self.root).folder, self.run)

    def test_malformed_marker_or_other_directory_cannot_bind(self):
        context = CtfChatContext(self.root)
        outsider = self.root / 'elsewhere'
        outsider.mkdir()
        with self.assertRaises(ValueError):
            context.bind(outsider)
        context.path.write_text('{broken', encoding='utf-8')
        self.assertIsNone(context.folder)
        context.path.write_text(json.dumps({'schema': 'ctf-chat-context/v1',
                                            'run_name': '../sample-run'}), encoding='utf-8')
        self.assertIsNone(context.folder)
        (self.run / 'result.json').unlink()
        with self.assertRaises(ValueError):
            context.bind(self.run)


if __name__ == '__main__':
    unittest.main()
