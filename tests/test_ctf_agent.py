import json
import os
import base64
import re
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from desktop_agent.ctf_agent import (CtfAgent, load_previous_session, parse_command,
                                     parse_dreamhack_command, check_dreamhack_network_literals,
                                     latest_session_folder, schema, validate,
                                     KALI_ANALYSIS_TOOLS, investigation_digest,
                                     _negative_result, _recent_static_drift,
                                     _recent_dynamic_stagnation,
                                     _tool_probe_command, _thread_delta)
from desktop_agent.protocol import write_json


def action(kind, terminal='', command='', value='', answer='', evidence=None):
    return {'action': kind, 'terminal': terminal, 'command': command,
            'input': value, 'answer': answer, 'evidence': evidence or [],
            'reason': '관찰 결과에 따른 판단', 'wait_seconds': 5, 'idle_seconds': 2}


class Planner:
    def __init__(self, steps):
        self.steps = iter(steps)
        self.images_seen = []

    def request_json(self, prompt, output_schema, folder, stop, *, images=()):
        self.images_seen.append(tuple(images))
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
    def test_explicit_photo_is_attached_to_each_codex_plan_and_followup(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo = root / 'screen.png'
            Image.new('RGB', (24, 16), 'green').save(photo)
            first = root / 'first'
            planner = Planner([action('need_user')])
            result = CtfAgent('10.5.6.7', 'image question', planner, {}, Event(), first,
                              terminal_factory=Terminals, image_paths=[photo]).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual(len(planner.images_seen[0]), 1)
            snapshot = Path(planner.images_seen[0][0])
            self.assertTrue(snapshot.is_file())
            write_json(first / 'result.json', result)
            previous = load_previous_session(first)
            def check_followup(request):
                self.assertNotIn('snapshot', request['previous']['images'][0])
                self.assertNotIn('snapshot', request['images'][0])
                return action('need_user')

            continued = Planner([check_followup])
            CtfAgent('10.5.6.7', 'next image question', continued, {}, Event(),
                     root / 'second', terminal_factory=Terminals, previous=previous).run()
            self.assertEqual(continued.images_seen[0], (str(snapshot),))

    def test_long_terminal_output_is_observed_and_replanned_without_replay(self):
        terminals = Terminals()
        terminal = Mock(state='ready')
        large = 'BEGIN\n' + 'x' * 24000 + '\nEND'

        def command(*args, **kwargs):
            terminal.state = 'ready'
            return {'status': 'ready', 'output': large, 'reason': 'marker_output_truncated',
                    'truncated': True, 'total_bytes': 48000}

        terminal.command.side_effect = command
        terminals.items['terminal1'] = terminal
        observer = Mock()
        logs = []

        def next_plan(request):
            row = request['history'][0]
            self.assertTrue(row['result']['truncated'])
            self.assertTrue(row['result']['output'].startswith('BEGIN'))
            self.assertTrue(row['result']['output'].endswith('END'))
            self.assertEqual(request['terminal_states']['terminal1'], 'ready')
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', 'test analysis',
                Planner([action('command', 'terminal1', command='local analysis'), next_plan]),
                {}, Event(), tmp, terminal_factory=lambda: terminals,
                log=logs.append, observer=observer).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(len(state['history']), 1)
            self.assertEqual(result['status'], 'needs_user')
        terminal.command.assert_called_once()
        self.assertTrue(any('출력 48000바이트' in line for line in logs))
        event = next(call for call in observer.emit.call_args_list
                     if call.args[0] == 'result' and call.args[2] == 'terminal1 · command')
        self.assertEqual(event.args[1], 'blocked')
        self.assertEqual(event.kwargs['error_type'], 'output_truncated')

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_selected_dreamhack_folder_reaches_planner_and_upload_journal(self):
        class UploadTransport:
            def invoke(self, payload, folder, stop, seconds):
                data = base64.b64decode(payload['data'])
                return {'id': payload['id'], 'offset': payload['offset'] + len(data),
                        'sha256': payload['sha256'], 'complete': True,
                        'path': '/tmp/ctf-upload/' + payload['name']}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'challenge'
            selected.mkdir()
            (selected / 'Dockerfile').write_text('FROM example\n', encoding='utf-8')
            (selected / 'prob').write_bytes(b'\x7fELF' + b'\0' * 40)
            (selected / 'flag').write_text('DH{local_sample}', encoding='utf-8')
            def verify_request(request):
                attachments = request['attachments']
                self.assertEqual(attachments['uploaded_count'], 2)
                self.assertTrue(any(row.get('remote_path') == '/tmp/ctf-upload/prob'
                                    for row in attachments['previews']))
                self.assertNotIn('DH{local_sample}', str(attachments))
                return action('need_user')
            run = root / 'run'
            result = CtfAgent('host9.dreamhack.games:31567', 'pwn challenge',
                Planner([verify_request]), {}, Event(), run,
                terminal_factory=Terminals, target_kind='dreamhack',
                research=lambda _: [], attachment_root=selected,
                attachment_transport_factory=UploadTransport).run()
            self.assertEqual(result['status'], 'needs_user')
            state = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(len(state['attachment_history']), 2)
            write_json(run / 'result.json', result)
            previous = load_previous_session(run)
            def verify_followup(request):
                self.assertEqual(request['previous']['attachments']['uploaded_count'], 2)
                self.assertEqual(request['attachments']['uploaded_count'], 2)
                return action('need_user')
            continued = CtfAgent('host9.dreamhack.games:31567', 'next question',
                Planner([verify_followup]), {}, Event(), root / 'followup',
                terminal_factory=Terminals, target_kind='dreamhack', previous=previous,
                research=lambda _: [], attachment_root=selected,
                attachment_transport_factory=lambda: self.fail('upload must not repeat')).run()
            self.assertEqual(continued['status'], 'needs_user')

    def test_selected_tryhackme_folder_reaches_planner(self):
        class UploadTransport:
            def invoke(self, payload, folder, stop, seconds):
                data = base64.b64decode(payload['data'])
                return {'id': payload['id'], 'offset': payload['offset'] + len(data),
                        'sha256': payload['sha256'], 'complete': True,
                        'path': '/tmp/ctf-upload/' + payload['name']}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'challenge'
            selected.mkdir()
            (selected / 'readme.txt').write_text('Inspect the sample program.', encoding='utf-8')

            def verify_request(request):
                self.assertEqual(request['target_kind'], 'tryhackme')
                attachments = request['attachments']
                self.assertEqual(attachments['root'], str(selected.resolve()))
                self.assertEqual(attachments['previews'][0]['path'], 'readme.txt')
                self.assertIn('Inspect the sample program.', attachments['previews'][0]['text'])
                self.assertEqual(attachments['uploaded_count'], 1)
                self.assertEqual(attachments['previews'][0]['remote_path'],
                                 '/tmp/ctf-upload/readme.txt')
                return action('need_user')

            run = root / 'run'
            result = CtfAgent('10.5.6.7', 'find the challenge answer',
                Planner([verify_request]), {}, Event(), run,
                terminal_factory=Terminals, attachment_root=selected,
                attachment_transport_factory=UploadTransport).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertIsNone(json.loads((run / 'ctf-session.json').read_text(
                encoding='utf-8'))['pending'])

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_selected_single_file_is_reused_on_followup(self):
        class UploadTransport:
            def invoke(self, payload, folder, stop, seconds):
                data = base64.b64decode(payload['data'])
                return {'id': payload['id'], 'offset': payload['offset'] + len(data),
                        'sha256': payload['sha256'], 'complete': True,
                        'path': '/tmp/ctf-upload/' + payload['name']}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'challenge.c'
            selected.write_text('int main(void) { return 0; }', encoding='utf-8')

            def verify_first(request):
                self.assertEqual(request['attachments']['selection'], str(selected.resolve()))
                self.assertEqual([row['path'] for row in request['attachments']['manifest']],
                                 ['challenge.c'])
                self.assertEqual(request['attachments']['uploaded_count'], 1)
                return action('need_user')

            first = root / 'first'
            result = CtfAgent('10.5.6.7', 'analyze challenge source',
                Planner([verify_first]), {}, Event(), first,
                terminal_factory=Terminals, attachment_root=selected,
                attachment_transport_factory=UploadTransport).run()
            write_json(first / 'result.json', result)
            previous = load_previous_session(first)

            def verify_followup(request):
                self.assertEqual(request['attachments']['selection'], str(selected.resolve()))
                self.assertEqual(request['attachments']['uploaded_count'], 1)
                return action('need_user')

            continued = CtfAgent('10.5.6.7', 'continue source analysis',
                Planner([verify_followup]), {}, Event(), root / 'followup',
                terminal_factory=Terminals, previous=previous,
                attachment_root=selected,
                attachment_transport_factory=lambda: self.fail('same file must not reupload')).run()
            self.assertEqual(continued['status'], 'needs_user')

    def test_uncertain_attachment_upload_blocks_followup_without_replay(self):
        class BadTransport:
            def invoke(self, payload, folder, stop, seconds):
                return {'id': 'wrong', 'offset': payload['offset'], 'sha256': payload['sha256'],
                        'complete': False, 'path': '/tmp/unknown'}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = root / 'selected'
            selected.mkdir()
            (selected / 'prob').write_bytes(b'\x7fELF' + b'\0' * 40)
            run = root / 'run'
            with self.assertRaisesRegex(ValueError, '전송 응답'):
                CtfAgent('host9.dreamhack.games:31567', 'pwn challenge', Planner([]),
                         {}, Event(), run, terminal_factory=Terminals,
                         target_kind='dreamhack', research=lambda _: [],
                         attachment_root=selected,
                         attachment_transport_factory=BadTransport).run()
            state = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['pending']['action'], 'upload')
            self.assertEqual(state['history'], [])
            with self.assertRaisesRegex(ValueError, '불명확'):
                load_previous_session(run)

    def test_restart_finds_latest_run_and_preserves_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, pending in ((1, None), (2, {'id': 'unknown-action'})):
                folder = root / f'run-{index}'
                session = folder / 'dreamhack-session.json'
                write_json(session, {'schema': 'ctf-session/v1', 'target_kind': 'dreamhack',
                    'target_ip': 'host9.dreamhack.games:31567', 'session_id': f'run-{index}',
                    'problem': 'test problem', 'history': [], 'previous': None,
                    'pending': pending})
                os.utime(session, (1000 + index, 1000 + index))
            latest = latest_session_folder(root)
            self.assertEqual(latest.name, 'run-2')
            with self.assertRaisesRegex(ValueError, '불명확'):
                load_previous_session(latest)

    def test_rejected_input_is_reported_without_sending_or_logging_its_value(self):
        observer = Mock()
        terminals = Terminals()
        terminal = Mock(state='running')
        terminals.items['terminal1'] = terminal
        with tempfile.TemporaryDirectory() as tmp:
            plan = action('input', 'terminal1', value='private-\nexample')
            result = CtfAgent('10.5.6.7', 'test question', Planner([plan, plan]),
                              {}, Event(), tmp, terminal_factory=lambda: terminals,
                              observer=observer).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertIn('줄바꿈', result['reason'])
            journal = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(journal['pending'])
            self.assertEqual(journal['history'], [])
        terminal.send.assert_not_called()
        terminal.close.assert_called_once()
        event = next(call for call in observer.emit.call_args_list if call.args[0] == 'error')
        self.assertEqual(event.args[3], 'codex')
        self.assertEqual(event.kwargs['error_type'], 'invalid_plan')
        self.assertNotIn('private-example', str(event))

    def test_trailing_enter_is_sent_once_to_running_terminal(self):
        terminals = Terminals()
        terminal = Mock(state='running')
        terminal.send.return_value = {'status': 'ready', 'output': 'menu response', 'reason': 'marker'}
        terminals.items['terminal1'] = terminal
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', 'menu question',
                Planner([action('input', 'terminal1', value='1\n'), action('need_user')]),
                {}, Event(), tmp, terminal_factory=lambda: terminals).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(journal['history'][0]['input'], '1')
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(list(Path(tmp).glob('*/input-adjustment.json'))), 1)
        terminal.send.assert_called_once_with('1', 5, 2)

    def test_invalid_unattempted_input_replans_with_same_running_terminal(self):
        terminals = Terminals()
        terminal = Mock(state='running')
        terminal.send.return_value = {'status': 'ready', 'output': 'menu response', 'reason': 'marker'}
        terminals.items['terminal1'] = terminal
        def corrected(request):
            self.assertIn('줄바꿈', request['last_plan_error'])
            self.assertEqual(request['history'], [])
            self.assertEqual(request['terminal_states']['terminal1'], 'running')
            return action('input', 'terminal1', value='1')
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', 'menu question', Planner([
                action('input', 'terminal1', value='1\n2'), corrected, action('need_user')]),
                {}, Event(), tmp, terminal_factory=lambda: terminals).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(journal['history']), 1)
            self.assertIsNone(journal['pending'])
        terminal.send.assert_called_once_with('1', 5, 2)

    def test_repeated_closed_menu_plan_replans_without_reconnecting(self):
        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.commands = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.commands.append(command)
                return {'status': 'ready', 'output': '1) add note\n> Index?',
                        'reason': 'marker'}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        first = action('interactive_start', 'terminal1',
                       command='nc host9.dreamhack.games 31567')

        def choose_different_action(request):
            self.assertEqual(len(request['history']), 1)
            self.assertIn('동일한 명령', request['last_plan_error'])
            self.assertEqual(request['terminal_states']['terminal1'], 'ready')
            return action('command', 'terminal1', command='file /tmp/challenge/prob')

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner([first, first, choose_different_action, action('need_user')]),
                {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(journal['history']), 2)
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 1)
        self.assertEqual(terminal.commands,
                         ['nc host9.dreamhack.games 31567', 'file /tmp/challenge/prob'])

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_completed_static_file_command_is_reused_without_blocking_remote_probe(self):
        target = 'host9.dreamhack.games:31567'
        static = 'file /tmp/selected/prob'
        other_static = 'strings /tmp/selected/prob'
        dynamic = 'nc host9.dreamhack.games 31567'
        previous = {'target_ip': target, 'target_kind': 'dreamhack',
                    'history': [
                        {'id': 'prior-file', 'action': 'command', 'terminal': 'terminal1',
                         'command': static, 'input': '',
                         'result': {'status': 'ready', 'reason': 'marker',
                                    'output': 'ELF 64-bit executable'}},
                        {'id': 'prior-strings', 'action': 'command', 'terminal': 'terminal1',
                         'command': other_static, 'input': '',
                         'result': {'status': 'ready', 'reason': 'marker',
                                    'output': 'menu strings'}},
                        {'id': 'prior-network', 'action': 'command', 'terminal': 'terminal1',
                         'command': dynamic, 'input': '',
                         'result': {'status': 'ready', 'reason': 'marker',
                                    'output': 'prior service menu'}}],
                    'attachments': {'previews': [
                        {'path': 'prob', 'remote_path': '/tmp/selected/prob'}]},
                    'images': []}

        def after_cached_result(request):
            self.assertEqual(request['history'], [])
            self.assertIn('prior-file', request['last_plan_error'])
            self.assertIn('ELF 64-bit executable', request['last_plan_error'])
            return action('command', 'terminal1', command=other_static)

        def after_second_cached_result(request):
            self.assertEqual(request['history'], [])
            self.assertIn('prior-strings', request['last_plan_error'])
            return action('command', 'terminal1', command=dynamic)

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent(target, 'menu challenge', Planner([
                action('command', 'terminal1', command=static),
                after_cached_result, after_second_cached_result,
                action('need_user')]), {}, Event(), run,
                terminal_factory=Terminals, previous=previous,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['command'] for row in journal['history']], [dynamic])
            self.assertIsNone(journal['pending'])
            cached = list(run.glob('*/static-command-repeat.json'))
            self.assertEqual(len(cached), 2)
            self.assertEqual({json.loads(path.read_text(encoding='utf-8'))['previous_action_id']
                              for path in cached}, {'prior-file', 'prior-strings'})

        # A later command might have changed the uploaded file; reinspection
        # is then a real action rather than a cached observation.
        modified = {**previous, 'history': previous['history'][:1] + [{
            'id': 'possible-write', 'action': 'command', 'terminal': 'terminal1',
            'command': 'python3 -c "open(\'/tmp/selected/prob\',\'wb\').write(b\'x\')"',
            'input': '', 'result': {'status': 'ready', 'reason': 'marker', 'output': ''}}]}
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent(target, 'menu challenge', Planner([
                action('command', 'terminal1', command=static), action('need_user')]),
                {}, Event(), tmp, terminal_factory=Terminals, previous=modified,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['command'] for row in journal['history']], [static])

        readonly = {**previous, 'history': previous['history'][:1] + [{
            'id': 'readonly-pipe', 'action': 'command', 'terminal': 'terminal1',
            'command': "r2 -q -c 'aaa; afl' /tmp/selected/prob | head -80",
            'input': '', 'result': {'status': 'ready', 'reason': 'marker',
                                    'output': 'analysis'}}]}
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent(target, 'menu challenge', Planner([
                action('command', 'terminal1', command=static),
                action('need_user')]), {}, Event(), tmp, terminal_factory=Terminals,
                previous=readonly, target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(journal['history'], [])
            self.assertEqual(len(list(Path(tmp).glob('*/static-command-repeat.json'))), 1)

        writable = 'r2 -qw -c aaa /tmp/selected/prob'
        prior_write = {**previous, 'history': [{
            'id': 'prior-write', 'action': 'command', 'terminal': 'terminal1',
            'command': writable, 'input': '',
            'result': {'status': 'ready', 'reason': 'marker', 'output': 'analysis'}}]}
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent(target, 'menu challenge', Planner([
                action('command', 'terminal1', command=writable), action('need_user')]),
                {}, Event(), tmp, terminal_factory=Terminals, previous=prior_write,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['command'] for row in journal['history']], [writable])

    def test_same_input_is_sent_again_after_observed_prompt_change(self):
        menu = '1) add note\n2) link note\n3) edit note\n4) show note\n5) delete note\n6) exit\n>'

        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.sent = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.state = 'running'
                return {'status': 'running', 'output': menu, 'reason': 'output_idle'}

            def send(self, value, wait_seconds, idle_seconds):
                self.sent.append(value)
                output = 'Index?' if value == '4' else menu if len(self.sent) == 2 else 'First index?'
                return {'status': 'running', 'output': output,
                        'reason': 'output_idle', 'sent': True}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        plans = [action('interactive_start', 'terminal1',
                        command='nc host9.dreamhack.games 31567'),
                 action('input', 'terminal1', value='4'),
                 action('input', 'terminal1', value='2'),
                 action('input', 'terminal1', value='2'), action('need_user')]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner(plans), {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['input'] for row in journal['history'] if row['action'] == 'input'],
                             ['4', '2', '2'])
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(list(run.glob('*/fresh-prompt-input.json'))), 1)
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 0)
        self.assertEqual(terminal.sent, ['4', '2', '2'])

    def test_same_input_is_sent_to_second_fresh_index_prompt(self):
        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.sent = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.state = 'running'
                return {'status': 'running', 'output': '1) add note\n2) link note\n>',
                        'reason': 'output_idle'}

            def send(self, value, wait_seconds, idle_seconds):
                self.sent.append(value)
                output = 'Index?' if len(self.sent) < 3 else 'linked\n1) add note\n2) link note\n>'
                return {'status': 'running', 'output': output,
                        'reason': 'output_idle', 'sent': True}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        plans = [action('interactive_start', 'terminal1',
                        command='nc host9.dreamhack.games 31567'),
                 action('input', 'terminal1', value='2'),
                 action('input', 'terminal1', value='1'),
                 action('input', 'terminal1', value='1'), action('need_user')]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner(plans), {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['input'] for row in journal['history'] if row['action'] == 'input'],
                             ['2', '1', '1'])
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(list(run.glob('*/fresh-prompt-input.json'))), 1)
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 0)
        self.assertEqual(terminal.sent, ['2', '1', '1'])

    def test_identical_prompt_does_not_allow_third_identical_input(self):
        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.sent = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.state = 'running'
                return {'status': 'running', 'output': 'Index?',
                        'reason': 'output_idle'}

            def send(self, value, wait_seconds, idle_seconds):
                self.sent.append(value)
                return {'status': 'running', 'output': 'Index?',
                        'reason': 'output_idle', 'sent': True}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        same = action('input', 'terminal1', value='1')
        plans = [action('interactive_start', 'terminal1',
                        command='nc host9.dreamhack.games 31567'), same, same, same,
                 action('need_user')]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner(plans), {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['input'] for row in journal['history'] if row['action'] == 'input'],
                             ['1', '1'])
            self.assertIsNone(journal['pending'])
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 1)
        self.assertEqual(terminal.sent, ['1', '1'])

    def test_rejection_followed_by_identical_prompt_does_not_retry_input(self):
        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.sent = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.state = 'running'
                return {'status': 'running', 'output': 'Index?',
                        'reason': 'output_idle'}

            def send(self, value, wait_seconds, idle_seconds):
                self.sent.append(value)
                return {'status': 'running', 'output': 'No note\nIndex?',
                        'reason': 'output_idle', 'sent': True}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        same = action('input', 'terminal1', value='1')
        plans = [action('interactive_start', 'terminal1',
                        command='nc host9.dreamhack.games 31567'), same, same, same]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner(plans), {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'paused')
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 2)
            self.assertEqual(len(list(run.glob('*/fresh-prompt-input.json'))), 0)
        self.assertEqual(terminal.sent, ['1'])

    def test_same_input_at_unchanged_prompt_is_still_blocked(self):
        class MenuTerm(Term):
            def __init__(self):
                super().__init__()
                self.sent = []

            def command(self, command, wait_seconds, idle_seconds, interactive=False):
                self.state = 'running'
                return {'status': 'running', 'output': '1) add note\n2) link note\n>',
                        'reason': 'output_idle'}

            def send(self, value, wait_seconds, idle_seconds):
                self.sent.append(value)
                return {'status': 'running', 'output': '1) add note\n2) link note\n>',
                        'reason': 'output_idle', 'sent': True}

        terminals = Terminals()
        terminal = MenuTerm()
        terminals.items['terminal1'] = terminal
        same = action('input', 'terminal1', value='2')
        plans = [action('interactive_start', 'terminal1',
                        command='nc host9.dreamhack.games 31567'), same, same, same]
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('host9.dreamhack.games:31567', 'menu challenge',
                Planner(plans), {}, Event(), run, terminal_factory=lambda: terminals,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'paused')
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 2)
            journal = json.loads((run / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(journal['pending'])
        self.assertEqual(terminal.sent, ['2'])

    def test_prompt_before_input_is_reported_as_not_sent(self):
        observer = Mock()
        terminals = Terminals()
        terminal = Mock(state='running')

        def observe_prompt(*_):
            terminal.state = 'ready'
            return {'status': 'ready', 'output': '', 'reason': 'prompt_before_input',
                    'sent': False}

        terminal.send.side_effect = observe_prompt
        terminals.items['terminal1'] = terminal

        def inspect_unsent(request):
            self.assertEqual(request['history'][0]['result']['sent'], False)
            self.assertIn('전송하지 않았', request['last_plan_error'])
            self.assertEqual(request['terminal_states']['terminal1'], 'ready')
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', 'menu question',
                Planner([action('input', 'terminal1', value='1'), inspect_unsent]),
                {}, Event(), tmp, terminal_factory=lambda: terminals,
                observer=observer).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(journal['pending'])
        terminal.send.assert_called_once_with('1', 5, 2)
        event = next(call for call in observer.emit.call_args_list
                     if call.args[0] == 'result')
        self.assertEqual(event.args[1], 'blocked')
        self.assertEqual(event.kwargs['error_type'], 'input_not_sent')

    def test_late_output_before_input_allows_first_actual_send_after_replan(self):
        terminals = Terminals()
        terminal = Mock(state='running')
        attempts = []

        def observe_then_send(*_):
            attempts.append(len(attempts) + 1)
            if len(attempts) == 1:
                return {'status': 'running', 'output': '1) add note\n>',
                        'reason': 'output_before_input', 'sent': False}
            terminal.state = 'ready'
            return {'status': 'ready', 'output': 'Index?',
                    'reason': 'marker', 'sent': True}

        terminal.send.side_effect = observe_then_send
        terminals.items['terminal1'] = terminal

        def choose_after_observation(request):
            self.assertEqual(request['history'][0]['result']['sent'], False)
            self.assertEqual(request['terminal_states']['terminal1'], 'running')
            self.assertIn('전송하지 않았', request['last_plan_error'])
            return action('input', 'terminal1', value='1')

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            result = CtfAgent('10.5.6.7', 'menu question', Planner([
                action('input', 'terminal1', value='1'), choose_after_observation,
                action('need_user')]), {}, Event(), run,
                terminal_factory=lambda: terminals).run()
            self.assertEqual(result['status'], 'needs_user')
            journal = json.loads((run / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['result']['sent'] for row in journal['history']],
                             [False, True])
            self.assertEqual(len(list(run.glob('*/repeated-plan.json'))), 0)
            self.assertIsNone(journal['pending'])
        self.assertEqual(terminal.send.call_count, 2)

    def test_dreamhack_literal_url_scope(self):
        target = 'host3.dreamhack.games:11872'
        check_dreamhack_network_literals('curl http://host3.dreamhack.games:11872/', target)
        check_dreamhack_network_literals('curl host3.dreamhack.games:11872', target)
        check_dreamhack_network_literals('wget -O page.html http://host3.dreamhack.games:11872/', target)
        check_dreamhack_network_literals('printf 1 | nc -nv host3.dreamhack.games 11872', target)
        check_dreamhack_network_literals('rg "nc example.com 80" notes.txt', target)
        for command in ('curl http://host3.dreamhack.games:11873/',
                        'curl host3.dreamhack.games:11873',
                        'wget host3.dreamhack.games:11873',
                        'curl https://github.com/example/exploit',
                        'nc host4.dreamhack.games 11872',
                        'nc host3.dreamhack.games 11873',
                        'nc example.com 80',
                        'nc 1.2.3.4 80',
                        'curl example.com:80',
                        'curl host3.dreamhack.games:11872 http://example.com/',
                        'curl --connect-to host3.dreamhack.games:11872:example.com:80 http://host3.dreamhack.games:11872/',
                        'wget http://1.2.3.4:80/'):
            with self.assertRaises(ValueError):
                check_dreamhack_network_literals(command, target)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, '외부 호스트 또는 포트'):
                CtfAgent(target, 'MTaquitous flag 읽기',
                    Planner([action('command', 'terminal1',
                                    command='curl https://github.com/example/exploit')]),
                    {}, Event(), tmp, terminal_factory=Terminals,
                    target_kind='dreamhack', research=lambda _: []).run()
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(state['history'], [])

    def test_dreamhack_scope_and_live_evidence_flow(self):
        self.assertEqual(parse_dreamhack_command(
            '/드림핵 host3.dreamhack.games:11872 MTaquitous flag 파일 읽기'),
            ('host3.dreamhack.games:11872', 'MTaquitous flag 파일 읽기'))
        for bad in ('/드림핵 example.com:11872 MTaquitous flag',
                    '/드림핵 host3.dreamhack.games:0 MTaquitous flag',
                    '/드림핵 host3.dreamhack.games:11872oops MTaquitous flag'):
            with self.assertRaises(ValueError):
                parse_dreamhack_command(bad)

        seen = []
        def reference(name):
            seen.append(name)
            return [{'source': 'https://github.com/example/writeup',
                     'reference_status': 'untrusted_public_reference'}]
        def done(request):
            self.assertEqual(request['target_ip'], 'host3.dreamhack.games:11872')
            self.assertEqual(request['target_kind'], 'dreamhack')
            self.assertEqual(len(request['public_reference']), 1)
            return action('done', answer='flag{other_room}',
                          evidence=[request['history'][0]['id']])
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('host3.dreamhack.games:11872',
                'MTaquitous flag 파일 읽기',
                Planner([action('command', 'terminal1', command='nc host3.dreamhack.games 11872'), done]),
                {}, Event(), tmp, terminal_factory=Terminals,
                target_kind='dreamhack', research=reference).run()
            self.assertEqual(result['status'], 'completed')
            self.assertFalse(result['platform_verified'])
            self.assertEqual(seen, ['MTaquitous flag 파일 읽기'])
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertIsNone(state['pending'])
            self.assertEqual(state['target_kind'], 'dreamhack')

    def test_dreamhack_uses_each_runs_current_host_and_external_port(self):
        for host, port in (('host1.dreamhack.games', 24001),
                           ('host9.dreamhack.games', 31567)):
            target = f'{host}:{port}'
            self.assertEqual(parse_dreamhack_command(
                f'/드림핵 {target} 새 인스턴스 문제'), (target, '새 인스턴스 문제'))
            def check_request(request):
                self.assertEqual(request['target_ip'], target)
                return action('need_user')
            with tempfile.TemporaryDirectory() as tmp:
                result = CtfAgent(target, '새 인스턴스 문제',
                    Planner([check_request]), {}, Event(), tmp,
                    terminal_factory=Terminals, target_kind='dreamhack',
                    research=lambda _: []).run()
                self.assertEqual(result['status'], 'needs_user')

    def test_dreamhack_followup_starts_fresh_terminal_with_previous_observation(self):
        target = 'host9.dreamhack.games:31567'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'first'
            result = CtfAgent(target, 'menu challenge', Planner([
                action('interactive_start', 'terminal1', command='nc host9.dreamhack.games 31567'),
                action('need_user')]), {}, Event(), first,
                terminal_factory=Terminals, target_kind='dreamhack', research=lambda _: []).run()
            write_json(first / 'result.json', result)
            previous = load_previous_session(first)
            self.assertEqual(previous['target_kind'], 'dreamhack')
            def next_step(request):
                self.assertEqual(request['target_ip'], target)
                self.assertEqual(request['terminal_states']['terminal1'], 'not_started')
                self.assertEqual(request['previous']['history'][0]['result']['status'], 'running')
                self.assertEqual(request['history'], [])
                return action('need_user')
            second = root / 'second'
            continued = CtfAgent(target, 'more menu analysis', Planner([next_step]),
                {}, Event(), second, terminal_factory=Terminals, target_kind='dreamhack',
                previous=previous, research=lambda _: []).run()
            self.assertEqual(continued['status'], 'needs_user')
            with self.assertRaisesRegex(ValueError, '다른 CTF 대상'):
                CtfAgent('host1.dreamhack.games:31567', 'different target', Planner([]),
                         {}, Event(), root / 'third', previous=previous, target_kind='dreamhack')

    def test_interactive_status_reports_running_and_prompt_without_assuming_exit_code(self):
        observer = Mock()
        plans = [action('interactive_start', 'terminal1', command='fixture'),
                 action('input', 'terminal1', value='finish'), action('need_user')]
        with tempfile.TemporaryDirectory() as tmp:
            CtfAgent('10.5.6.7', 'test question', Planner(plans), {}, Event(), tmp,
                     terminal_factory=Terminals, observer=observer).run()
        results = [call for call in observer.emit.call_args_list if call.args[0] == 'result']
        self.assertEqual([call.args[1] for call in results], ['running', 'success'])
        self.assertIn('프롬프트', results[-1].kwargs['reason'])
        self.assertIsNone(results[-1].kwargs.get('exit_code'))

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

    def test_empty_interactive_input_is_an_explicit_enter_action(self):
        request = {'session_id': 's', 'request_id': 'r'}
        plan = {**action('input', 'terminal1', value=''),
                'schema': 'ctf-plan/v1', **request}
        self.assertEqual(validate(plan, request,
                         {'terminal1': 'running', 'terminal2': 'not_started'}), plan)
        with self.assertRaisesRegex(ValueError, '실행 중인'):
            validate(plan, request, {'terminal1': 'ready', 'terminal2': 'not_started'})
        with self.assertRaisesRegex(ValueError, '줄바꿈'):
            validate({**plan, 'input': '\n'}, request,
                     {'terminal1': 'running', 'terminal2': 'not_started'})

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

    def test_long_settled_run_remains_available_for_followup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / 'dreamhack-session.json', {
                'schema': 'ctf-session/v1', 'session_id': 'long-run',
                'target_kind': 'dreamhack', 'target_ip': 'host3.dreamhack.games:23078',
                'problem': 'MTaquitous', 'pending': None,
                'history': [{'id': 'long-output', 'action': 'command',
                             'terminal': 'terminal1', 'command': 'file prob', 'input': '',
                             'result': {'status': 'ready', 'reason': 'marker',
                                        'output': 'A' * 120000}}]})
            write_json(root / 'result.json', {'status': 'paused', 'reason': '실험 중단'})
            previous = load_previous_session(root)
            self.assertEqual(previous['history'][0]['id'], 'long-output')
            self.assertEqual(previous['target_ip'], 'host3.dreamhack.games:23078')

    def test_explicit_new_dreamhack_instance_replans_and_requires_new_flag_output(self):
        old_target = 'host3.dreamhack.games:16167'
        new_target = 'host3.dreamhack.games:23078'
        previous = {'target_ip': old_target, 'target_kind': 'dreamhack',
                    'problems': ['MTaquitous'], 'images': [],
                    'history': [{'id': 'old-flag', 'action': 'command',
                                 'terminal': 'terminal1', 'command': 'old observation',
                                 'input': '', 'result': {'status': 'ready',
                                                        'output': 'flag{old_instance}',
                                                        'reason': 'marker'}}]}

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, '다른 CTF 대상'):
                CtfAgent(new_target, '이어서 확인해 줘', Planner([]), {}, Event(),
                         Path(tmp) / 'rejected', terminal_factory=Terminals,
                         target_kind='dreamhack', previous=previous,
                         research=lambda _: [])

            def inspect_replan(request):
                self.assertTrue(request['previous_target_changed'])
                self.assertEqual(request['target_ip'], new_target)
                self.assertEqual(request['previous']['target_ip'], old_target)
                self.assertEqual(request['history'], [])
                self.assertIn('새 인스턴스', request['last_plan_error'])
                return action('command', 'terminal1',
                              command='nc host3.dreamhack.games 23078')

            def answer_current(request):
                self.assertEqual(len(request['history']), 1)
                return action('done', answer='flag{other_room}',
                              evidence=[request['history'][0]['id']])

            result = CtfAgent(new_target, '이어서 확인해 줘', Planner([
                action('done', answer='flag{old_instance}', evidence=['old-flag']),
                inspect_replan, answer_current]), {}, Event(), Path(tmp) / 'continued',
                terminal_factory=Terminals, target_kind='dreamhack',
                previous=previous, allow_target_change=True,
                research=lambda _: []).run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['answer_candidate'], 'flag{other_room}')
            self.assertFalse(result['platform_verified'])
            state = json.loads((Path(tmp) / 'continued' / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertTrue(state['previous_target_changed'])
            self.assertEqual([row['command'] for row in state['history']],
                             ['nc host3.dreamhack.games 23078'])
            self.assertEqual(len(list((Path(tmp) / 'continued').glob('*/unverified-answer.json'))), 1)

    def test_native_ctf_planner_reuses_thread_with_bounded_observation_delta(self):
        from PIL import Image
        thread = '018f4382-3829-786a-93f5-06615080f79a'

        class ThreadedPlanner(Planner):
            def __init__(self, steps):
                super().__init__(steps)
                self.calls = []

            def request_chat(self, prompt, output_schema, folder, stop, *,
                             thread_id=None, images=()):
                self.calls.append((thread_id, prompt, tuple(images)))
                value = super().request_json(prompt, output_schema, folder, stop,
                                             images=images)
                return value, thread

        planner = ThreadedPlanner([
            action('command', 'terminal2', command='printf first'),
            action('command', 'terminal2', command='printf second'),
            action('need_user')])
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / 'selected.png'
            Image.new('RGB', (24, 16), 'green').save(photo)
            result = CtfAgent('10.5.6.7', '한 문항을 관찰해 줘', planner,
                              {}, Event(), tmp, terminal_factory=Terminals,
                              image_paths=[photo]).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual([call[0] for call in planner.calls],
                             [None, thread, thread])
            self.assertEqual([len(call[2]) for call in planner.calls], [1, 0, 0])
            first, second, third = [call[1] for call in planner.calls]
            self.assertIn('investigation_digest', first)
            self.assertIn('printf first', second)
            self.assertIn('printf second', third)
            self.assertIn('terminal_states', second)
            self.assertLess(len(second), len(first) // 2)
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['planner_thread_id'], thread)
            markers = sorted(Path(tmp).glob('*/planner-thread.json'))
            self.assertEqual(len(markers), 3)
            turns = [json.loads(path.read_text(encoding='utf-8')) for path in markers]
            self.assertEqual([row['resumed'] for row in sorted(turns, key=lambda row: row['turn'])],
                             [False, True, True])

    def test_native_ctf_planner_rejects_wrong_resumed_thread_before_action(self):
        thread = '018f4382-3829-786a-93f5-06615080f79a'
        other = '923d75d0-c0fc-46e1-b454-18f599b4a546'

        class WrongThreadPlanner(Planner):
            def __init__(self):
                super().__init__([
                    action('command', 'terminal2', command='printf first'),
                    action('command', 'terminal2', command='printf second')])
                self.calls = 0

            def request_chat(self, prompt, output_schema, folder, stop, *,
                             thread_id=None, images=()):
                self.calls += 1
                value = super().request_json(prompt, output_schema, folder, stop,
                                             images=images)
                return value, thread if self.calls == 1 else other

        with tempfile.TemporaryDirectory() as tmp:
            planner = WrongThreadPlanner()
            with self.assertRaisesRegex(ValueError, '대화 ID'):
                CtfAgent('10.5.6.7', '한 문항을 관찰해 줘', planner,
                         {}, Event(), tmp, terminal_factory=Terminals).run()
            self.assertEqual(planner.calls, 2)
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['planner_thread_id'], thread)
            self.assertEqual(len(state['history']), 1)
            self.assertIsNone(state['pending'])
            self.assertEqual(len(list(Path(tmp).glob('*/terminal-result.json'))), 1)

    def test_old_instance_unverified_done_gets_new_chance_after_observed_action(self):
        previous = {'target_ip': 'host3.dreamhack.games:16167',
                    'target_kind': 'dreamhack', 'images': [], 'history': [
                        {'id': 'old-flag', 'action': 'command', 'terminal': 'terminal1',
                         'command': 'old', 'input': '', 'result': {
                             'status': 'ready', 'output': 'flag{old_instance}',
                             'reason': 'marker'}}]}
        old_done = action('done', answer='flag{old_instance}', evidence=['old-flag'])
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('host3.dreamhack.games:23078', '이어서 분석해 줘',
                Planner([old_done,
                         action('command', 'terminal2', command='printf new-observation'),
                         old_done, action('need_user')]), {}, Event(), tmp,
                terminal_factory=Terminals, target_kind='dreamhack',
                previous=previous, allow_target_change=True,
                research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual(len(list(Path(tmp).glob('*/unverified-answer.json'))), 2)
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(state['history']), 1)

    def test_default_ctf_run_can_plan_past_sixty_steps(self):
        def after_sixty(request):
            self.assertIsNone(request['steps_remaining'])
            self.assertEqual(len(request['history']), 14)
            self.assertEqual(len(request['investigation_digest']['commands']), 16)
            return action('need_user')

        plans = [action('command', 'terminal2', command=f'printf {index}')
                 for index in range(61)] + [after_sixty]
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '한 문항을 분석해 주세요', Planner(plans),
                              {}, Event(), tmp, terminal_factory=Terminals).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual(state['step_limit'], 0)
            self.assertEqual(len(state['history']), 61)
            self.assertIsNone(state['pending'])

    def test_optional_step_cap_still_stops_after_observed_action(self):
        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '한 문항을 분석해 주세요',
                              Planner([action('command', 'terminal2', command='file prob')]),
                              {'ctf_max_steps': 1, 'ctf_max_seconds': 0}, Event(), tmp,
                              terminal_factory=Terminals, log=logs.append).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(result['status'], 'paused')
            self.assertEqual(len(state['history']), 1)
            self.assertIsNone(state['pending'])
            self.assertTrue(any('시간 제한 없음 · 최대 1단계' in row for row in logs))

    def test_earlier_file_analysis_is_available_after_recent_history_window(self):
        def inspect(request):
            self.assertFalse(any(row['command'] == 'file /tmp/prog.bin'
                                 for row in request['history']))
            self.assertTrue(any(row['command'] == 'file /tmp/prog.bin'
                                for row in request['investigation_digest']['commands']))
            return action('need_user')

        plans = [action('command', 'terminal2', command='file /tmp/prog.bin')]
        plans.extend(action('command', 'terminal2', command=f'printf {index}')
                     for index in range(15))
        plans.append(inspect)
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '첨부 자료를 분석해 주세요', Planner(plans),
                              {}, Event(), tmp, terminal_factory=Terminals).run()
            write_json(Path(tmp) / 'result.json', result)
            previous = load_previous_session(tmp)
            self.assertTrue(any(row['command'] == 'file /tmp/prog.bin'
                                for row in previous['investigation_digest']['commands']))

    def test_interactive_digest_keeps_observed_inputs_per_connection(self):
        def start(ident):
            return {'id': ident, 'action': 'interactive_start', 'terminal': 'terminal1',
                    'command': 'nc permitted.example 1234', 'input': '',
                    'result': {'status': 'running', 'output': '1) add note\n>',
                               'reason': 'output_idle'}}

        def sent(ident, value, output, *, transmitted=True):
            return {'id': ident, 'action': 'input', 'terminal': 'terminal1',
                    'command': '', 'input': value,
                    'result': {'status': 'running', 'output': output,
                               'reason': 'output_idle', 'sent': transmitted}}

        first = investigation_digest([
            start('connection-1'), sent('input-1', '1', 'Index?'),
            sent('input-2', '0', 'Size?'),
            sent('unsent', '3', 'Size?', transmitted=False)])
        self.assertEqual([row['id'] for row in first['interactive_observations']],
                         ['input-1', 'input-2'])
        self.assertEqual(first['interactive_observations'][1]['prompt_before'], 'Index?')

        later = [start('connection-2')]
        later.extend(sent(f'later-{index}', str(index), 'A' * 240 + '\nIndex?')
                     for index in range(24))
        second = investigation_digest(later, prior=first)
        kept = second['interactive_observations']
        self.assertEqual(len(kept), 24)
        self.assertEqual(kept[0]['connection_id'], 'connection-1')
        self.assertEqual(kept[-1]['connection_id'], 'connection-2')
        self.assertEqual(kept[-1]['id'], 'later-23')
        self.assertTrue(all(len(row['observed_output']) <= 180 for row in kept))
        self.assertFalse(any(row['id'] == 'unsent' for row in kept))

        # /계속 can pass both the old digest and the full old history. Keep
        # observations in action order instead of pushing older missing rows
        # after the most recent checkpoints.
        third = investigation_digest(later + [sent('latest', 'x', 'Changed note')],
                                     prior=second)
        retained_ids = {row['id'] for row in third['interactive_observations']}
        self.assertIn('input-1', retained_ids)
        self.assertIn('later-23', retained_ids)
        self.assertIn('latest', retained_ids)
        self.assertNotIn('later-6', retained_ids)

        no_output = investigation_digest([start('connection-empty'),
                                          sent('empty', '1', '')])
        self.assertEqual(no_output['interactive_observations'], [])

        repeated = [start('connection-repeat')]
        repeated.extend(sent(f'ordinary-{index}', '1', 'Index?')
                        for index in range(30))
        repeated.append(sent('distinct', '1', 'AAAA\\x00\\x00\nIndex?'))
        repeated.extend(sent(f'ordinary-later-{index}', '1', 'Index?')
                        for index in range(30))
        checkpoint = investigation_digest(repeated)['interactive_observations']
        self.assertEqual(len(checkpoint), 3)
        self.assertEqual(checkpoint[1]['id'], 'distinct')
        self.assertEqual(checkpoint[2]['id'], 'ordinary-later-29')

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_unread_deployment_file_is_an_early_analysis_focus(self):
        target = 'host9.dreamhack.games:31567'
        binary = '/tmp/selected/program'
        dockerfile = '/tmp/selected/Dockerfile'
        previous = {'target_ip': target, 'target_kind': 'dreamhack',
                    'images': [], 'attachments': {'previews': [
                        {'path': 'deploy/program', 'remote_path': binary},
                        {'path': 'Dockerfile', 'remote_path': dockerfile}]},
                    'history': [
                        {'id': f'prior-{index}', 'action': 'command', 'terminal': 'terminal2',
                         'command': f'strings -a {binary}', 'input': '',
                         'result': {'status': 'ready', 'output': 'binary data',
                                    'reason': 'marker'}} for index in range(3)]}

        def inspect_focus(request):
            self.assertEqual(request['analysis_focus']['status'], 'underexplored')
            self.assertEqual(request['analysis_focus']['next_files'][0]['path'],
                             'Dockerfile')
            return action('command', 'terminal2',
                          command=f'objdump -d --start-address=100 {binary}')

        def pivot(request):
            self.assertEqual(request['analysis_focus']['next_files'][0]['path'],
                             'Dockerfile')
            self.assertIn('Dockerfile', request['last_plan_error'])
            return action('command', 'terminal2', command=f'cat {dockerfile}')

        def after_deployment_read(request):
            self.assertIsNone(request['analysis_focus'])
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent(target, 'selected binary and deployment check',
                Planner([inspect_focus, action('command', 'terminal2',
                    command=f'objdump -d --start-address=200 {binary}'),
                    pivot, after_deployment_read]), {}, Event(), tmp,
                terminal_factory=Terminals, previous=previous,
                target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual(len(list(Path(tmp).glob('*/analysis-pivot.json'))), 1)
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual([row['command'] for row in state['history']],
                             [f'objdump -d --start-address=100 {binary}',
                              f'cat {dockerfile}'])

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_recent_same_file_static_streak_is_advisory_and_in_thread_delta(self):
        binary = '/tmp/selected/prob'
        related = '/tmp/selected/prog.bin'
        attachments = {'previews': [
            {'path': 'deploy/prob', 'remote_path': binary},
            {'path': 'deploy/prog.bin', 'remote_path': related}]}
        commands = [f'objdump -d --start-address={100 + index * 16} {binary}'
                    for index in range(5)]
        commands[2] = f"r2 -q -c 'aaa; axt @ 0x1234' {binary}"
        thread = '018f4382-3829-786a-93f5-06615080f79a'

        class ThreadedPlanner(Planner):
            def __init__(self, steps):
                super().__init__(steps)
                self.prompts = []

            def request_chat(self, prompt, output_schema, folder, stop, *,
                             thread_id=None, images=()):
                self.prompts.append(prompt)
                value = super().request_json(prompt, output_schema, folder, stop,
                                             images=images)
                return value, thread

        def inspect(request):
            hint = request['recent_static_focus']
            self.assertEqual(hint['status'], 'consecutive_static_analysis')
            self.assertEqual(hint['path'], 'deploy/prob')
            self.assertEqual(hint['observed_commands'], 5)
            self.assertEqual(hint['related_files'], ['deploy/prog.bin'])
            self.assertEqual(len(hint['latest_result_ids']), 3)
            # A sixth distinct disassembly remains a valid model choice.
            return action('command', 'terminal2',
                          command=f'objdump -d --start-address=200 {binary}')

        def after_sixth(request):
            self.assertEqual(request['recent_static_focus']['observed_commands'], 6)
            return action('need_user')

        previous = {'target_ip': 'host9.dreamhack.games:31567',
                    'target_kind': 'dreamhack', 'history': [], 'images': [],
                    'attachments': attachments}
        planner = ThreadedPlanner([
            *(action('command', 'terminal2', command=command) for command in commands),
            inspect, after_sixth])
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('host9.dreamhack.games:31567', 'inspect binary',
                              planner, {}, Event(), tmp,
                              terminal_factory=Terminals, previous=previous,
                              target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertIn('recent_static_focus', planner.prompts[5])
            self.assertIn('consecutive_static_analysis', planner.prompts[5])
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(state['history']), 6)

    def test_recent_static_streak_resets_on_dynamic_observation_or_write(self):
        binary = '/tmp/selected/prob'
        other = '/tmp/selected/prog.bin'
        attachments = {'previews': [
            {'path': 'prob', 'remote_path': binary},
            {'path': 'prog.bin', 'remote_path': other}]}

        def row(index, command, status='ready'):
            return {'id': f'item-{index}', 'action': 'command',
                    'command': command,
                    'result': {'status': status, 'output': 'disassembly'}}

        five = [row(index, f'objdump -d --start-address={index} {binary}')
                for index in range(5)]
        self.assertIsNone(_recent_static_drift(five[:4], attachments))
        self.assertEqual(_recent_static_drift(five, attachments)['observed_commands'], 5)
        self.assertIsNone(_recent_static_drift(five + [row(5, f'python3 {binary}')],
                                                attachments))
        self.assertIsNone(_recent_static_drift(five + [row(5, f'objdump -d {other}')],
                                                attachments))
        self.assertIsNone(_recent_static_drift(five + [row(5, f'r2 -w -c "aaa" {binary}')],
                                                attachments))
        self.assertIsNone(_recent_static_drift(five + [row(5, f'objdump -d {binary}',
                                                          status='running')], attachments))

    def test_distinct_local_probes_with_same_short_outcome_are_advisory(self):
        binary = '/tmp/selected/prob'
        attachments = {'previews': [{'path': 'prob', 'remote_path': binary}]}
        rows = [{'id': f'local-{i}', 'action': 'command', 'terminal': 'terminal2',
                 'command': (f'python3 -c "import pexpect; '
                             f'pexpect.spawn(\'{binary}\'); print({i})"'),
                 'result': {'status': 'ready',
                            'output': f'trial {i}\nshow 12 b\\\'menu\\\''}}
                for i in range(4)]
        self.assertIsNone(_recent_dynamic_stagnation(rows[:3], attachments))
        hint = _recent_dynamic_stagnation(rows, attachments)
        self.assertEqual(hint['status'], 'repeated_short_local_observation')
        self.assertEqual(hint['observed_commands'], 4)
        self.assertIn('show 12', hint['outcome_excerpt'])
        self.assertEqual(len(hint['latest_result_ids']), 3)
        self.assertIsNone(_recent_dynamic_stagnation(rows, attachments, pending={'id': 'x'}))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'command': rows[0]['command']}], attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'action': 'input'}], attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'terminal': 'terminal1'}], attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'result': {'status': 'running',
                                                'output': rows[-1]['result']['output']}}],
            attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'result': {'status': 'ready',
                                                'output': 'MARKER\nshow 12 b\\\'menu\\\''}}],
            attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'result': {'status': 'ready',
                                                'output': 'DH{current_instance_flag}'}}],
            attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'command': f'objdump -d {binary}'}], attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'command':
                          f'python3 -c "import subprocess; subprocess.run([\'objdump\',\'{binary}\'])"'}],
            attachments))
        self.assertIsNone(_recent_dynamic_stagnation(
            rows[:-1] + [{**rows[-1], 'command': rows[-1]['command'] +
                          ' host9.dreamhack.games:31567'}],
            attachments, target_ip='host9.dreamhack.games:31567'))

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_dynamic_stagnation_hint_reaches_native_followup_without_blocking(self):
        binary = '/tmp/selected/prob'
        attachments = {'previews': [{'path': 'prob', 'remote_path': binary}]}
        commands = [f'python3 -c "import pexpect; pexpect.spawn(\'{binary}\'); print({i})"'
                    for i in range(4)]
        thread = '018f4382-3829-786a-93f5-06615080f79a'

        class ProbeTerm(Term):
            def __init__(self):
                super().__init__()
                self.index = 0

            def command(self, *_args, **_kwargs):
                self.index += 1
                return {'status': 'ready',
                        'output': f'trial {self.index}\nshow 12 b\\\'menu\\\'',
                        'reason': 'marker'}

        class ThreadedPlanner(Planner):
            def __init__(self, steps):
                super().__init__(steps)
                self.prompts = []

            def request_chat(self, prompt, output_schema, folder, stop, *,
                             thread_id=None, images=()):
                self.prompts.append(prompt)
                value = super().request_json(prompt, output_schema, folder, stop,
                                             images=images)
                return value, thread

        def inspect(request):
            self.assertEqual(request['recent_dynamic_focus']['observed_commands'], 4)
            return action('need_user')

        previous = {'target_ip': 'host9.dreamhack.games:31567',
                    'target_kind': 'dreamhack', 'history': [], 'images': [],
                    'attachments': attachments}
        planner = ThreadedPlanner([
            *(action('command', 'terminal2', command=command) for command in commands),
            inspect])
        terminals = Terminals()
        terminals.items['terminal2'] = ProbeTerm()
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('host9.dreamhack.games:31567', 'inspect binary',
                              planner, {}, Event(), tmp,
                              terminal_factory=lambda: terminals, previous=previous,
                              target_kind='dreamhack', research=lambda _: []).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertIn('recent_dynamic_focus', planner.prompts[4])
            self.assertIn('repeated_short_local_observation', planner.prompts[4])
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(state['history']), 4)

    def test_no_note_is_negative_observation_for_next_plan(self):
        self.assertIn('MTE tag mismatch', _negative_result({
            'status': 'ready', 'output': '[MTE PANIC] MTE tag mismatch at address 0x123'},
            'input'))
        class MenuTerm(Term):
            def command(self, *_args, **_kwargs):
                self.state = 'running'
                return {'status': 'running', 'output': '4) show note\n>',
                        'reason': 'output_idle'}

            def send(self, *_args):
                return {'status': 'running', 'output': 'No note\n4) show note\n>',
                        'reason': 'output_idle', 'sent': True}

        class MenuTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, MenuTerm())
                return self.items[name]

        def inspect(request):
            self.assertIn('No note', request['last_plan_error'])
            self.assertTrue(any('No note' in row['observation'] for row in
                                request['investigation_digest']['failed_observations']))
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            observer = Mock()
            result = CtfAgent('10.5.6.7', '노트 기능을 확인해 주세요', Planner([
                action('interactive_start', 'terminal1', command='nc 10.5.6.7 1234'),
                action('input', 'terminal1', value='1'), inspect]),
                {}, Event(), tmp, terminal_factory=MenuTerminals,
                observer=observer).run()
            self.assertEqual(result['status'], 'needs_user')
            negative_event = next(call for call in observer.emit.call_args_list
                                  if call.args[0] == 'result'
                                  and 'No note' in call.kwargs.get('output', ''))
            self.assertEqual(negative_event.args[1], 'blocked')
            self.assertEqual(negative_event.kwargs['error_type'], 'negative_observation')

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_one_focused_reference_refresh_after_repeated_plan(self):
        from desktop_agent import ctf_agent
        target = 'host9.dreamhack.games:31567'
        previous = {'target_ip': target, 'target_kind': 'dreamhack',
                    'history': [], 'images': [],
                    'attachments': {'previews': [
                        {'path': 'note_vm_bytecode.bin',
                         'remote_path': '/tmp/selected/note_vm_bytecode.bin'}]}}
        first = action('command', 'terminal2',
                       command='file /tmp/selected/note_vm_bytecode.bin')

        def inspect(request):
            self.assertEqual(len(request['public_reference']), 1)
            self.assertIn('동일한 명령', request['last_plan_error'])
            return action('need_user')

        with patch.object(ctf_agent, 'search_github', side_effect=[[], [
                {'source': 'https://github.com/example/reference', 'match_kind': 'general'}
                ]]) as search:
            with tempfile.TemporaryDirectory() as tmp:
                result = CtfAgent(target, '문제 파일을 분석해 주세요',
                                  Planner([first, first, inspect]), {}, Event(), tmp,
                                  terminal_factory=Terminals, target_kind='dreamhack',
                                  previous=previous).run()
                self.assertEqual(result['status'], 'needs_user')
                self.assertEqual(search.call_count, 2)
                self.assertIn('note_vm_bytecode.bin',
                              search.call_args_list[1].kwargs['focus'])

    def test_tool_inventory_is_observed_before_planning_and_journaled(self):
        class ProbeTerm(Term):
            def command(self, command, *_args, **_kwargs):
                marker = re.search(r'__CTF_TOOLS_[0-9a-f]+__', command).group(0)
                output = '\n'.join(f'{marker}|{name}|{int(name != "rg")}'
                                   for name in KALI_ANALYSIS_TOOLS)
                return {'status': 'ready', 'reason': 'marker', 'output': output}

        class ProbeTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, ProbeTerm())
                return self.items[name]

        def inspect(request):
            inventory = request['tool_inventory']
            self.assertEqual(inventory['status'], 'observed')
            self.assertIn('rg', inventory['missing'])
            self.assertIn('grep', inventory['available'])
            self.assertIn('pwnlib', inventory['available'])
            self.assertIn('stdin=PIPE', request['pwn_local_io_hint'])
            self.assertIn('pwn_local_io_hint', _thread_delta(request))
            self.assertEqual(request['terminal_states']['terminal2'], 'ready')
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '도구를 사용해 분석해 주세요',
                              Planner([inspect]), {}, Event(), tmp,
                              terminal_factory=ProbeTerminals,
                              probe_tools=True).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            journal = json.loads((Path(tmp) / 'tool-inventory.json').read_text(encoding='utf-8'))
            self.assertEqual(result['status'], 'needs_user')
            self.assertIsNone(state['pending'])
            self.assertEqual(state['tool_inventory']['status'], 'observed')
            self.assertEqual(journal['inventory'], state['tool_inventory'])
            self.assertNotIn('10.5.6.7', journal['command'])
            self.assertEqual(state['history'], [])

    def test_pwnlib_probe_checks_module_not_executable_and_hint_needs_install(self):
        command = _tool_probe_command('__CTF_TOOLS_0123456789abcdef__')
        self.assertIn('find_spec("pwnlib")', command)
        self.assertIn('|pwnlib|1', command)
        self.assertNotIn('for tool in pwnlib', command)

        class ProbeTerm(Term):
            def command(self, command, *_args, **_kwargs):
                marker = re.search(r'__CTF_TOOLS_[0-9a-f]+__', command).group(0)
                output = '\n'.join(f'{marker}|{name}|{int(name != "pwnlib")}'
                                   for name in KALI_ANALYSIS_TOOLS)
                return {'status': 'ready', 'reason': 'marker', 'output': output}

        class ProbeTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, ProbeTerm())
                return self.items[name]

        def inspect(request):
            self.assertIn('pwnlib', request['tool_inventory']['missing'])
            self.assertNotIn('pwn_local_io_hint', request)
            self.assertNotIn('pwn_local_io_hint', _thread_delta(request))
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '도구를 확인해 주세요',
                              Planner([inspect]), {}, Event(), tmp,
                              terminal_factory=ProbeTerminals,
                              probe_tools=True).run()
            self.assertEqual(result['status'], 'needs_user')

    def test_unparseable_completed_tool_inventory_is_unverified(self):
        class UnknownTerm(Term):
            def command(self, *_args, **_kwargs):
                return {'status': 'ready', 'reason': 'marker', 'output': 'unexpected output'}

        class UnknownTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, UnknownTerm())
                return self.items[name]

        def inspect(request):
            self.assertEqual(request['tool_inventory']['status'], 'unverified')
            self.assertEqual(request['tool_inventory']['available'], [])
            self.assertEqual(request['tool_inventory']['missing'], [])
            self.assertNotIn('pwn_local_io_hint', request)
            return action('need_user')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '도구를 사용해 분석해 주세요',
                              Planner([inspect]), {}, Event(), tmp,
                              terminal_factory=UnknownTerminals,
                              probe_tools=True).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(result['status'], 'needs_user')
            self.assertIsNone(state['pending'])

    def test_ambiguous_tool_inventory_keeps_pending(self):
        class UncertainTerm(Term):
            def command(self, *_args, **_kwargs):
                return {'status': 'running', 'reason': 'output_idle', 'output': ''}

        class UncertainTerminals(Terminals):
            def get(self, name):
                self.items.setdefault(name, UncertainTerm())
                return self.items[name]

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, '불명확'):
                CtfAgent('10.5.6.7', '도구를 사용해 분석해 주세요', Planner([]),
                         {}, Event(), tmp, terminal_factory=UncertainTerminals,
                         probe_tools=True).run()
            state = json.loads((Path(tmp) / 'ctf-session.json').read_text(encoding='utf-8'))
            self.assertEqual(state['pending']['action'], 'tool_inventory')
            self.assertEqual(state['history'], [])

    @patch('desktop_agent.ctf_agent.verify_prior_attachments', new=lambda *args: True)
    def test_underexplored_attachment_interrupts_consecutive_disassembly(self):
        target = 'host9.dreamhack.games:31567'
        prob = '/tmp/selected/prob'
        sidecar = '/tmp/selected/bytecode_notes.bin'
        previous = {'target_ip': target, 'target_kind': 'dreamhack',
                    'images': [],
                    'attachments': {'previews': [
                        {'path': 'prob', 'remote_path': prob},
                        {'path': 'bytecode_notes.bin', 'remote_path': sidecar}]},
                    'history': [
                        {'id': f'prior-{index}', 'action': 'command', 'terminal': 'terminal2',
                         'command': f'objdump -d --start-address={index} {prob}',
                         'input': '', 'result': {'status': 'ready', 'output': 'assembly',
                                                  'reason': 'marker'}}
                        for index in range(8)]}
        first = action('command', 'terminal2',
                       command=f'objdump -d --start-address=100 {prob}')
        second = action('command', 'terminal2',
                        command=f'objdump -d --start-address=200 {prob}')

        def pivot(request):
            self.assertEqual(request['analysis_focus']['status'], 'underexplored')
            self.assertEqual(request['analysis_focus']['next_files'][0]['path'],
                             'bytecode_notes.bin')
            self.assertIn('덜 조사한 파일', request['last_plan_error'])
            self.assertEqual(len(request['history']), 1)
            return action('command', 'terminal2', command=f'file {sidecar}')

        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent(target, '첨부 실행 파일을 분석해 주세요',
                              Planner([first, second, pivot, action('need_user')]),
                              {}, Event(), tmp, terminal_factory=Terminals,
                              previous=previous, target_kind='dreamhack',
                              research=lambda _: []).run()
            state = json.loads((Path(tmp) / 'dreamhack-session.json').read_text(encoding='utf-8'))
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual([row['command'] for row in state['history']],
                             [first['command'], f'file {sidecar}'])
            self.assertEqual(len(list(Path(tmp).glob('*/analysis-pivot.json'))), 1)
            self.assertIsNone(state['pending'])

    def test_empty_wait_stall_replans_without_fourth_wait(self):
        class WaitingTerm(Term):
            def __init__(self):
                super().__init__()
                self.wait_calls = 0

            def command(self, *_args, **_kwargs):
                self.state = 'running'
                return {'status': 'running', 'reason': 'output_idle', 'output': 'waiting'}

            def wait(self, *_args):
                self.wait_calls += 1
                return {'status': 'running', 'reason': 'output_idle', 'output': ''}

        terminals = Terminals()
        terminal = WaitingTerm()
        terminals.items['terminal1'] = terminal

        def after_stall(request):
            self.assertIn('wait는 전송하지 않았', request['last_plan_error'])
            self.assertEqual(len(request['history']), 4)
            return action('need_user')

        plans = [action('interactive_start', 'terminal1', command='nc 10.5.6.7 1234')]
        plans.extend(action('wait', 'terminal1') for _ in range(4))
        plans.append(after_stall)
        with tempfile.TemporaryDirectory() as tmp:
            result = CtfAgent('10.5.6.7', '서비스 출력을 확인해 주세요',
                              Planner(plans), {}, Event(), tmp,
                              terminal_factory=lambda: terminals).run()
            self.assertEqual(result['status'], 'needs_user')
            self.assertEqual(terminal.wait_calls, 3)
            self.assertEqual(len(list(Path(tmp).glob('*/wait-stall.json'))), 1)
