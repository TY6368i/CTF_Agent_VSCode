import math
import tempfile
import threading
import unittest
from pathlib import Path

from desktop_agent.budget import BudgetExpired, RunBudget
from desktop_agent.protocol import write_json
from desktop_agent.settings import load_settings


class CtfBudgetTests(unittest.TestCase):
    def test_no_deadline_still_obeys_user_stop(self):
        clock_value = [10.0]
        event = threading.Event()
        budget = RunBudget(event, seconds=None, clock=lambda: clock_value[0])
        clock_value[0] = 1_000_000.0
        self.assertTrue(math.isinf(budget.remaining()))
        self.assertFalse(budget.is_set())
        self.assertFalse(budget.wait(0))
        budget.check()
        event.set()
        self.assertTrue(budget.wait(0))
        with self.assertRaises(InterruptedError):
            budget.check()

    def test_zero_seconds_remains_immediately_expired(self):
        budget = RunBudget(seconds=0)
        self.assertEqual(budget.remaining(), 0)
        with self.assertRaises(BudgetExpired):
            budget.check()

    def test_ctf_deadline_setting_defaults_to_zero_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_settings(tmp)['ctf_max_seconds'], 0)
            path = Path(tmp) / 'settings.json'
            for value in (1, 86400):
                write_json(path, {'ctf_max_seconds': value})
                self.assertEqual(load_settings(tmp)['ctf_max_seconds'], value)
            for value in (-1, 86401, True, None):
                write_json(path, {'ctf_max_seconds': value})
                with self.assertRaises(ValueError):
                    load_settings(tmp)

    def test_ctf_step_setting_defaults_to_zero_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_settings(tmp)['ctf_max_steps'], 0)
            path = Path(tmp) / 'settings.json'
            for value in (1, 100000):
                write_json(path, {'ctf_max_steps': value})
                self.assertEqual(load_settings(tmp)['ctf_max_steps'], value)
            for value in (-1, 100001, True, None):
                write_json(path, {'ctf_max_steps': value})
                with self.assertRaises(ValueError):
                    load_settings(tmp)


if __name__ == '__main__':
    unittest.main()
