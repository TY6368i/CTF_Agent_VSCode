"""The optional Daybreak selection stays attached to every CLI request."""

import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

from desktop_agent.codex_planner import CodexPlanner, object_schema
from desktop_agent.protocol import write_json
from desktop_agent.settings import load_settings


THREAD = '018f4382-3829-786a-93f5-06615080f79a'
SCHEMA = object_schema({'answer': {'type': 'string'}})


class Runner:
    def __init__(self, version='codex-cli 0.169.0-alpha.11.1'):
        self.version = version
        self.calls = []

    def __call__(self, argv, *, folder, **kwargs):
        self.calls.append(argv)
        if '--version' in argv:
            return {'returncode': 0, 'stdout': self.version, 'stderr': ''}
        if 'login' in argv:
            return {'returncode': 0, 'stdout': 'Logged in using ChatGPT', 'stderr': ''}
        write_json(Path(folder) / 'response.json', {'answer': 'ok'})
        if '--json' in argv:
            events = [{'type': 'thread.started', 'thread_id': THREAD},
                      {'type': 'turn.completed'}]
            (Path(folder) / 'codex.stdout.txt').write_text(
                ''.join(json.dumps(event) + '\n' for event in events), encoding='utf-8')
        return {'returncode': 0, 'stdout': '', 'stderr': ''}


class DaybreakOptionTests(unittest.TestCase):
    def test_setting_is_opt_in_boolean_and_old_settings_stay_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIs(load_settings(tmp)['codex_daybreak'], False)
            path = Path(tmp) / 'settings.json'
            write_json(path, {'codex_daybreak': True})
            self.assertIs(load_settings(tmp)['codex_daybreak'], True)
            write_json(path, {'codex_daybreak': 'true'})
            with self.assertRaisesRegex(ValueError, 'Daybreak 설정'):
                load_settings(tmp)

    def test_old_or_unrecognized_selected_cli_stops_before_login(self):
        for version in ('codex-cli 0.162.1', 'codex-cli 0.163.0-alpha.1', 'unknown'):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                runner = Runner(version)
                planner = CodexPlanner(config={'codex_daybreak': True}, runner=runner,
                                       command=['codex'])
                with self.assertRaisesRegex(RuntimeError, '0.163.0 이상'):
                    planner.diagnose(tmp, Event())
                self.assertEqual(len(runner.calls), 1)

    def test_enabled_selection_is_on_plans_and_new_and_resumed_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Runner()
            planner = CodexPlanner(config={'codex_daybreak': True}, runner=runner,
                                   command=['codex'])
            planner.diagnose(Path(tmp) / 'diagnostics', Event())
            self.assertEqual(planner.request_json('plan', SCHEMA, Path(tmp) / 'plan', Event()),
                             {'answer': 'ok'})
            _, first_thread = planner.request_chat('first', SCHEMA, Path(tmp) / 'first', Event())
            _, second_thread = planner.request_chat('second', SCHEMA, Path(tmp) / 'second',
                                                    Event(), thread_id=first_thread)
            self.assertEqual((first_thread, second_thread), (THREAD, THREAD))
            for argv in runner.calls[2:]:
                self.assertIn('daybreak=true', argv)
                self.assertEqual(argv[argv.index('daybreak=true') - 1], '-c')
            self.assertIn('resume', runner.calls[-1])

    def test_disabled_selection_has_no_daybreak_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Runner()
            planner = CodexPlanner(runner=runner, command=['codex'])
            planner.request_json('plan', SCHEMA, tmp, Event())
            self.assertNotIn('daybreak=true', runner.calls[-1])


if __name__ == '__main__':
    unittest.main()
