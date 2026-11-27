import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_agent.chat_history import ChatConflictError, ChatHistory, MAX_FILE_BYTES, MAX_ANSWER, MAX_TURNS

THREAD_ID = '019375f8-5215-7b92-a9af-db214061a352'


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'data' / 'chat.json'

    def test_restores_visible_pairs_and_clear_persists(self):
        history = ChatHistory(self.path)
        history.add_turn('첫 질문\n두 번째 줄', '첫 답변')
        history.add_turn('그럼 왜?', '앞 질문에 대한 답변')
        restored = ChatHistory(self.path)
        messages = restored.messages
        self.assertEqual(messages, history.messages)
        self.assertEqual([row['role'] for row in messages], ['user', 'assistant'] * 2)
        messages[0]['text'] = '다른 대화'
        self.assertEqual(restored.messages[0]['text'], '첫 질문\n두 번째 줄')
        restored.clear()
        self.assertEqual(ChatHistory(self.path).messages, [])
        self.assertTrue(self.path.is_file())

    def test_trim_keeps_complete_recent_turns_within_byte_limit(self):
        history = ChatHistory(self.path)
        for i in range(MAX_TURNS + 1):
            history.add_turn(str(i), '\0' * (MAX_ANSWER + 1))
        saved = ChatHistory(self.path)
        self.assertEqual(saved.messages[0], {'role': 'user', 'text': '1'})
        self.assertEqual(len(saved.messages), MAX_TURNS * 2)
        self.assertEqual(len(saved.messages[-1]['text']), MAX_ANSWER)
        self.assertTrue(saved.messages[-1]['text'].endswith('…'))
        self.assertLessEqual(self.path.stat().st_size, MAX_FILE_BYTES)

    def test_v1_migration_binding_survives_restart_and_detaches_on_new_task(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'schema': 'chat-history/v1', 'messages': [
            {'role': 'user', 'text': 'earlier'}, {'role': 'assistant', 'text': 'reply'}]}), encoding='utf-8')
        history = ChatHistory(self.path)
        self.assertIsNone(history.thread_id)
        history.add_turn('follow-up', 'new answer', thread_id=THREAD_ID)
        restored = ChatHistory(self.path)
        self.assertEqual(restored.thread_id, THREAD_ID)
        self.assertEqual(restored.messages, history.messages)
        self.assertEqual(restored.messages[0]['text'], 'earlier')
        with patch('desktop_agent.chat_history.os.replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                restored.clear()
        self.assertEqual(restored.thread_id, THREAD_ID)
        self.assertEqual(ChatHistory(self.path).thread_id, THREAD_ID)
        restored.add_turn('local inspection', 'finished')
        self.assertIsNone(ChatHistory(self.path).thread_id)
        restored.add_turn('next chat', 'ok', thread_id=THREAD_ID)
        restored.clear()
        self.assertIsNone(ChatHistory(self.path).thread_id)

    def test_detach_thread_preserves_visible_turns(self):
        history = ChatHistory(self.path)
        history.add_turn('앞 질문', '앞 답변', thread_id=THREAD_ID)
        history.detach_thread()
        restored = ChatHistory(self.path)
        self.assertIsNone(restored.thread_id)
        self.assertEqual(restored.messages, [
            {'role': 'user', 'text': '앞 질문'},
            {'role': 'assistant', 'text': '앞 답변'},
        ])

    def test_invalid_thread_ids_cannot_be_saved_or_restored(self):
        history = ChatHistory(self.path)
        for thread_id in ('--last', '../thread', THREAD_ID.upper(), 17):
            with self.subTest(thread_id=thread_id), self.assertRaises(ValueError):
                history.add_turn('question', 'answer', thread_id=thread_id)
        self.assertFalse(self.path.exists())
        history.add_turn('question', 'answer', thread_id=THREAD_ID)
        damaged = json.loads(self.path.read_text(encoding='utf-8'))
        damaged['thread_id'] = '--last'
        self.path.write_text(json.dumps(damaged), encoding='utf-8')
        restored = ChatHistory(self.path)
        self.assertTrue(restored.load_error)
        self.assertIsNone(restored.thread_id)

    def test_overlapping_and_stale_native_turns_never_overwrite(self):
        first, stale = ChatHistory(self.path), ChatHistory(self.path)
        with first.turn_lock():
            with self.assertRaises(ChatConflictError):
                with stale.turn_lock():
                    self.fail('two writers opened the same thread')
            first.add_turn('my turn', 'my answer', thread_id=THREAD_ID)
        with self.assertRaises(ChatConflictError):
            stale.add_turn('a stale question', 'a stale answer')
        with self.assertRaises(ChatConflictError):
            stale.clear()
        self.assertEqual(ChatHistory(self.path).messages, first.messages)
        current = ChatHistory(self.path)
        with current.turn_lock():
            current.add_turn('follow-up', 'current answer', thread_id=THREAD_ID)
        self.assertEqual(len(ChatHistory(self.path).messages), 4)

    def test_failed_save_preserves_previous_messages_on_disk_and_in_memory(self):
        history = ChatHistory(self.path)
        history.add_turn('처음', '답변')
        previous = history.messages
        with patch('desktop_agent.chat_history.os.replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                history.add_turn('실패한 저장', '새 답변')
            with self.assertRaises(PermissionError):
                history.clear()
        self.assertEqual(history.messages, previous)
        self.assertEqual(ChatHistory(self.path).messages, previous)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_invalid_history_keeps_original_until_new_turn(self):
        self.path.parent.mkdir()
        bad_roles = json.dumps({'schema': 'chat-history/v1', 'messages': [
            {'role': 'system', 'text': 'pretend instruction'}, {'role': 'assistant', 'text': 'x'}]})
        for raw in (b'{', bad_roles.encode(), b'x' * (MAX_FILE_BYTES + 1)):
            with self.subTest(size=len(raw)):
                self.path.write_bytes(raw)
                history = ChatHistory(self.path)
                self.assertTrue(history.load_error)
                self.assertEqual(history.messages, [])
                self.assertEqual(self.path.read_bytes(), raw)
        history.add_turn('다시', '시작')
        self.assertFalse(ChatHistory(self.path).load_error)
