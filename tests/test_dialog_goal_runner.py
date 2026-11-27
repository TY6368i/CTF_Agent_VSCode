from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from desktop_agent.budget import BudgetExpired
from desktop_agent.chat_history import ChatHistory
from desktop_agent.dialog_goal import DialogGoal
from desktop_agent.dialog_goal_runner import CONTINUE_MESSAGE, run_goal_dialog, remember_cancelled_chat


class DialogGoalRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = 1000
        self.store = DialogGoal(self.root, clock=lambda: self.now)
        self.history = ChatHistory(self.root / 'conversation.json')
        self.planner = Mock()
        self.stop = Event()
        self.thread = str(uuid4())

    def run_dialog(self, message):
        return run_goal_dialog(self.store, self.history, self.planner, message,
                               self.root / 'turn', self.stop)

    def test_cancel_then_retry_rebuilds_from_committed_pairs(self):
        self.history.add_turn('제목 정하기', '결정한 제목', thread_id=self.thread)
        self.store.configure('서문과 결론 작성')

        def cancel(*args, **kwargs):
            self.stop.set()
            return '취소된 답변', self.thread, 'active'

        with patch('desktop_agent.dialog_goal_runner.answer_goal_turn', side_effect=cancel):
            with self.assertRaises(InterruptedError):
                self.run_dialog('그 제목으로 써 줘')
        self.assertEqual(self.store.snapshot()['status'], 'paused')
        message = self.store.snapshot()['pending_message']
        self.assertEqual(message, '그 제목으로 써 줘')
        self.history = ChatHistory(self.history.path)
        self.store = DialogGoal(self.root, clock=lambda: self.now)
        self.stop.clear()
        self.store.resume()
        with patch('desktop_agent.dialog_goal_runner.answer_goal_turn', side_effect=[
                ('서문 작성', self.thread, 'active'), ('결론 작성', self.thread, 'goal_met')
        ]) as answer:
            self.assertEqual(self.run_dialog(message)['status'], 'completed')
        first, second = answer.call_args_list
        self.assertIsNone(first.kwargs['thread_id'])
        self.assertEqual(first.args[0], message)
        self.assertEqual([row['text'] for row in first.args[1]], ['제목 정하기', '결정한 제목'])
        self.assertEqual(second.kwargs['thread_id'], self.thread)
        self.assertEqual(second.args[0], CONTINUE_MESSAGE)
        self.assertEqual(self.history.messages[-1]['text'], '결론 작성')
        self.assertEqual(self.store.snapshot()['pending_message'], '')

    def test_budget_spans_multiple_model_turns_and_rejects_late_answer(self):
        self.store.configure('서문과 결론 작성', 'timed', 10)

        def first(*args, **kwargs):
            self.now += 6
            return '서문', self.thread, 'active'

        def second(*args, **kwargs):
            self.assertLessEqual(args[5].remaining(), 4)
            self.now += 5
            return '늦은 결론', self.thread, 'goal_met'

        with patch('desktop_agent.dialog_goal_runner.answer_goal_turn',
                   side_effect=lambda *a, **kw: (first if self.now == 1000 else second)(*a, **kw)):
            with self.assertRaises(BudgetExpired):
                self.run_dialog('시작해 줘')
        self.assertEqual([row['text'] for row in self.history.messages], ['시작해 줘', '서문'])
        self.assertEqual(self.store.snapshot()['pending_message'], CONTINUE_MESSAGE)
        self.assertEqual(self.store.snapshot()['status'], 'expired')

    def test_finished_transcript_commit_recovered_without_second_cli_call(self):
        self.store.configure('보고서 도입 작성')
        commit = uuid4().hex
        self.store.begin_turn('도입을 써 줘', revision=commit)
        self.history.add_turn('도입을 써 줘', '저장된 도입', thread_id=self.thread, revision=commit)
        # Simulate loss of the process between the transcript commit and checkpoint update.
        self.history = ChatHistory(self.history.path)
        self.store = DialogGoal(self.root, clock=lambda: self.now)
        with patch('desktop_agent.dialog_goal_runner.answer_goal_turn') as answer:
            self.assertEqual(self.run_dialog('도입을 써 줘')['status'], 'answered')
            answer.assert_not_called()
        self.assertEqual(len(self.history.messages), 2)
        self.assertEqual(self.store.snapshot()['pending_message'], '')

    def test_cancelled_ordinary_question_is_available_when_user_rephrases_on_resume(self):
        question = '어제 정한 책 제목을 요약해 줘'
        with self.history.turn_lock(), self.assertRaises(InterruptedError):
            with remember_cancelled_chat(self.store, question):
                raise InterruptedError
        self.assertEqual(self.store.snapshot()['pending_message'], question)
        self.store.resume()
        with patch('desktop_agent.dialog_goal_runner.answer_goal_turn',
                   return_value=('한 문장 요약', self.thread, 'goal_met')) as answer:
            self.run_dialog('한 문장으로 해 줘')
        self.assertEqual(answer.call_args.args[2]['interrupted_user_message'], question)
        self.assertEqual(self.history.messages[-1]['text'], '한 문장 요약')


if __name__ == '__main__':
    unittest.main()
