import tempfile
import unittest
import os
import shutil
from pathlib import Path
from threading import Event
from unittest.mock import Mock

from desktop_agent.ignite_agent import IgniteAgent, target_ip, schema, validate, verified_candidates, normalize_timing
from desktop_agent.interactive_ssh import Terminal


class FakePlanner:
    def __init__(self, actions):
        self.actions = iter(actions)
        self.requests = []
    def request_json(self, prompt, output_schema, folder, stop):
        request = __import__('json').loads((folder / 'request.json').read_text(encoding='utf-8'))
        self.requests.append(request)
        result = next(self.actions).copy()
        result.update(schema='ignite-plan/v1', session_id=request['session_id'],
                      request_id=request['request_id'])
        return result


class FakeTerm:
    def __init__(self):
        self.state = 'ready'
    def command(self, command, wait_seconds, idle_seconds, interactive=False):
        self.state = 'running' if interactive else 'ready'
        return {'status': self.state, 'output': 'test-output: ' + command,
                'reason': 'output_idle' if interactive else 'marker'}
    def send(self, value, wait_seconds, idle_seconds):
        self.state = 'ready'
        return {'status': 'ready', 'output': 'candidate: ' + value, 'reason': 'marker'}
    def wait(self, wait_seconds, idle_seconds):
        return {'status': self.state, 'output': '', 'reason': 'output_idle'}
    def close(self):
        self.state = 'closed'


class FakeTerminals:
    def __init__(self):
        self.items = {}
        self.closed = False
    def get(self, name):
        self.items.setdefault(name, FakeTerm())
        return self.items[name]
    def status(self):
        return {key: self.items[key].state if key in self.items else 'not_started'
                for key in ('terminal1', 'terminal2')}
    def close(self):
        self.closed = True
        for value in self.items.values():
            value.close()


def action(kind, terminal='', command='', value='', evidence=None, flags=None):
    return {'action': kind, 'terminal': terminal, 'command': command, 'input': value,
            'wait_seconds': 5, 'idle_seconds': 2, 'reason': 'test reason',
            'flags': flags or {'user': '', 'root': ''}, 'evidence': evidence or []}


