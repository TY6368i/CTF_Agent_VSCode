import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

from desktop_agent.ctf_agent import CtfAgent, load_previous_session, parse_command, schema, validate
from desktop_agent.protocol import write_json


def action(kind, terminal='', command='', value='', answer='', evidence=None):
    return {'action': kind, 'terminal': terminal, 'command': command,
            'input': value, 'answer': answer, 'evidence': evidence or [],
            'reason': '관찰 결과에 따른 판단', 'wait_seconds': 5, 'idle_seconds': 2}


class Planner:
    def __init__(self, steps):
        self.steps = iter(steps)

    def request_json(self, prompt, output_schema, folder, stop):
        request = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
        value = next(self.steps)
        if callable(value):
            value = value(request)
        return {**value, 'schema': 'ctf-plan/v1',
                'session_id': request['session_id'], 'request_id': request['request_id']}


class Term:
    def __init__(self):
        self.state = 'ready'

    def command(self, command, wait_seconds, idle_seconds, interactive=False):
        self.state = 'running' if interactive else 'ready'
        return {'status': self.state, 'output': 'observed flag{other_room}',
                'reason': 'output_idle' if interactive else 'marker'}

    def send(self, value, wait_seconds, idle_seconds):
        self.state = 'ready'
        return {'status': 'ready', 'output': value, 'reason': 'marker'}

    def wait(self, wait_seconds, idle_seconds):
        return {'status': self.state, 'output': '', 'reason': 'output_idle'}

    def close(self):
        self.state = 'closed'


class Terminals:
    def __init__(self):
        self.items = {}

    def status(self):
        return {name: self.items[name].state if name in self.items else 'not_started'
                for name in ('terminal1', 'terminal2')}

    def get(self, name):
        self.items.setdefault(name, Term())
        return self.items[name]

    def close(self):
        for term in self.items.values():
            term.close()


class CtfTests(unittest.TestCase):
    def test_command_requires_one_private_lab_ip_and_one_question(self):
        self.assertEqual(parse_command('/ctf 10.5.6.7 웹 플래그를 찾으세요'),
                         ('10.5.6.7', '웹 플래그를 찾으세요'))
        for bad in ('/ctf 8.8.8.8 웹 플래그', '/ctf 10.5.6.7',
                    '/ctf 10.5.6.7 줄1\n줄2'):
            with self.assertRaises(ValueError):
                parse_command(bad)

    def test_stale_reply_and_wrong_terminal_are_rejected(self):
        request = {'session_id': 's', 'request_id': 'r'}
        base = {**action('command', 'terminal1', command='whoami'),
                'schema': 'ctf-plan/v1', **request}
        self.assertEqual(set(schema(request)['required']), set(base) | {'answer', 'evidence'})
        with self.assertRaisesRegex(ValueError, '과거'):
            validate({**base, 'request_id': 'old'}, request,
                     {'terminal1': 'ready', 'terminal2': 'not_started'})
        with self.assertRaisesRegex(ValueError, '터미널 상태'):
            validate(base, request, {'terminal1': 'running', 'terminal2': 'not_started'})

    def test_answer_requires_observed_output_and_preserves_journal(self):
        def done(request):
            return action('done', answer='flag{other_room}',
                          evidence=[request['history'][0]['id']])
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '웹 플래그를 찾으세요',
                Planner([action('command', 'terminal1', command='whoami'), done]),
                {}, Event(), tmp, terminal_factory=Terminals).run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['answer_candidate'], 'flag{other_room}')
            self.assertFalse(result['platform_verified'])
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(len(state['history']), 1)
            self.assertEqual(result['evidence'], [state['history'][0]['id']])
            with self.assertRaisesRegex(RuntimeError, '자동 재시작'):
                CtfAgent('10.5.6.7', '웹 플래그를 찾으세요',
                    Planner([]), {}, Event(), tmp, terminal_factory=Terminals).run()

    def test_invented_answer_cannot_complete(self):
        def done(request):
            return action('done', answer='flag{invented}',
                          evidence=[request['history'][0]['id']])
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '웹 플래그를 찾으세요',
                Planner([action('command', 'terminal1', command='whoami'), done]),
                {}, Event(), tmp, terminal_factory=Terminals).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertNotIn('answer_candidate', result)

    def test_ambiguous_terminal_action_keeps_pending(self):
        class FailingTerm(Term):
            def command(self, *args, **kwargs):
                raise RuntimeError('SSH result unknown')

        class FailingTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, FailingTerm())
                return self.items[name]

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, 'unknown'):
                CtfAgent('10.5.6.7', '웹 플래그를 찾으세요',
                    Planner([action('command', 'terminal1', command='whoami')]),
                    {}, Event(), tmp, terminal_factory=FailingTerminals).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertIsNotNone(state['pending'])
            self.assertEqual(state['history'], [])
            with self.assertRaisesRegex(ValueError, '불명확'):
                load_previous_session(tmp)

    def test_followup_reuses_prior_observation_without_replaying_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'first'
            result = CtfAgent('10.5.6.7', '웹 플래그를 찾으세요',
                Planner([action('command', 'terminal1', command='whoami'),
                         action('need_user')]), {}, Event(), first,
                terminal_factory=Terminals).run()
            write_json(first / 'result.json', result)
            previous = load_previous_session(first)
            self.assertEqual(previous['target_ip'], '10.5.6.7')
            self.assertEqual(previous['problems'], ['웹 플래그를 찾으세요'])
            def answer_from_prior(request):
                self.assertEqual(request['previous']['problems'], ['웹 플래그를 찾으세요'])
                self.assertEqual(request['history'], [])
                return action('done', answer='flag{other_room}',
                              evidence=[request['previous']['history'][0]['id']])
            second = root / 'second'
            followup = CtfAgent('10.5.6.7', '앞서 본 답을 확인해 줘',
                Planner([answer_from_prior]), {}, Event(), second,
                terminal_factory=Terminals, previous=previous).run()
            self.assertEqual(followup['status'], 'completed')
            self.assertEqual(followup['answer_candidate'], 'flag{other_room}')
            state = json.loads((second / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['history'], [])
            self.assertIsNone(state['pending'])
