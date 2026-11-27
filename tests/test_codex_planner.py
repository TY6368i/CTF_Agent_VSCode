import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from desktop_agent.budget import RunBudget, BudgetExpired
from desktop_agent.codex_planner import CodexPlanner, CyberAccessRestricted, codex_command, reply_schema, subscription_env
from desktop_agent.catalog import parse_vms, choose_kali
from desktop_agent.process_runner import run_process
from desktop_agent.protocol import dump, write_json
from desktop_agent.engine import Agent
from desktop_agent.settings import load_settings
from test_agent import Desktop, Jev, Stop, step


def request():
    return {'session_id': 'session-한국어', 'request_id': 'request-1'}


def reply(req=None):
    req = req or request()
    return {'schema': 'desktop-plan/v2', **req, 'status': 'plan', 'reason': 'test', 'steps': [step()]}


class FakeRunner:
    def __init__(self, response=None, code=0):
        self.response, self.code, self.calls = response, code, []
    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.response is not None:
            write_json(Path(kwargs['folder'])/'response.json', self.response)
        return {'returncode': self.code, 'stdout': '', 'stderr': 'example error' if self.code else ''}


class CodexTests(unittest.TestCase):
    def test_schema_pins_ids_and_disallows_extra_fields(self):
        schema = reply_schema(request())
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(schema['properties']['request_id']['enum'], ['request-1'])
        self.assertFalse(schema['properties']['steps']['items']['additionalProperties'])

    def test_utf8_stdin_schema_and_file_validation(self):
        fake = FakeRunner(reply())
        with tempfile.TemporaryDirectory(prefix='공백 경로 ') as tmp:
            planner = CodexPlanner(runner=fake, command=['codex.exe'])
            path = planner.ask('안녕 & echo DO_NOT_EXECUTE', request(), tmp, Stop())
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['session_id'], 'session-한국어')
            args, options = fake.calls[0]
            self.assertIn('--output-schema', args)
            self.assertEqual(args[-1], '-')
            self.assertFalse(any('DO_NOT_EXECUTE' in x for x in args))
            self.assertIn('DO_NOT_EXECUTE', options['stdin_path'].read_text(encoding='utf-8'))
            self.assertIn('read-only', args)
            self.assertEqual(args[args.index('--model') + 1], 'gpt-6-sol')
            self.assertIn('model_provider="openai"', args)
            self.assertIn('forced_login_method="chatgpt"', args)

    def test_explicit_model_selection_still_overrides_sol_default(self):
        fake = FakeRunner(reply())
        with tempfile.TemporaryDirectory() as tmp:
            CodexPlanner(config={'codex_model': 'gpt-6-luna'}, runner=fake,
                         command=['codex']).ask('x', request(), tmp, Stop())
            args = fake.calls[0][0]
            self.assertEqual(args[args.index('--model') + 1], 'gpt-6-luna')

    def test_image_is_passed_as_cli_file_not_prompt_text(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            photo = root / 'photo.png'
            Image.new('RGB', (8, 8), 'cyan').save(photo)
            fake = FakeRunner({'ok': True})
            planner = CodexPlanner(runner=fake, command=['codex.exe'])
            result = planner.request_json('사진을 보세요', {'type': 'object'},
                                          root / 'plan', Stop(), images=[photo])
            self.assertEqual(result, {'ok': True})
            args, options = fake.calls[0]
            self.assertEqual(args[args.index('--image') + 1], str(photo))
            self.assertNotIn(str(photo), options['stdin_path'].read_text(encoding='utf-8'))
            self.assertTrue((root / 'plan' / 'image-inputs.json').is_file())

    def test_stale_id_is_rejected(self):
        bad = reply(); bad['request_id'] = 'old'
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                CodexPlanner(runner=FakeRunner(bad), command=['codex']).ask('x', request(), tmp, Stop())

    def test_arbitrary_action_is_rejected(self):
        bad = reply(); bad['steps'][0]['action'] = 'shell'
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                CodexPlanner(runner=FakeRunner(bad), command=['codex']).ask('x', request(), tmp, Stop())

    def test_same_request_never_reuses_output(self):
        fake = FakeRunner(reply())
        with tempfile.TemporaryDirectory() as tmp:
            planner = CodexPlanner(runner=fake, command=['codex'])
            planner.ask('x', request(), tmp, Stop())
            with self.assertRaises(RuntimeError):
                planner.ask('x', request(), tmp, Stop())
            self.assertEqual(len(fake.calls), 1)

    def test_nonzero_exit_is_not_accepted_even_with_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                CodexPlanner(runner=FakeRunner(reply(), 1), command=['codex']).ask('x', request(), tmp, Stop())
            self.assertEqual(json.loads((Path(tmp)/'codex_status.json').read_text(encoding='utf-8'))['status'], 'failed')

    def test_cyber_policy_block_stops_with_clear_reason_and_no_retry(self):
        calls = []
        def blocked_runner(argv, **kwargs):
            calls.append(argv)
            return {'returncode': 1, 'stdout': '', 'stderr':
                    'ERROR: This content was flagged for possible cybersecurity risk. '
                    'Confirm that the access_programs.cyber parameter is set to the appropriate tier.'}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(CyberAccessRestricted) as failure:
                CodexPlanner(runner=blocked_runner, command=['codex']).ask('x', request(), tmp, Stop())
            self.assertIn('접근 정책', str(failure.exception))
            self.assertNotIn('access_programs.cyber', str(failure.exception))
            self.assertEqual(len(calls), 1)
            status = json.loads((Path(tmp)/'codex_status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['failure_kind'], 'cyber_access_restricted')
            self.assertFalse((Path(tmp)/'response.json').exists())

    def test_missing_output_is_not_stdout_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                CodexPlanner(runner=FakeRunner(), command=['codex']).ask('x', request(), tmp, Stop())

    def test_stop_after_response_prevents_use(self):
        stop = Stop()
        def runner(argv, **kwargs):
            write_json(Path(kwargs['folder'])/'response.json', reply())
            stop.set()
            return {'returncode': 0, 'stderr': '', 'stdout': ''}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InterruptedError):
                CodexPlanner(runner=runner, command=['codex']).ask('x', request(), tmp, stop)

    def test_no_secret_or_api_key_in_child_environment(self):
        with patch.dict(os.environ, {'TYPESAFE_API_KEY':'secret-jev', 'OPENAI_API_KEY':'secret-api', 'CODEX_API_KEY':'secret-codex'}):
            env = subscription_env()
            self.assertNotIn('TYPESAFE_API_KEY', env)
            self.assertNotIn('OPENAI_API_KEY', env)
            self.assertNotIn('CODEX_API_KEY', env)
            self.assertEqual(os.environ['TYPESAFE_API_KEY'], 'secret-jev')

    def test_route_cannot_invent_executable(self):
        fake = FakeRunner({'app_id':'powershell.exe', 'reason':'x'})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                CodexPlanner(runner=fake, command=['codex']).resolve_app('x', [{'app_id':'notepad'}], tmp, Stop())

    def test_api_key_auth_reports_setup_instead_of_calling_model(self):
        def runner(argv, **kwargs):
            return {'returncode':0, 'stdout':'codex 1.0' if '--version' in argv else '', 'stderr':'Logged in using an API key'}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, 'API 키'):
                CodexPlanner(runner=runner, command=['codex']).diagnose(tmp, Stop())

    def test_npm_shim_resolves_to_node_without_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp)/'codex.cmd'; shim.touch()
            script = Path(tmp)/'node_modules/@openai/codex/bin/codex.js'
            script.parent.mkdir(parents=True); script.touch()
            node = Path(tmp)/'node.exe'; node.touch()
            self.assertEqual(codex_command(str(shim), windows=True), [str(node), str(script)])

    def test_unrecognized_shim_never_runs_cmd(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp)/'custom.bat'; shim.touch()
            with self.assertRaises(RuntimeError): codex_command(str(shim))

    def test_windows_path_prefers_cmd_over_posix_launcher(self):
        with tempfile.TemporaryDirectory(prefix='Codex 한글 경로 ') as tmp:
            root = Path(tmp)
            shim = root/'codex.cmd'; shim.touch()
            posix = root/'codex'; posix.write_text('#!/bin/sh\nexec node codex.js')
            script = root/'node_modules/@openai/codex/bin/codex.js'
            script.parent.mkdir(parents=True); script.touch()
            node = root/'runtime/node.exe'; node.parent.mkdir(); node.touch()
            paths = {'codex': str(posix), 'codex.cmd': str(shim), 'node.exe': str(node)}
            with patch('desktop_agent.codex_planner.shutil.which', side_effect=paths.get) as lookup:
                self.assertEqual(codex_command(windows=True), [str(node), str(script)])
                self.assertNotIn(('codex',), [call.args for call in lookup.call_args_list])
                self.assertNotIn(('node',), [call.args for call in lookup.call_args_list])

    def test_windows_extensionless_and_powershell_shims_use_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root/'node_modules/@openai/codex/bin/codex.js'
            script.parent.mkdir(parents=True); script.touch()
            node = root/'node.exe'; node.touch()
            for name in ('codex', 'codex.ps1'):
                with self.subTest(name=name):
                    shim = root/name; shim.write_text('text launcher, not a PE executable')
                    self.assertEqual(codex_command(str(shim), windows=True), [str(node), str(script)])

    def test_windows_native_exe_takes_priority_without_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'codex.exe'; exe.touch()
            with patch('desktop_agent.codex_planner.shutil.which',
                       side_effect=lambda name: str(exe) if name == 'codex.exe' else None) as lookup:
                self.assertEqual(codex_command(windows=True), [str(exe)])
                lookup.assert_called_once_with('codex.exe')

    def test_windows_js_entry_uses_real_node_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp)/'codex.js'; script.touch()
            node = Path(tmp)/'runtime/node.exe'; node.parent.mkdir(); node.touch()
            with patch('desktop_agent.codex_planner.shutil.which',
                       side_effect=lambda name: str(node) if name == 'node.exe' else None):
                self.assertEqual(codex_command(str(script), windows=True), [str(node), str(script)])

    def test_windows_never_falls_back_to_node_text_shim(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp)/'codex.js'; script.touch()
            node = Path(tmp)/'node'; node.write_text('#!/bin/sh')
            with patch('desktop_agent.codex_planner.shutil.which', return_value=str(node)):
                with self.assertRaisesRegex(RuntimeError, 'node.exe'):
                    codex_command(str(script), windows=True)

    def test_unrecognized_windows_text_file_is_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('codex', 'codex.txt'):
                with self.subTest(name=name):
                    shim = Path(tmp)/name; shim.write_text('not executable')
                    with self.assertRaises(RuntimeError):
                        codex_command(str(shim), windows=True)

    def test_missing_node_reports_setup_before_process_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp)/'codex.js'; script.touch()
            with patch('desktop_agent.codex_planner.shutil.which', return_value=None):
                with self.assertRaisesRegex(RuntimeError, 'Node.js'):
                    codex_command(str(script), windows=True)

    def test_failed_version_does_not_try_login_and_records_launcher(self):
        fake = FakeRunner(code=1)
        with tempfile.TemporaryDirectory() as tmp:
            planner = CodexPlanner(runner=fake, command=['node.exe', 'codex.js'])
            with self.assertRaisesRegex(RuntimeError, '버전 확인 실패'):
                planner.diagnose(Path(tmp)/'diagnostics', Stop())
            self.assertEqual(len(fake.calls), 1)
            self.assertEqual(json.loads((Path(tmp)/'diagnostics/launcher.json').read_text(encoding='utf-8')),
                             {'executable': 'node.exe', 'arguments': ['codex.js']})

    def test_winerror193_records_executable_and_does_not_retry_with_shell(self):
        error = OSError('invalid Win32 application'); error.winerror = 193
        with tempfile.TemporaryDirectory() as tmp:
            with patch('desktop_agent.process_runner.subprocess.Popen', side_effect=error) as popen:
                planner = CodexPlanner(command=['broken-codex.exe'])
                with self.assertRaisesRegex(RuntimeError, r'WinError 193.*broken-codex.exe'):
                    planner.diagnose(Path(tmp)/'diagnostics', Stop())
                self.assertEqual(popen.call_count, 1)
                self.assertFalse(popen.call_args.kwargs['shell'])
                self.assertTrue((Path(tmp)/'diagnostics/launcher.json').is_file())


