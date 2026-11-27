import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from desktop_agent.budget import RunBudget
from desktop_agent.catalog import with_guest_catalog, ensure_kali_running
from desktop_agent.guest_agent import GuestAgent, validate_plan
from desktop_agent.settings import DEFAULTS, load_settings, save_ssh_target
from desktop_agent.ssh_transport import SSHTransport, validate_connection


def plan(request, argv=None, status='run', evidence=None):
    return dict(schema='kali-command-plan/v1', session_id=request['session_id'],
                request_id=request['request_id'], status=status, reason='실제 결과 확인',
                argv=argv or ([] if status != 'run' else ['pwd']),
                cwd='/tmp' if status == 'run' else '',
                timeout_seconds=10 if status == 'run' else 1, evidence=evidence or [])


class FakeTransport:
    def __init__(self, fail=False, ambiguous=False):
        self.calls = []
        self.fail, self.ambiguous = fail, ambiguous

    def probe(self, folder, stop):
        return dict(schema='kali-probe/v1', user='kali', home='/home/kali',
                    cwd='/home/kali', system='Linux', python='3.12')

    def execute(self, step, ident, folder, stop):
        self.calls.append(step)
        if self.ambiguous:
            raise RuntimeError('connection lost')
        return dict(id=ident, argv=step['argv'], cwd=step['cwd'],
                    returncode=1 if self.fail else 0, stdout='실제 출력', stderr='',
                    timed_out=False, output_limited=False, error='', elapsed_seconds=.01)


class FakePlanner:
    def __init__(self, responses):
        self.responses = iter(responses)

    def request_json(self, prompt, schema, folder, stop):
        request = json.loads((Path(folder) / 'request.json').read_text(encoding='utf-8'))
        return next(self.responses)(request)


class GuestLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.transport = FakeTransport()
        self.stop = RunBudget(seconds=30)
        self.settings = dict(DEFAULTS)

    def run_agent(self, responses):
        return GuestAgent(self.transport, FakePlanner(responses), self.stop,
                          self.folder, self.settings).run('칼리에서 현재 위치와 파일 목록 알려줘')

    def test_multiple_commands_then_evidence(self):
        result = self.run_agent([
            lambda r: plan(r, ['pwd']), lambda r: plan(r, ['ls', '-la']),
            lambda r: plan(r, status='done', evidence=[x['id'] for x in r['history']])])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(self.transport.calls), 2)
        state = json.loads((self.folder / 'guest-session.json').read_text(encoding='utf-8'))
        self.assertIsNone(state['pending'])
        self.assertEqual(len(state['history']), 2)

    def test_done_without_execution_rejected(self):
        result = self.run_agent([lambda r: plan(r, status='done', evidence=['invented'])])
        self.assertEqual(result['status'], 'needs_user')
        self.assertFalse(self.transport.calls)

    def test_ambiguous_ssh_result_publishes_blocked_without_output(self):
        observer = Mock()
        planner = FakePlanner([lambda r: plan(r, ['echo', 'private-argument'])])
        with self.assertRaises(RuntimeError):
            GuestAgent(FakeTransport(ambiguous=True), planner, self.stop, self.folder,
                       self.settings, observer=observer).run('inspect')
        self.assertEqual(observer.emit.call_args.args[:2], ('error', 'blocked'))
        self.assertNotIn('private-argument', str(observer.mock_calls))
        state = json.loads((self.folder / 'guest-session.json').read_text(encoding='utf-8'))
        self.assertIsNotNone(state['pending'])

    def test_multiline_completion_report_does_not_repeat_command(self):
        report = 'ifconfig 실행 결과:\r\n인터페이스\t주소\n' + '실제 결과 설명\n' * 300
        def finish(request):
            response = plan(request, status='done', evidence=[request['history'][0]['id']])
            response['reason'] = report
            return response
        result = self.run_agent([lambda r: plan(r, ['ifconfig']), finish])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['reason'], report)
        self.assertEqual(len(self.transport.calls), 1)

    def test_report_validation_names_field_and_rejects_unsafe_controls(self):
        request = dict(session_id='current', request_id='new')
        for reason in ('\x00', 'text\x1b[2J', 'x' * 12001, '', 123):
            response = plan(request)
            response['reason'] = reason
            with self.subTest(reason_type=type(reason).__name__), self.assertRaisesRegex(ValueError, 'reason'):
                validate_plan(response, request)

    def test_failed_command_is_not_completion_evidence(self):
        self.transport.fail = True
        result = self.run_agent([lambda r: plan(r),
            lambda r: plan(r, status='done', evidence=[r['history'][0]['id']])])
        self.assertEqual(result['status'], 'needs_user')

    def test_repeated_command_not_executed_twice(self):
        result = self.run_agent([lambda r: plan(r), lambda r: plan(r)])
        self.assertEqual(result['status'], 'needs_user')
        self.assertEqual(len(self.transport.calls), 1)

    def test_unknown_result_keeps_pending_without_retry(self):
        self.transport.ambiguous = True
        with self.assertRaisesRegex(RuntimeError, 'connection lost'):
            self.run_agent([lambda r: plan(r)])
        state = json.loads((self.folder / 'guest-session.json').read_text(encoding='utf-8'))
        self.assertIsNotNone(state['pending'])
        self.assertFalse(state['history'])
        self.assertEqual(len(self.transport.calls), 1)

    def test_stop_after_model_prevents_execution(self):
        def respond(request):
            self.stop.set()
            return plan(request)
        with self.assertRaises(InterruptedError):
            self.run_agent([respond])
        self.assertFalse(self.transport.calls)

    def test_action_limit(self):
        self.settings['max_actions'] = 1
        result = self.run_agent([lambda r: plan(r), lambda r: plan(r, ['ls'])])
        self.assertEqual(result['status'], 'paused')
        self.assertEqual(len(self.transport.calls), 1)

    def test_stale_plan_and_invalid_cwd_rejected(self):
        request = dict(session_id='current', request_id='new')
        for key, value in [('request_id', 'old'), ('cwd', 'C:/Windows'),
                           ('timeout_seconds', True), ('extra', 'unexpected')]:
            p = plan(request)
            p[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_plan(p, request)


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / '.ssh').mkdir()
        (self.home / '.ssh/known_hosts').write_text('test fixture', encoding='utf-8')
        key = self.home / 'fixture-key'
        key.write_text('test fixture, not a private key', encoding='utf-8')
        self.settings = dict(DEFAULTS, kali_ssh_host='127.0.0.1', kali_ssh_key=str(key))

    def test_pinned_identity_strict_host_key_and_no_shell(self):
        with patch('desktop_agent.ssh_transport.Path.home', return_value=self.home):
            args = SSHTransport(self.settings, executable='ssh').command()
        self.assertIn('StrictHostKeyChecking=yes', args)
        self.assertIn('BatchMode=yes', args)
        self.assertEqual(args[1:3], ['-F', 'none'])
        self.assertEqual(args[-3:], ['-l', 'kali', '127.0.0.1'])

    def test_connection_injection_rejected(self):
        for key, value in [('kali_ssh_host', '127.0.0.1;whoami'),
                           ('kali_ssh_user', '-oProxyCommand=x'), ('kali_ssh_port', True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_connection(dict(self.settings, **{key: value}))

    def test_public_key_not_accepted_as_private_key(self):
        pub = self.home / 'key.pub'
        pub.touch()
        with self.assertRaisesRegex(RuntimeError, '개인 키'):
            SSHTransport(dict(self.settings, kali_ssh_key=str(pub)), executable='ssh').command()

    def test_full_json_not_log_tail_and_model_args_only_stdin(self):
        argv = ['printf', '한글 & $(touch NEVER)']
        def runner(args, **kwargs):
            self.assertNotIn(argv[1], ' '.join(args))
            payload = json.loads(kwargs['stdin_path'].read_text(encoding='utf-8'))
            self.assertEqual(payload['argv'], argv)
            response = dict(id='current', argv=argv, cwd='/tmp', returncode=0,
                            stdout='x' * 15000, stderr='', error='', timed_out=False,
                            output_limited=False, elapsed_seconds=.01)
            (kwargs['folder'] / 'ssh.stdout.txt').write_text(json.dumps(response), encoding='utf-8')
            return dict(returncode=0, stdout='invalid JSON log tail', stderr='')
        t = SSHTransport(self.settings, runner=runner, executable='ssh')
        with patch('desktop_agent.ssh_transport.Path.home', return_value=self.home):
            r = t.execute(dict(argv=argv, cwd='/tmp', timeout_seconds=10), 'current',
                          self.home / 'request', RunBudget(seconds=30))
        self.assertEqual(len(r['stdout']), 15000)
        with self.assertRaisesRegex(RuntimeError, '이미 시도'):
            t.invoke({}, self.home / 'request', RunBudget(), 10)

    def test_settings_migration_and_catalog(self):
        (self.home / 'settings.json').write_text('{"codex_model":"user-model"}', encoding='utf-8')
        s = save_ssh_target(self.home, 'kali@127.0.0.1', 2222)
        self.assertEqual(s['codex_model'], 'user-model')
        self.assertEqual(load_settings(self.home)['kali_ssh_port'], 2222)
        self.assertEqual(with_guest_catalog([], s)[0]['app_id'], 'kali_ssh')
        self.assertEqual(with_guest_catalog([], DEFAULTS), [])

    def test_wrong_command_response_is_rejected(self):
        t = SSHTransport(self.settings, executable='ssh')
        response = dict(id='stale', argv=['pwd'], cwd='/tmp', returncode=0,
                        stdout='', stderr='', error='', timed_out=False,
                        output_limited=False, elapsed_seconds=.1)
        with patch.object(t, 'invoke', return_value=response), self.assertRaisesRegex(ValueError, '다른 명령'):
            t.execute(dict(argv=['pwd'], cwd='/tmp', timeout_seconds=5), 'current',
                      self.home / 'stale', RunBudget())

    def test_running_vm_does_not_require_gui_or_restart(self):
        manage = self.home / 'VBoxManage.exe'
        manage.touch()
        vm = '"kali-test" {12345678-1234-1234-1234-123456789abc}\n'
        app = dict(app_id='kali_vm', executable=str(self.home / 'VirtualBoxVM.exe'))
        with patch('desktop_agent.catalog.run_process', return_value=dict(returncode=0, stdout=vm)) as run:
            self.assertFalse(ensure_kali_running(app, DEFAULTS, self.home / 'launch', RunBudget(), lambda _: None))
        self.assertEqual(run.call_count, 2)
        self.assertEqual(app['vm_name'], 'kali-test')


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux guest helper only')
class RealGuestHelperTests(unittest.TestCase):
    def setUp(self):
        from desktop_agent.guest_runner import execute
        self.execute = execute
        self.temp = tempfile.TemporaryDirectory(prefix='guest space ')
        self.addCleanup(self.temp.cleanup)

    def run_command(self, args, seconds=3):
        return self.execute(dict(id='test', argv=args, cwd=self.temp.name, timeout_seconds=seconds))

    def test_utf8_cwd_and_literal_shell_symbols(self):
        value = '안녕 & $(touch NEVER)'
        r = self.run_command([sys.executable, '-c',
                              'import os,sys;print(os.getcwd());print(sys.argv[1])', value])
        self.assertEqual(r['returncode'], 0)
        self.assertEqual(r['stdout'].splitlines(), [self.temp.name, value])
        self.assertFalse((Path(self.temp.name) / 'NEVER').exists())

    def test_nonzero_and_stderr(self):
        r = self.run_command([sys.executable, '-c', 'import sys;print("오류",file=sys.stderr);sys.exit(7)'])
        self.assertEqual(r['returncode'], 7)
        self.assertIn('오류', r['stderr'])

    def test_missing_command_is_not_success(self):
        r = self.run_command(['/definitely-missing/command'])
        self.assertIsNone(r['returncode'])
        self.assertTrue(r['error'])

    def test_timeout_stops_child_process(self):
        marker = Path(self.temp.name) / 'must-not-exist'
        child = 'import time,pathlib;time.sleep(.8);pathlib.Path("must-not-exist").touch()'
        script = 'import subprocess,sys,time;subprocess.Popen([sys.executable,"-c",sys.argv[1]]);time.sleep(10)'
        r = self.run_command([sys.executable, '-c', script, child], .15)
        self.assertTrue(r['timed_out'])
        threading.Event().wait(1)
        self.assertFalse(marker.exists())

    def test_output_limit_stops_command(self):
        r = self.run_command([sys.executable, '-c', 'import sys;sys.stdout.write("x"*50000)'])
        self.assertTrue(r['output_limited'])
        self.assertLessEqual(len(r['stdout'].encode()), 24000)


if __name__ == '__main__':
    unittest.main()
