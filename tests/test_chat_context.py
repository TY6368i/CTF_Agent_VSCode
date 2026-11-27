import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_agent.chat_context import legacy_chat_turn, open_conversation
from desktop_agent.chat_history import ChatHistory


class LegacyChatContextTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = self.root / 'dreamhack-session.json'
        self.result = self.root / 'result.json'
        self.state = {'schema': 'ctf-session/v1', 'problem': '이전 질문',
                      'history': [{'command': 'SENSITIVE COMMAND',
                                   'result': {'output': 'RAW TERMINAL OUTPUT ' * 10000}}],
                      'pending': {'input': 'SENSITIVE INPUT'}}
        self.save(self.journal, self.state)

    @staticmethod
    def save(path, data):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def test_recovers_large_journal_pending_and_only_summary_fields(self):
        self.assertGreater(self.journal.stat().st_size, 100000)
        self.save(self.result, {'status': 'error', 'reason': 'SENSITIVE ERROR'})
        question, summary = legacy_chat_turn(self.root)
        self.assertEqual(question, '이전 질문')
        self.assertIn('오류', summary)
        self.assertIn('1건', summary)
        self.assertIn('결과가 확인되지 않은 행동', summary)
        self.assertIn('답 후보는 기록되지', summary)
        self.assertNotIn('SENSITIVE', summary)
        self.assertNotIn('RAW TERMINAL', summary)
        self.assertEqual(json.loads(self.journal.read_text(encoding='utf-8')), self.state)

    def test_keeps_reason_and_distinguishes_candidate_and_platform_acceptance(self):
        self.save(self.result, {'status': 'needs_user', 'reason': '남은 단계가 1개입니다.'})
        self.assertIn('남은 단계가 1개', legacy_chat_turn(self.root)[1])
        for verified, expected in ((True, '플랫폼에서 검증한 기록'),
                                   (False, '플랫폼 검증은 확인되지')):
            with self.subTest(verified=verified):
                self.save(self.result, {'status': 'completed', 'answer_candidate': 'VALUE',
                                        'platform_verified': verified})
                summary = legacy_chat_turn(self.root)[1]
                self.assertIn(expected, summary)
                self.assertNotIn('VALUE', summary)

    def test_missing_ambiguous_or_invalid_files_produce_no_turn(self):
        self.assertIsNone(legacy_chat_turn(self.root))
        self.assertIsNone(legacy_chat_turn(None))
        self.save(self.result, {'status': 'stopped', 'reason': ''})
        second_journal = self.root / 'ctf-session.json'
        self.save(second_journal, self.state)
        self.assertIsNone(legacy_chat_turn(self.root))
        self.journal.unlink()
        self.assertIsNotNone(legacy_chat_turn(self.root))
        second_journal.write_bytes(b'{')
        self.assertIsNone(legacy_chat_turn(self.root))

    def test_app_and_cli_seed_once_and_respect_explicit_reset(self):
        data = self.root / 'data'
        run = data / 'runs' / 'legacy'
        run.mkdir(parents=True)
        self.save(run / self.journal.name, self.state)
        self.assertEqual(open_conversation(data).messages, [])
        self.save(run / 'result.json', {'status': 'stopped'})
        history = open_conversation(data)
        self.assertEqual(history.messages[0]['text'], self.state['problem'])
        self.assertEqual(len(history.messages), 2)
        self.assertIsNone(history.thread_id)
        with patch('desktop_agent.chat_context.legacy_chat_turn', side_effect=AssertionError('reread')):
            self.assertEqual(open_conversation(data).messages, history.messages)
            history.clear()
            self.assertEqual(open_conversation(data).messages, [])

    def test_startup_conflict_returns_the_other_clients_saved_state(self):
        data = self.root / 'data'
        other = ChatHistory(data / 'conversation.json')
        reserve = ChatHistory.turn_lock

        def concurrent_seed(history):
            with patch.object(ChatHistory, 'turn_lock', reserve):
                other.add_turn('이미 보낸 질문', '이미 받은 답변')
            return reserve(history)

        with patch.object(ChatHistory, 'turn_lock', concurrent_seed):
            history = open_conversation(data)
        self.assertFalse(history.load_error)
        self.assertEqual(history.messages, other.messages)