class ProcessTests(unittest.TestCase):
    def test_real_child_utf8_stdin_and_stdout(self):
        with tempfile.TemporaryDirectory(prefix='space 한글 ') as tmp:
            source = Path(tmp)/'prompt.txt'; source.write_text('안녕 & echo example', encoding='utf-8')
            result = run_process([sys.executable, '-c', 'import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'],
                                 folder=tmp, stop=RunBudget(), stdin_path=source, timeout=3)
            self.assertEqual(result['stdout'], '안녕 & echo example')

    def test_timeout_terminates_child_before_late_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                run_process([sys.executable, '-c', 'import time;from pathlib import Path;time.sleep(1);Path("late").touch()'],
                            folder=tmp, stop=RunBudget(), timeout=.15)
            self.assertLess(time.monotonic()-start, 2)
            self.assertFalse((Path(tmp)/'late').exists())

    def test_stop_terminates_child(self):
        stop = threading.Event()
        timer = threading.Timer(.15, stop.set); timer.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(InterruptedError):
                    run_process([sys.executable, '-c', 'import time;time.sleep(10)'], folder=tmp, stop=RunBudget(stop), timeout=3)
        finally:
            timer.cancel()

    def test_shared_budget_expires_during_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BudgetExpired):
                run_process([sys.executable, '-c', 'import time;time.sleep(10)'], folder=tmp, stop=RunBudget(seconds=.1), timeout=3)

    def test_actual_cli_file_transport_through_agent_loop(self):
        # A real local child emulates ONLY the CLI file contract, not model intelligence.
        script = '''import sys,json
from pathlib import Path
args=sys.argv
schema=json.loads(Path(args[args.index('--output-schema')+1]).read_text(encoding='utf-8'))
p=sys.stdin.buffer.read().decode('utf-8')
request=json.loads(p[p.rfind('\\n\\n{')+2:])
s={'id':'s1','instruction':'입력','action':'type_text','target':{'text':'','role':'Edit','source':'any','window_title':''},'value':'안녕','expected':{'kind':'input_equals','value':'안녕'}}
done='전체 목표' in request['reason']
obj={'schema':'desktop-plan/v2','session_id':request['session_id'],'request_id':request['request_id'],'status':'done' if done else 'plan','reason':'fixture','steps':[] if done else [s]}
Path(args[args.index('--output-last-message')+1]).write_text(json.dumps(obj,ensure_ascii=False),encoding='utf-8')
'''
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp)/'fake_cli.py'; script_path.write_text(script, encoding='utf-8')
            desktop = Desktop()
            planner = CodexPlanner(command=[sys.executable, str(script_path)])
            agent = Agent(desktop, Jev(), planner, RunBudget(), Path(tmp)/'session', lambda _:None, ['notepad.exe'])
            result = agent.run('메모장에 안녕을 입력해 줘')
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(desktop.calls, ['type_text'])
            self.assertEqual(len(list(Path(tmp).rglob('accepted.json'))), 2)