class IgniteTests(unittest.TestCase):
    def test_default_has_no_global_step_cap_beyond_sixty(self):
        planner = FakePlanner([action('interactive_start', 'terminal1', command='long-command')]
                              + [action('wait', 'terminal1') for _ in range(60)]
                              + [action('need_user')])
        messages = []
        with tempfile.TemporaryDirectory() as tmp:
            result = IgniteAgent('10.1.2.3', planner, {}, Event(), tmp,
                                 log=messages.append, terminal_factory=FakeTerminals).run()
        self.assertEqual(result['status'], 'needs_user')
        self.assertEqual(len(planner.requests), 62)
        self.assertIsNone(planner.requests[60]['steps_remaining'])
        self.assertIsNone(planner.requests[60]['run_time_limit_seconds'])
        self.assertIn('전체 시간 제한 없음 · 전체 단계 제한 없음', messages[0])

    def test_configured_step_cap_pauses_after_exact_count(self):
        planner = FakePlanner([action('interactive_start', 'terminal1', command='long-command'),
                               action('wait', 'terminal1')])
        messages = []
        with tempfile.TemporaryDirectory() as tmp:
            result = IgniteAgent('10.1.2.3', planner,
                                 {'ctf_max_steps': 2, 'ctf_max_seconds': 3600}, Event(), tmp,
                                 log=messages.append, terminal_factory=FakeTerminals).run()
        self.assertEqual(result['status'], 'paused')
        self.assertEqual([request['steps_remaining'] for request in planner.requests], [2, 1])
        self.assertEqual(planner.requests[0]['run_time_limit_seconds'], 3600)
        self.assertIn('전체 최대 3600초 · 최대 2단계', messages[0])

    def test_observed_interactive_result_preserves_running_and_hides_input(self):
        observer = Mock()
        plans = [action('interactive_start', 'terminal1', command='interactive-test-command'),
                 action('input', 'terminal1', value='private-test-value'), action('need_user')]
        with tempfile.TemporaryDirectory() as tmp:
            IgniteAgent('10.1.2.3', FakePlanner(plans), {}, Event(), tmp,
                        terminal_factory=FakeTerminals, observer=observer).run()
        results = [call for call in observer.emit.call_args_list if call.args[0] == 'result']
        self.assertEqual([call.args[1] for call in results], ['running', 'success'])
        self.assertNotIn('private-test-value', str(observer.mock_calls))
        self.assertNotIn('interactive-test-command', str(observer.mock_calls))

    def test_wait_values_are_bounded_without_changing_command_or_model_reply(self):
        raw = action('command', 'terminal1', command='whoami')
        raw.update(wait_seconds=120, idle_seconds=0)
        fixed, changes = normalize_timing(raw)
        self.assertEqual((fixed['wait_seconds'], fixed['idle_seconds']), (60, 2))
        self.assertEqual(raw['wait_seconds'], 120)
        self.assertEqual(fixed['command'], 'whoami')
        self.assertEqual(changes['wait_seconds']['requested'], 120)
        invalid = {**raw, 'wait_seconds': '120'}
        self.assertEqual(normalize_timing(invalid)[0]['wait_seconds'], '120')

    def test_ignored_timing_fields_for_need_user_can_be_zero(self):
        raw = action('need_user')
        raw.update(wait_seconds=0, idle_seconds=0)
        fixed, _ = normalize_timing(raw)
        self.assertEqual((fixed['wait_seconds'], fixed['idle_seconds']), (1, 1))

    def test_ignite_run_accepts_bounded_timing_and_records_adjustment(self):
        raw = action('command', 'terminal1', command='whoami')
        raw.update(wait_seconds=0, idle_seconds=30)
        with tempfile.TemporaryDirectory() as tmp:
            result = IgniteAgent('10.1.2.3', FakePlanner([raw, action('need_user')]),
                                 {}, Event(), tmp, terminal_factory=FakeTerminals).run()
            self.assertEqual(result['status'], 'needs_user')
            command_dir = next(path.parent for path in Path(tmp).glob('*/accepted.json')
                               if __import__('json').loads(path.read_text())['action'] == 'command')
            self.assertEqual(__import__('json').loads((command_dir / 'timing-adjustment.json').read_text())['wait_seconds']['used'], 15)
            self.assertEqual(__import__('json').loads((command_dir / 'accepted.json').read_text())['idle_seconds'], 8)

    def test_ignite_rejection_records_field_diagnostics(self):
        raw = action('command', 'terminal1', command='whoami')
        raw.update(reason='', wait_seconds=20)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'reason'):
                IgniteAgent('10.1.2.3', FakePlanner([raw]), {}, Event(),
                            tmp, terminal_factory=FakeTerminals).run()
            diagnostic = __import__('json').loads(next(Path(tmp).glob('*/validation-error.json')).read_text(encoding='utf-8'))
            self.assertEqual(diagnostic['reason_length'], 0)
            self.assertEqual(diagnostic['wait_seconds'], 20)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'local Bash transport test')
    def test_real_shell_prompt_does_not_enter_interactive_program(self):
        terminal = Terminal(['bash', '--noprofile', '--norc', '-i'], Event(), 'local')
        try:
            first = terminal.command('read v; printf "received:%s\\n" "$v"', 2, 1,
                                     interactive=True)
            self.assertEqual(first['status'], 'running')
            self.assertNotIn('received:__IGNITE', first['output'])
            second = terminal.send('hello', 3, 1)
            self.assertEqual(second['status'], 'ready')
            self.assertIn('received:hello', second['output'])
        finally:
            terminal.close()

    def test_target_scope(self):
        self.assertEqual(target_ip('10.1.2.3'), '10.1.2.3')
        for bad in ('127.0.0.1', '192.168.1.1', '8.8.8.8', 'abc', '10.0.0.1/24'):
            with self.assertRaises(ValueError):
                target_ip(bad)

    def test_running_terminal_cannot_start_duplicate(self):
        request = {'session_id': 's', 'request_id': 'r'}
        value = {**action('command', 'terminal1', command='whoami'), 'schema': 'ignite-plan/v1', **request}
        with self.assertRaisesRegex(ValueError, '실행 중'):
            validate(value, request, {'terminal1': 'running', 'terminal2': 'not_started'})

    def test_candidate_output_must_match_evidence(self):
        history = [dict(id='u', result={'output': 'abcd1234'}),
                   dict(id='r', result={'output': 'ffffeeee'})]
        plan = {'evidence': ['u', 'r'], 'flags': {'user': 'abcd1234', 'root': 'ffffeeee'}}
        self.assertTrue(verified_candidates(plan, history))
        self.assertFalse(verified_candidates({**plan, 'flags': {'user': 'guess', 'root': 'ffffeeee'}}, history))
        self.assertFalse(verified_candidates({**plan, 'evidence': ['u', 'u']}, history))

    def test_two_terminals_and_pending_cleared_only_after_result(self):
        fake = FakeTerminals()
        actions = [action('interactive_start', 'terminal1', command='long-command'),
                   action('command', 'terminal2', command='short-command'),
                   action('input', 'terminal1', value='abcd1234'),
                   action('command', 'terminal2', command='ffffeeee'),
                   action('done', evidence=['PLACEHOLDER'], flags={'user': 'abcd1234', 'root': 'ffffeeee'})]
        # Use a planner that picks actual evidence IDs from the journal.
        class JournalPlanner(FakePlanner):
            def request_json(self, prompt, output_schema, folder, stop):
                value = super().request_json(prompt, output_schema, folder, stop)
                if value['action'] == 'done':
                    request = __import__('json').loads((folder / 'request.json').read_text(encoding='utf-8'))
                    value['evidence'] = [request['history'][2]['id'], request['history'][3]['id']]
                return value
        with tempfile.TemporaryDirectory() as tmp:
            agent = IgniteAgent('10.1.2.3', JournalPlanner(actions), {}, Event(),
                                tmp, terminal_factory=lambda: fake)
            result = agent.run()
            self.assertEqual(result['status'], 'completed')
            self.assertFalse(result['platform_verified'])
            journal = __import__('json').loads((Path(tmp) / 'ignite-session.json').read_text())
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(journal['history']), 4)
            self.assertTrue(fake.closed)


if __name__ == '__main__':
    unittest.main()
