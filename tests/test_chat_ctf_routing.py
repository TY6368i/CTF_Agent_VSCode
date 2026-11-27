"""A chat request for execution reaches the existing CTF runner."""

import json
import math
import time
import unittest
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class CtfChatRoutingTests(unittest.TestCase):
    def test_notepad_typing_reaches_desktop_with_previous_chat_target(self):
        from queue import Queue
        from threading import Event
        from types import SimpleNamespace
        import app

        goal = '메모장에 안녕이라고 입력해줘'
        notepad = {'app_id': 'notepad', 'processes': ['notepad.exe']}
        worker = SimpleNamespace(jobs=Queue(), events=Queue(), stop_event=Event())
        worker.jobs.put((goal, {'max_seconds': 60, 'jev_model': 'test'}, 'test-key',
                         None, '10.1.2.3', (), False, ()))
        worker.jobs.put(None)
        with (TemporaryDirectory() as tmp, patch.object(app, 'DATA', Path(tmp)),
              patch.object(app, 'CodexPlanner') as planner,
              patch.object(app, 'discover_apps', return_value=[notepad]),
              patch.object(app, 'DashboardRecorder'), patch.object(app, 'Jev'),
              patch.object(app, 'prepare_app', return_value=notepad),
              patch.object(app, 'Agent') as agent, patch.object(app, 'answer_chat_turn') as chat):
            planner.return_value.resolve_app.return_value = {'app_id': 'notepad', 'reason': ''}
            agent.return_value.run.return_value = {'status': 'completed', 'reason': 'mock'}
            app.App.worker(worker)
            agent.return_value.run.assert_called_once_with(goal)
            planner.return_value.resolve_app.assert_called_once()
            chat.assert_not_called()

    def test_plain_followup_keeps_native_chat_thread_without_ssh(self):
        import app

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            thread = str(uuid4())
            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'answer_chat_turn', side_effect=[
                      ('첫 답변입니다.', thread), ('앞선 답변을 이어갑니다.', thread)]) as answer,
                  patch.object(app, 'SSHTransport') as ssh,
                  patch.object(app, 'DashboardRecorder') as dashboard):
                ui = app.App()
                ui.withdraw()
                for message in ('처음 질문', '그거 계속 설명해 줘'):
                    ui._composer_set(message)
                    ui.submit()
                    until = time.monotonic() + 5
                    while ui.busy and time.monotonic() < until:
                        ui.update()
                        time.sleep(.02)
                    self.assertFalse(ui.busy)
                self.assertEqual(answer.call_count, 2)
                self.assertEqual(answer.call_args_list[1].kwargs['thread_id'], thread)
                saved = app.ChatHistory(root / 'conversation.json')
                self.assertEqual([row['text'] for row in saved.messages[::2]],
                                 ['처음 질문', '그거 계속 설명해 줘'])
                ssh.assert_not_called()
                dashboard.assert_not_called()
                ui.close()
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    try:
                        ui.update()
                        if not ui.winfo_exists():
                            break
                    except app.tk.TclError:
                        break
                    time.sleep(.02)

    def test_ignite_uses_ctf_budget_and_dashboard_target(self):
        import app
        from unittest.mock import Mock

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured = []

            class FakeIgniteAgent:
                def __init__(self, target, planner, settings, budget, folder, log, **kwargs):
                    captured.append((target, math.isinf(budget.remaining())))

                def run(self):
                    return {'status': 'needs_user', 'reason': '모의 실행 결과'}

            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport') as transport,
                  patch.object(app, 'IgniteAgent', FakeIgniteAgent),
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[])):
                transport.return_value.probe.return_value = {
                    'user': 'kali', 'home': '/home/kali', 'system': 'Linux'}
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                ui._composer_set('/ignite 10.1.2.3')
                ui.submit()
                until = time.monotonic() + 5
                while ui.busy and time.monotonic() < until:
                    ui.update()
                    time.sleep(.02)
                self.assertFalse(ui.busy)
                self.assertEqual(captured, [('10.1.2.3', True)])
                self.assertEqual(dashboard.call_args.args[2:4], ('10.1.2.3', 0))
                ui.close()
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    try:
                        ui.update()
                        if not ui.winfo_exists():
                            break
                    except app.tk.TclError:
                        break
                    time.sleep(.02)

    def test_continue_uses_prior_history_and_failed_new_target_clears_binding(self):
        import app

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            prior = root / 'runs' / 'previous'
            prior.mkdir(parents=True)
            (prior / 'dreamhack-session.json').write_text(json.dumps({
                'schema': 'ctf-session/v1', 'session_id': 'previous-session',
                'target_kind': 'dreamhack', 'target_ip': 'host3.dreamhack.games:12345',
                'problem': '사용자가 시작한 문제', 'pending': None,
                'history': [{'id': 'old-observation', 'action': 'input',
                             'terminal': 'terminal1', 'command': '', 'input': '1',
                             'result': {'status': 'running', 'output': 'menu'}}],
            }), encoding='utf-8')
            (prior / 'result.json').write_text(json.dumps({
                'status': 'paused', 'reason': '단계 상한'}), encoding='utf-8')
            calls = []

            class FakeTransport:
                fail_probe = False

                def __init__(self, settings):
                    calls.append('transport')

                def probe(self, folder, budget):
                    if self.fail_probe:
                        raise ConnectionError('new instance unavailable')
                    return {'user': 'test', 'home': '/', 'system': 'test'}

            class FakeCtfAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    calls.append(('ctf', target, problem, kwargs['previous']['history'][0]['id']))
                    calls.append(('ctf_unlimited', math.isinf(budget.remaining())))
                    calls.append(('retarget', kwargs['allow_target_change']))

                def run(self):
                    return {'status': 'needs_user', 'reason': '모의 실행 결과'}

            class FakeDashboard:
                def __init__(self, *args, **kwargs):
                    pass

                def emit(self, *args, **kwargs):
                    pass

                def knowledge(self, *args, **kwargs):
                    return []

                def finish(self, *args, **kwargs):
                    pass

            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport', FakeTransport),
                  patch.object(app, 'CtfAgent', FakeCtfAgent),
                  patch.object(app, 'DashboardRecorder', FakeDashboard),
                  patch.object(app, 'discover_apps', return_value=[]),
                  patch.object(app, 'classify_followup', return_value='continue_ctf')):
                ui = app.App()
                ui.withdraw()
                self.assertTrue(ui.conversation.messages)
                self.assertEqual(ui.chat_ctf_target, 'host3.dreamhack.games:12345')
                ui._composer_set('멈추지 말고 이어서 해')
                ui.submit()
                until = time.monotonic() + 5
                while ui.busy and time.monotonic() < until:
                    ui.update()
                    time.sleep(.02)
                self.assertFalse(ui.busy)
                self.assertEqual(ui.status.get(), '추가 확인 필요')
                self.assertIn(('ctf', 'host3.dreamhack.games:12345',
                               '멈추지 말고 이어서 해', 'old-observation'), calls)
                self.assertIn(('ctf_unlimited', True), calls)
                self.assertIn(('retarget', False), calls)
                ui._composer_set('/계속 host3.dreamhack.games:23078 이전 메뉴를 참고해 이어서 풀어줘')
                ui.submit()
                until = time.monotonic() + 5
                while ui.busy and time.monotonic() < until:
                    ui.update()
                    time.sleep(.02)
                self.assertFalse(ui.busy)
                self.assertIn(('ctf', 'host3.dreamhack.games:23078',
                               'host3.dreamhack.games:23078 이전 메뉴를 참고해 이어서 풀어줘',
                               'old-observation'), calls)
                self.assertIn(('retarget', True), calls)
                external = root / 'runs' / 'external'
                external.mkdir()
                (external / 'dreamhack-session.json').write_text(json.dumps({
                    'schema': 'ctf-session/v1', 'session_id': 'external-session',
                    'target_kind': 'dreamhack', 'target_ip': 'host6.dreamhack.games:45678',
                    'problem': '새 실습 문제', 'pending': None, 'history': [],
                }), encoding='utf-8')
                (external / 'result.json').write_text(json.dumps({
                    'status': 'paused', 'reason': '외부 창 실행 완료',
                }), encoding='utf-8')
                ui.ctf_context.bind(external)
                app.ChatHistory(root / 'conversation.json').add_turn('외부 실행', '기록됨')
                ui._refresh_conversation()
                self.assertEqual(ui.chat_ctf_target, 'host6.dreamhack.games:45678')
                FakeTransport.fail_probe = True
                ui._composer_set('host4.dreamhack.games:23456 새 문제 시작해')
                ui.submit()
                until = time.monotonic() + 5
                while ui.busy and time.monotonic() < until:
                    ui.update()
                    time.sleep(.02)
                self.assertFalse(ui.busy)
                self.assertEqual(ui.status.get(), '오류')
                self.assertIsNone(ui.ctf_context.folder)
                self.assertIsNone(ui.last_ctf_folder)
                self.assertEqual(ui.chat_ctf_target, '')
                self.assertFalse(any(row for row in calls if isinstance(row, tuple)
                                     and row[0] == 'ctf' and row[1] == 'host4.dreamhack.games:23456'))
                ui.close()
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    try:
                        ui.update()
                        if not ui.winfo_exists():
                            break
                    except app.tk.TclError:
                        break
                    time.sleep(.02)


if __name__ == '__main__':
    unittest.main()
