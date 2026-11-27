from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from desktop_agent.dialog_goal import DialogGoal


class DialogGoalTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 1000.0
        self.goal = self.open()

    def open(self):
        return DialogGoal(self.root, clock=lambda: self.now)

    def test_pause_freezes_time_and_keeps_question_across_restart(self):
        self.goal.configure('보고서 초안 작성', 'timed', 20)
        self.goal.begin_turn('표의 순서를 정리해 줘', revision='r1')
        self.now += 2.25
        self.goal.pause()
        self.now += 3600
        restarted = self.open()
        checkpoint = restarted.resume()
        self.assertEqual(checkpoint['remaining_seconds'], 18)
        self.assertEqual(checkpoint['pending_message'], '표의 순서를 정리해 줘')
        restarted.begin_turn(checkpoint['pending_message'], revision='r2')
        with self.assertRaises(ValueError):
            self.goal.finish_turn()
        self.now += 17.5
        self.assertEqual(restarted.snapshot()['remaining_seconds'], 1)
        self.now += 0.25
        expired = restarted.snapshot()
        self.assertEqual(expired['status'], 'expired')
        self.assertEqual(expired['remaining_seconds'], 0)
        self.assertEqual(expired['pending_revision'], 'r2')
        with self.assertRaises(ValueError):
            restarted.finish_turn(completed=True)
        with self.assertRaises(ValueError):
            restarted.resume()
        renewed = restarted.resume(seconds=12)
        self.assertEqual(renewed['remaining_seconds'], 12)
        self.assertEqual(renewed['pending_message'], checkpoint['pending_message'])

    def test_duplicate_request_and_late_completion_after_reset(self):
        first = self.goal
        second = self.open()
        first.configure('문서 요약')
        first.begin_turn('한 문단 요약', revision='r1')
        with self.assertRaises(ValueError):
            second.begin_turn('한 문단 요약', revision='r2')
        with self.assertRaises(ValueError):
            second.configure('다른 목표')
        second.clear()
        second.configure('다른 목표')
        second.begin_turn('새 요청', revision='r2')
        with self.assertRaises(ValueError):
            first.finish_turn(completed=True)
        saved = second.finish_turn(completed=True)
        self.assertEqual(saved['status'], 'completed')
        self.assertEqual(saved['pending_message'], '')
        self.assertIsNone(saved['pending_revision'])
        self.assertEqual(self.open().snapshot(), saved)

    def test_recovery_only_settles_exact_transcript_commit(self):
        self.goal.configure('문서 요약')
        self.goal.begin_turn('같은 문장', revision='expected')
        new_client = self.open()
        with self.assertRaises(ValueError):
            new_client.settle_saved_turn('같은 문장', 'old')
        with self.assertRaises(ValueError):
            new_client.settle_saved_turn('다른 문장', 'expected')
        self.assertEqual(new_client.snapshot()['pending_revision'], 'expected')
        saved = new_client.settle_saved_turn('같은 문장', 'expected')
        self.assertEqual(saved['pending_message'], '')
        self.assertEqual(saved['status'], 'active')

    def test_steering_on_retry_survives_another_interruption(self):
        self.goal.configure('회의 자료 작성')
        self.goal.begin_turn('지난 분기 실적을 표로 정리', revision='draft')
        self.goal.pause()
        self.goal.resume()
        steered = self.goal.begin_turn('행을 부서별로 나눠 줘', revision='revised')
        self.assertEqual(steered['pending_origin'], '지난 분기 실적을 표로 정리')
        self.goal.pause()
        restarted = self.open()
        resumed = restarted.resume()
        retry = restarted.begin_turn(resumed['pending_message'], revision='third')
        self.assertEqual(retry['pending_origin'], '지난 분기 실적을 표로 정리')
        self.assertEqual(retry['pending_message'], '행을 부서별로 나눠 줘')
        saved = restarted.settle_saved_turn(retry['pending_message'], 'third', completed=True)
        self.assertIsNone(saved['pending_origin'])
        self.assertEqual(saved['status'], 'completed')

    def test_migration_preserves_paused_message(self):
        old_root = self.root / 'old'
        old_root.mkdir()
        db = sqlite3.connect(old_root / 'dialog-goal.sqlite3')
        try:
            with db:
                db.execute("""CREATE TABLE dialog_goal (
                    id INTEGER PRIMARY KEY, goal TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
                    remaining REAL, started REAL, pending TEXT NOT NULL, owner TEXT, pending_revision TEXT,
                    seconds INTEGER)""")
                db.execute("""INSERT INTO dialog_goal VALUES (
                    1, '요약', 'timed', 'paused', 30, NULL, '내용 정리', NULL, 'old', 60)""")
        finally:
            db.close()
        migrated = DialogGoal(old_root, clock=lambda: self.now)
        active = migrated.resume()
        self.assertEqual(active['remaining_seconds'], 30)
        self.assertEqual(active['pending_message'], '내용 정리')
        self.assertIsNone(active['pending_origin'])
        self.assertEqual(migrated.begin_turn('짧게 요약')['pending_origin'], '내용 정리')


if __name__ == '__main__':
    unittest.main()