class CatalogAndBudgetTests(unittest.TestCase):
    def test_vm_selection_is_unambiguous(self):
        vms = parse_vms('"Kali Linux" {00000000-0000-0000-0000-000000000001}\n"Ubuntu" {00000000-0000-0000-0000-000000000002}')
        self.assertEqual(choose_kali(vms)['name'], 'Kali Linux')
        with self.assertRaises(RuntimeError): choose_kali(vms + [{'name':'Kali clone', 'uuid':'other'}])
        self.assertEqual(choose_kali(vms, 'Ubuntu')['name'], 'Ubuntu')

    def test_invalid_user_settings_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_settings(tmp)['max_seconds'], 1200)
            write_json(Path(tmp)/'settings.json', {'max_seconds': 1201})
            with self.assertRaises(ValueError): load_settings(tmp)

    def test_agent_budget_expired_never_clicks(self):
        with tempfile.TemporaryDirectory() as tmp:
            desktop = Desktop()
            agent = Agent(desktop, Jev(), None, RunBudget(seconds=0), Path(tmp)/'session', lambda _:None, ['notepad.exe'])
            result = agent.run('x')
            self.assertEqual(result['status'], 'timeout')
            self.assertEqual(desktop.calls, [])


if __name__ == '__main__': unittest.main()
