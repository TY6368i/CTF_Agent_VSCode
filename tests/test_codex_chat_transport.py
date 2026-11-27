import json
import tempfile
from pathlib import Path
from threading import Event
import unittest

from desktop_agent.codex_planner import CodexPlanner, object_schema


THREAD = '018f4382-3829-786a-93f5-06615080f79a'
OTHER = '923d75d0-c0fc-46e1-b454-18f599b4a546'
SCHEMA = object_schema({'answer': {'type': 'string'}})


class ChatRunner:
    def __init__(self):
        self.calls = []
        self.events = [
            {'type': 'thread.started', 'thread_id': THREAD},
            {'type': 'item.completed', 'item': {'text': 'A' * 14000}},
            {'type': 'turn.completed'}]

    def __call__(self, argv, *, folder, stdin_path, **kwargs):
        self.calls.append((argv, Path(stdin_path).read_text(encoding='utf-8')))
        (folder / 'response.json').write_text('{"answer":"ok"}', encoding='utf-8')
        (folder / 'codex.stdout.txt').write_text(
            ''.join(json.dumps(event) + '\n' for event in self.events), encoding='utf-8')
        return {'returncode': 0, 'stdout': 'only the tail', 'stderr': ''}


class CodexChatTransportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.runner = ChatRunner()
        self.planner = CodexPlanner(command=['codex'], runner=self.runner)

    def test_create_and_resume_with_explicit_thread_only_and_validated_event_file(self):
        message = '첫 질문'
        reply, actual = self.planner.request_chat(message, SCHEMA, self.folder / 'one', Event())
        self.assertEqual((reply, actual), ({'answer': 'ok'}, THREAD))
        photo = self.folder / 'given.png'
        photo.write_bytes(b'prepared photo')
        self.planner.request_chat('그 다음은?', SCHEMA, self.folder / 'two', Event(),
                                  thread_id=actual, images=[photo])
        first, second = self.runner.calls
        self.assertNotIn('resume', first[0])
        self.assertEqual(first[1], message)
        self.assertEqual(second[1], '그 다음은?')
        self.assertEqual(second[0][-2:], [THREAD, '-'])
        self.assertLess(second[0].index('read-only'), second[0].index('resume'))
        self.assertEqual(second[0][second[0].index('--image') + 1], str(photo))
        for argv, prompt in self.runner.calls:
            for token in ('--ephemeral', '--last', prompt):
                self.assertNotIn(token, argv)
            for token in ('--sandbox', 'read-only', '--json', '--output-last-message',
                          '--output-schema', 'features.shell_tool=false', 'web_search="disabled"'):
                self.assertIn(token, argv)

    def test_unknown_resume_or_incomplete_event_stream_never_returns_reply(self):
        for i, events in enumerate((
                [{'type': 'thread.started', 'thread_id': OTHER}, {'type': 'turn.completed'}],
                [{'type': 'thread.started', 'thread_id': THREAD}],
                [{'type': 'thread.started', 'thread_id': THREAD}, {'type': 'turn.failed'}],
                [{'type': 'thread.started', 'thread_id': THREAD}] * 2 + [{'type': 'turn.completed'}])):
            with self.subTest(events=events):
                self.runner.events = events
                path = self.folder / str(i)
                with self.assertRaises(ValueError):
                    self.planner.request_chat('hello', SCHEMA, path, Event(), thread_id=THREAD)
                status = json.loads((path / 'codex_status.json').read_text(encoding='utf-8'))
                self.assertEqual(status['status'], 'failed')
                with self.assertRaises(RuntimeError):
                    self.planner.request_chat('replay', SCHEMA, path, Event(), thread_id=THREAD)

    def test_reject_thread_names_and_old_event_files_before_launch(self):
        for bad in ('--last', '', 'other thread', 42):
            with self.subTest(thread=bad), self.assertRaises(ValueError):
                self.planner.request_chat('hello', SCHEMA, self.folder, Event(), thread_id=bad)
        (self.folder / 'codex.stdout.txt').write_text('', encoding='utf-8')
        with self.assertRaises(RuntimeError):
            self.planner.request_chat('hello', SCHEMA, self.folder, Event())
        self.assertFalse(self.runner.calls)
