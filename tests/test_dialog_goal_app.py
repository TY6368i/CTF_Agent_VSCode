"""Exercise goal conversations through the Windows composer and its COM worker."""

from contextlib import ExitStack
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from desktop_agent.chat_history import ChatHistory
from desktop_agent.dialog_goal_runner import CONTINUE_MESSAGE


@unittest.skipUnless(sys.platform == 'win32', 'Windows 작업창 필요')
class DialogGoalAppTests(unittest.TestCase):
    def setUp(self):
        import app

        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(app, 'DATA', self.root))
        stack.enter_context(patch.object(app.App, '_start_dashboard'))
        stack.enter_context(patch.object(app, 'load_key', return_value=''))
        stack.enter_context(patch.object(app, 'CodexPlanner', autospec=True))
        self.ssh = stack.enter_context(patch.object(app, 'SSHTransport', autospec=True))
        self.ctf = stack.enter_context(patch.object(app, 'CtfAgent', autospec=True))
        self.answer = stack.enter_context(patch('desktop_agent.dialog_goal_runner.answer_goal_turn'))
        self.ui = app.App()
        self.ui.withdraw()
        self.addCleanup(self.close_window)

    def close_window(self):
        from tkinter import TclError

        self.ui.close()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                self.ui.update()
                if not self.ui.winfo_exists():
                    return
            except TclError:
                return
            time.sleep(.01)
        self.fail('작업창 종료 시간 초과')

    def drive_until(self, ready):
        deadline = time.monotonic() + 5
        while not ready() and time.monotonic() < deadline:
            self.ui.update()
            time.sleep(.01)
        self.assertTrue(ready(), self.ui.output.get('1.0', 'end-1c'))

    def test_goal_auto_continues_then_waits_for_user_and_completes(self):
        goal = '회의 안내문을 작성해 줘'
        followup = '내일 오전 10시로 해 줘'
        thread = str(uuid4())
        self.answer.side_effect = [
            ('회의 목적을 초안에 반영했습니다.', thread, 'active'),
            ('회의가 몇 시인가요?', thread, 'needs_input'),
            ('내일 오전 10시에 회의를 시작합니다.', thread, 'goal_met'),
        ]
        self.ui._composer_set(goal)
        self.ui._start_dialog_goal('goal', None)
        self.drive_until(lambda: not self.ui.busy)
        self.assertEqual(self.ui.dialog_goal.snapshot()['status'], 'active')
        self.assertEqual(self.answer.call_count, 2)
        self.assertEqual(self.answer.call_args_list[1].args[0], CONTINUE_MESSAGE)
        self.assertEqual(self.answer.call_args_list[1].kwargs['thread_id'], thread)
        self.ui._composer_set(followup)
        self.ui.submit()
        self.drive_until(lambda: not self.ui.busy)
        self.assertEqual(self.ui.dialog_goal.snapshot()['status'], 'completed')
        self.assertEqual(self.answer.call_count, 3)
        self.assertEqual(self.answer.call_args.kwargs['thread_id'], thread)
        messages = ChatHistory(self.root / 'conversation.json').messages
        self.assertEqual([m['text'] for m in messages[::2]], [goal, CONTINUE_MESSAGE, followup])
        self.assertIn(messages[-1]['text'], self.ui.output.get('1.0', 'end-1c'))
        self.ctf.assert_not_called()
        self.ssh.assert_not_called()

    def test_cancelled_turn_retains_draft_and_resumes_only_when_requested(self):
        completed_thread = str(uuid4())
        new_thread = str(uuid4())
        started = Event()
        goal = '어제 기록을 세 문장으로 요약해 줘'

        def interrupt_while_generating(*args, **kwargs):
            started.set()
            budget = args[5]
            if not budget.event.wait(4):
                raise AssertionError('중지 신호가 전달되지 않았습니다.')
            return '취소된 답변', completed_thread, 'active'

        initial = ChatHistory(self.root / 'conversation.json')
        initial.add_turn('주제는 독서 모임이야', '알겠습니다.', thread_id=completed_thread)
        self.ui._refresh_conversation()
        self.answer.side_effect = interrupt_while_generating
        self.ui._composer_set(goal)
        self.ui._start_dialog_goal('timed', 2)
        self.drive_until(started.is_set)
        self.ui._stop_now()
        self.drive_until(lambda: not self.ui.busy)
        paused = self.ui.dialog_goal.snapshot()
        self.assertEqual(paused['status'], 'paused')
        self.assertEqual(paused['pending_message'], goal)
        self.assertEqual(self.answer.call_count, 1)
        self.assertEqual(ChatHistory(self.root / 'conversation.json').messages, initial.messages)
        self.answer.side_effect = [('독서 모임을 요약했습니다.', new_thread, 'goal_met')]
        self.ui._resume_dialog_goal()
        self.drive_until(lambda: not self.ui.busy)
        self.assertEqual(self.answer.call_args.args[0], goal)
        self.assertIsNone(self.answer.call_args.kwargs['thread_id'])
        self.assertEqual(self.answer.call_args.args[1], initial.messages)
        self.assertEqual(self.ui.dialog_goal.snapshot()['status'], 'completed')
        self.assertEqual(ChatHistory(self.root / 'conversation.json').thread_id, new_thread)
        self.ctf.assert_not_called()
        self.ssh.assert_not_called()
