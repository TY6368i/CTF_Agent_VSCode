"""A started conversation goal uses the CTF runner for a user-supplied target."""

import json
import math
import time
import tkinter as tk
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class CtfDialogRoutingTests(unittest.TestCase):
    def _wait(self, ui):
        deadline = time.monotonic() + 5
        while ui.busy and time.monotonic() < deadline:
            ui.update()
            time.sleep(.02)
        ui.update()
        self.assertFalse(ui.busy)

    def _close(self, ui):
        ui.close()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                ui.update()
                if not ui.winfo_exists():
                    break
            except tk.TclError:
                break
            time.sleep(.02)

    def test_goal_mode_runs_ctf_and_followup_uses_previous_output(self):
        import app

        with TemporaryDirectory() as tmp:
            calls = []

            class FakeAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    self.target, self.problem, self.folder = target, problem, Path(folder)
                    calls.append((target, problem, kwargs['previous'],
                                  kwargs['allow_target_change'], math.isinf(budget.remaining())))

                def run(self):
                    (self.folder / 'dreamhack-session.json').write_text(json.dumps({
                        'schema': 'ctf-session/v1', 'session_id': self.folder.name,
                        'target_kind': 'dreamhack', 'target_ip': self.target,
                        'problem': self.problem, 'pending': None,
                        'history': [{'id': 'observed-1', 'result': {'output': 'candidate'}}],
                    }), encoding='utf-8')
                    return {'status': 'completed', 'reason': '출력에서 후보 확인',
                            'answer_candidate': 'DH{candidate}', 'evidence': ['observed-1'],
                            'platform_verified': False}

            with (patch.object(app, 'DATA', Path(tmp)),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport') as ssh,
                  patch.object(app, 'CtfAgent', FakeAgent),
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[]),
                  patch.object(app, 'run_goal_dialog') as text_dialog):
                ssh.return_value.probe.return_value = {'user': 'kali', 'home': '/', 'system': 'Linux'}
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                try:
                    ui._composer_set('host3.dreamhack.games:17677 MTaquitous flag 찾기')
                    ui._start_dialog_goal('goal', None)
                    self._wait(ui)
                    self.assertEqual(calls[0][:2], ('host3.dreamhack.games:17677',
                                                     'host3.dreamhack.games:17677 MTaquitous flag 찾기'))
                    self.assertIsNone(calls[0][2])
                    self.assertTrue(calls[0][4])
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'active')
                    self.assertEqual(ui.status.get(), '후보 확인 · 채점 대기')
                    ui._composer_set('이전 출력을 참고해 더 확인해 줘')
                    ui.submit()
                    self._wait(ui)
                    self.assertEqual(calls[1][2]['history'][0]['id'], 'observed-1')
                    self.assertFalse(calls[1][3])
                    text_dialog.assert_not_called()
                finally:
                    self._close(ui)

    def test_timed_goal_limits_ctf_and_stop_preserves_pending(self):
        import app

        with TemporaryDirectory() as tmp:
            captured = []

            class FakeAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    captured.append((settings['ctf_max_seconds'], budget.remaining()))

                def run(self):
                    raise InterruptedError('사용자가 중지했습니다.')

            with (patch.object(app, 'DATA', Path(tmp)),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'SSHTransport') as ssh,
                  patch.object(app, 'CtfAgent', FakeAgent),
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[])):
                ssh.return_value.probe.return_value = {'user': 'kali', 'home': '/', 'system': 'Linux'}
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                try:
                    message = 'host3.dreamhack.games:17677 MTaquitous 분석'
                    ui._composer_set(message)
                    ui._start_dialog_goal('timed', 1)
                    self._wait(ui)
                    self.assertTrue(captured)
                    self.assertLessEqual(captured[0][0], 60)
                    self.assertLessEqual(captured[0][1], 60)
                    state = ui.dialog_goal.snapshot()
                    self.assertEqual(state['status'], 'paused')
                    self.assertEqual(state['pending_message'], message)
                finally:
                    self._close(ui)

    def test_goal_with_selected_material_uses_folder_agent_without_network_target(self):
        import app

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            material = root / 'challenge'
            material.mkdir()
            (material / 'README.txt').write_text('local sample', encoding='utf-8')
            captured = []

            class FakeFolderAgent:
                def __init__(self, selection, planner, connect_kali, budget,
                             folder, settings, log, **kwargs):
                    captured.append((selection, math.isinf(budget.remaining())))

                def run(self, goal):
                    return {'status': 'completed', 'reason': '자료 분석 완료', 'evidence': ['read-1']}

            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'FolderAgent', FakeFolderAgent),
                  patch.object(app, 'CtfAgent') as ctf,
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[]),
                  patch.object(app, 'run_goal_dialog') as text_dialog):
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                try:
                    ui.selected_folder = str(material)
                    ui._composer_set('선택한 파일의 구조를 분석해 줘')
                    ui._start_dialog_goal('goal', None)
                    self._wait(ui)
                    self.assertEqual(captured, [(str(material), True)])
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'completed')
                    ctf.assert_not_called()
                    text_dialog.assert_not_called()
                finally:
                    self._close(ui)

    def test_dashboard_goal_actions_reach_desktop_controller(self):
        import app

        with TemporaryDirectory() as tmp:
            with (patch.object(app, 'DATA', Path(tmp)),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app, 'run_goal_dialog', return_value={
                      'status': 'answered', 'reason': '모의 대화'}),
                  patch.object(app, 'DashboardRecorder')):
                ui = app.App()
                ui.withdraw()
                try:
                    ui.dashboard_controls.put(('dialog_start', {
                        'goal': '발표 초안 정리', 'mode': 'timed', 'minutes': 2}))
                    ui.poll()
                    self._wait(ui)
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'active')
                    ui.dashboard_controls.put(('dialog_pause', {
                        'goal': '', 'mode': None, 'minutes': None}))
                    ui.poll()
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'paused')
                    ui.dashboard_controls.put(('dialog_resume', {
                        'goal': '제목도 추가해 줘', 'mode': None, 'minutes': None}))
                    ui.poll()
                    self._wait(ui)
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'active')
                    ui.dashboard_controls.put(('dialog_end', {
                        'goal': '', 'mode': None, 'minutes': None}))
                    ui.poll()
                    self.assertEqual(ui.dialog_goal.snapshot()['status'], 'idle')
                finally:
                    self._close(ui)

    def test_natural_continue_with_new_instance_keeps_previous_observations(self):
        import app

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            prior = root / 'runs' / 'prior'
            prior.mkdir(parents=True)
            (prior / 'dreamhack-session.json').write_text(json.dumps({
                'schema': 'ctf-session/v1', 'session_id': 'prior',
                'target_kind': 'dreamhack', 'target_ip': 'host3.dreamhack.games:17677',
                'problem': 'MTaquitous', 'pending': None,
                'history': [{'id': 'old-observation',
                             'result': {'output': 'Index?'}}],
            }), encoding='utf-8')
            (prior / 'result.json').write_text(json.dumps({
                'status': 'paused', 'reason': '이전 관찰'}), encoding='utf-8')
            calls = []

            class FakeAgent:
                def __init__(self, target, problem, planner, settings, budget,
                             folder, log, **kwargs):
                    calls.append((target, kwargs['previous']['history'][0]['id'],
                                  kwargs['allow_target_change']))

                def run(self):
                    return {'status': 'needs_user', 'reason': '모의 실행'}

            with (patch.object(app, 'DATA', root),
                  patch.object(app.App, '_start_dashboard'),
                  patch.object(app.CodexPlanner, 'diagnose', return_value={'version': 'fake'}),
                  patch.object(app, 'classify_followup', return_value='continue_ctf'),
                  patch.object(app, 'SSHTransport') as ssh,
                  patch.object(app, 'CtfAgent', FakeAgent),
                  patch.object(app, 'DashboardRecorder') as dashboard,
                  patch.object(app, 'discover_apps', return_value=[])):
                ssh.return_value.probe.return_value = {'user': 'kali', 'home': '/', 'system': 'Linux'}
                dashboard.return_value.knowledge.return_value = []
                ui = app.App()
                ui.withdraw()
                try:
                    ui.ctf_context.bind(prior)
                    ui.last_ctf_folder = prior
                    ui._set_chat_target('host3.dreamhack.games:17677')
                    ui._composer_set('이어서 해. 새 주소는 host3.dreamhack.games:23078 이야')
                    ui.submit()
                    self._wait(ui)
                    self.assertEqual(calls, [('host3.dreamhack.games:23078',
                                              'old-observation', True)])
                finally:
                    self._close(ui)


if __name__ == '__main__':
    unittest.main()
