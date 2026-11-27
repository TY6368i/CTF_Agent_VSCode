from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from uuid import uuid4
import json
import io
import math
import sys

import chat_cli


class CliChatTests(TestCase):
    def test_ctf_chat_uses_unlimited_budget_and_dashboard_limit(self):
        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf'), \
                mock.patch.object(chat_cli, 'SSHTransport'), \
                mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            dashboard.return_value.knowledge.return_value = []
            agent.return_value.run.return_value = {'status': 'needs_user', 'reason': '모의 결과'}
            goal = 'host3.dreamhack.games:11111 문제 분석해 줘'
            self.assertEqual(chat_cli.main(root=root,
                read=mock.Mock(side_effect=[goal, '/종료']), write=lambda _: None), 0)
            self.assertTrue(math.isinf(agent.call_args.args[4].remaining()))
            self.assertEqual(dashboard.call_args.args[3], 0)

    @staticmethod
    def completed_mock_ctf(agent, status='needs_user', reason='현재 인스턴스 응답을 확인해 주세요.'):
        call = agent.call_args
        folder = call.args[5]
        kind = call.kwargs['target_kind']
        state = {
            'schema': 'ctf-session/v1', 'session_id': str(uuid4()),
            'target_kind': kind, 'target_ip': call.args[0], 'problem': call.args[1],
            'previous': call.kwargs['previous'], 'history': [], 'pending': None,
        }
        name = 'dreamhack-session.json' if kind == 'dreamhack' else 'ctf-session.json'
        (folder / name).write_text(json.dumps(state), encoding='utf-8')
        return {'status': status, 'reason': reason}

    @staticmethod
    def prior_ctf(root, pending=None):
        folder = root / 'runs' / 'older'
        folder.mkdir(parents=True)
        session = {
            'schema': 'ctf-session/v1', 'session_id': str(uuid4()),
            'target_kind': 'tryhackme', 'target_ip': '10.10.12.34',
            'problem': 'user flag 값을 찾기', 'previous': None,
            'history': [], 'pending': pending,
        }
        (folder / 'ctf-session.json').write_text(json.dumps(session), encoding='utf-8')
        (folder / 'result.json').write_text(
            json.dumps({'status': 'paused', 'reason': '단계 상한'}), encoding='utf-8')
        return folder

    def test_followup_resume_reopen_and_start_fresh(self):
        with TemporaryDirectory() as tmp, mock.patch.object(chat_cli, 'CodexPlanner') as planner:
            root = Path(tmp)
            turns = []
            output = []

            def answer(message, previous, summary, planner, folder, budget, *, thread_id):
                turns.append((message, thread_id, folder, budget, list(previous)))
                return '응답 ' + message, thread_id or str(uuid4())

            with mock.patch.object(chat_cli, 'answer_chat_turn', side_effect=answer):
                self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                    side_effect=['첫 질문', '두 번째', EOFError()]), write=output.append), 0)
                self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                    side_effect=['그 다음은?', '/새대화', '처음 질문', '/종료']), write=output.append), 0)
            self.assertIsNone(turns[0][1])
            prior_id = turns[1][1]
            self.assertIsNotNone(prior_id)
            self.assertEqual(turns[2][1], prior_id)
            self.assertEqual(turns[2][4][-1]['text'], '응답 두 번째')
            self.assertIsNone(turns[3][1])
            self.assertEqual(turns[3][4], [])
            self.assertEqual(len({t[2] for t in turns}), 4)
            self.assertEqual(len({id(t[3]) for t in turns}), 4)
            self.assertEqual(planner.return_value.diagnose.call_count, 2)
            self.assertTrue((root / 'conversation.json').is_file())

    def test_failed_turn_is_displayed_once_and_ctrl_c_exits(self):
        with TemporaryDirectory() as tmp, mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'answer_chat_turn', side_effect=RuntimeError('실패')) as answer:
            root = Path(tmp)
            output = []
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=['안녕', KeyboardInterrupt()]), write=output.append), 0)
            answer.assert_called_once()
            self.assertTrue(any('실패' in line for line in output))
            self.assertFalse((root / 'conversation.json').exists())

    def test_goal_chat_can_share_target_text_without_execution(self):
        from desktop_agent.chat_history import ChatHistory
        from desktop_agent.dialog_goal import DialogGoal

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = []
            output = []
            thread = str(uuid4())

            def answer(message, rows, summary, planner, folder, stop, *, goal, thread_id, images):
                calls.append((message, goal, thread_id))
                if len(calls) == 1:
                    return '어떤 표현으로 할까요?', thread, 'needs_input'
                return '짧은 용어 설명', thread, 'goal_met'

            with (mock.patch.object(chat_cli, 'CodexPlanner'),
                  mock.patch('desktop_agent.dialog_goal_runner.answer_goal_turn', side_effect=answer),
                  mock.patch.object(chat_cli, 'classify_followup') as classify,
                  mock.patch.object(chat_cli, 'SSHTransport') as transport,
                  mock.patch.object(chat_cli, 'CtfAgent') as agent):
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/시간 2 용어 설명 작성', '/종료']),
                              write=output.append)
                self.assertEqual(DialogGoal(root).snapshot()['mode'], 'timed')
                chat_cli.main(root=root, read=mock.Mock(side_effect=[
                    '/계속 host3.dreamhack.games:12345를 예시로 써 줘', '/종료']), write=output.append)
                self.assertEqual(DialogGoal(root).snapshot()['status'], 'completed')
                self.assertEqual(calls[1], ('host3.dreamhack.games:12345를 예시로 써 줘', '용어 설명 작성', thread))
                self.assertEqual(len(ChatHistory(root / 'conversation.json').messages), 4)
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/새대화', '/종료']), write=output.append)
                self.assertEqual(DialogGoal(root).snapshot()['status'], 'idle')
                self.assertEqual(ChatHistory(root / 'conversation.json').messages, [])
                classify.assert_not_called()
                transport.assert_not_called()
                agent.assert_not_called()

    def test_goal_ctrl_c_reopens_without_replaying_before_explicit_resume(self):
        from desktop_agent.dialog_goal import DialogGoal

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            thread = str(uuid4())
            goal = '동네 도서관 안내문 작성'
            with (mock.patch.object(chat_cli, 'CodexPlanner'),
                  mock.patch('desktop_agent.dialog_goal_runner.answer_goal_turn',
                             side_effect=[KeyboardInterrupt(), ('완성된 안내문', thread, 'goal_met')]) as answer,
                  mock.patch.object(chat_cli, 'classify_followup') as classify):
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/목표 ' + goal]), write=lambda _: None)
                saved = DialogGoal(root).snapshot()
                self.assertEqual((saved['status'], saved['pending_message']), ('paused', goal))
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/종료']), write=lambda _: None)
                self.assertEqual(answer.call_count, 1)
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/계속', '/종료']), write=lambda _: None)
                self.assertEqual(answer.call_count, 2)
                self.assertEqual(answer.call_args.args[0], goal)
                self.assertIsNone(answer.call_args.kwargs['thread_id'])
                self.assertEqual(DialogGoal(root).snapshot()['status'], 'completed')
                classify.assert_not_called()

    def test_interrupted_goal_accepts_plain_steering_and_end_preserves_transcript(self):
        from desktop_agent.chat_history import ChatHistory
        from desktop_agent.dialog_goal import DialogGoal

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = '소개하는 글을 작성해 줘'
            steering = '중학생이 읽을 수 있게 이어서 써 줘'
            with (mock.patch.object(chat_cli, 'CodexPlanner'),
                  mock.patch('desktop_agent.dialog_goal_runner.answer_goal_turn', side_effect=[
                      KeyboardInterrupt(), ('학생들을 위한 소개문', str(uuid4()), 'goal_met')]) as answer,
                  mock.patch.object(chat_cli, 'classify_followup') as classify):
                chat_cli.main(root=root, read=mock.Mock(side_effect=['/목표 ' + goal]), write=lambda _: None)
                chat_cli.main(root=root, read=mock.Mock(side_effect=[steering, '/목표종료', '/종료']),
                              write=lambda _: None)
                self.assertEqual(answer.call_count, 2)
                self.assertEqual(answer.call_args.args[0], steering)
                self.assertIsNone(answer.call_args.kwargs['thread_id'])
                self.assertEqual(DialogGoal(root).snapshot()['status'], 'idle')
                transcript = ChatHistory(root / 'conversation.json').messages
                self.assertEqual(transcript[-2]['text'], steering)
                self.assertEqual(transcript[-1]['text'], '학생들을 위한 소개문')
                classify.assert_not_called()

    def test_waiting_timer_pauses_on_exit_and_eof(self):
        from desktop_agent.dialog_goal import DialogGoal

        with TemporaryDirectory() as tmp, mock.patch.object(chat_cli, 'CodexPlanner'):
            root = Path(tmp)
            store = DialogGoal(root)
            for last_input in ('/종료', EOFError()):
                with self.subTest(last_input=last_input):
                    store.configure('책 소개', 'timed', 600)
                    chat_cli.main(root=root, read=mock.Mock(side_effect=[last_input]), write=lambda _: None)
                    self.assertEqual(store.snapshot()['status'], 'paused')
                    self.assertGreater(store.snapshot()['remaining_seconds'], 0)

    def test_console_uses_the_thread_saved_by_another_surface_while_waiting(self):
        from desktop_agent.chat_history import ChatHistory

        with TemporaryDirectory() as tmp, mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'answer_chat_turn') as answer:
            root = Path(tmp)
            shared = ChatHistory(root / 'conversation.json')
            active_id = str(uuid4())
            def send_from_other_window(_prompt):
                shared.add_turn('다른 창의 질문', '다른 창의 답변', thread_id=active_id)
                return '방금 답이 뭐였지?'
            inputs = iter([send_from_other_window, lambda _: '/종료'])
            answer.return_value = ('다른 창의 답변입니다.', active_id)
            self.assertEqual(chat_cli.main(root=root, read=lambda prompt: next(inputs)(prompt),
                                           write=lambda _: None), 0)
            self.assertEqual(answer.call_args.kwargs['thread_id'], active_id)
            self.assertEqual(answer.call_args.args[1][-1]['text'], '다른 창의 답변')

    def test_busy_shared_thread_leaves_failed_input_unsent(self):
        from desktop_agent.chat_history import ChatHistory

        with TemporaryDirectory() as tmp, mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'answer_chat_turn') as answer:
            root = Path(tmp)
            history = ChatHistory(root / 'conversation.json')
            history.add_turn('첫 질문', '답변', thread_id=str(uuid4()))
            output = []
            with history.turn_lock():
                result = chat_cli.main(root=root, read=mock.Mock(side_effect=['재질문', '/종료']),
                                       write=output.append)
            self.assertEqual(result, 0)
            self.assertTrue(any('다른 창' in text for text in output))
            answer.assert_not_called()

    def test_explicit_followup_uses_recorded_target_and_new_journal(self):
        from desktop_agent.chat_history import ChatHistory
        from desktop_agent.ctf_chat_context import CtfChatContext

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            previous_folder = self.prior_ctf(root)
            history = ChatHistory(root / 'conversation.json')
            history.add_turn('첫 질문', '첫 답변', thread_id=str(uuid4()))
            CtfChatContext(root).bind(previous_folder)
            output = []
            with (mock.patch.object(chat_cli, 'CodexPlanner') as planner,
                  mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf') as classify,
                  mock.patch.object(chat_cli, 'SSHTransport') as transport,
                  mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard,
                  mock.patch.object(chat_cli, 'CtfAgent') as agent,
                  mock.patch.object(chat_cli, 'answer_chat_turn') as plain_chat):
                dashboard.return_value.knowledge.return_value = []
                agent.return_value.run.side_effect = lambda: self.completed_mock_ctf(agent)
                actual = chat_cli.main(root=root, read=mock.Mock(side_effect=['멈추지 말고 이어서 해', '/종료']),
                                       write=output.append)
            self.assertEqual(actual, 0)
            classify.assert_called_once()
            self.assertEqual(classify.call_args.args[0], '멈추지 말고 이어서 해')
            self.assertEqual(transport.call_count, 1)
            transport.return_value.probe.assert_called_once()
            self.assertEqual(agent.call_args.args[:2], ('10.10.12.34', '멈추지 말고 이어서 해'))
            self.assertEqual(agent.call_args.kwargs['previous']['target_ip'], '10.10.12.34')
            self.assertEqual(agent.call_args.kwargs['target_kind'], 'tryhackme')
            self.assertNotEqual(agent.call_args.args[5], previous_folder)
            plain_chat.assert_not_called()
            saved = ChatHistory(root / 'conversation.json')
            self.assertIsNone(saved.thread_id)
            self.assertEqual(saved.messages[-2]['text'], '멈추지 말고 이어서 해')
            self.assertIn('현재 인스턴스 응답', saved.messages[-1]['text'])
            child_runs = list((root / 'runs').glob('*/result.json'))
            self.assertEqual(len(child_runs), 2)
            self.assertTrue(any(json.loads(path.read_text(encoding='utf-8'))['status'] == 'needs_user'
                                for path in child_runs))

    def test_explicit_new_dreamhack_port_keeps_prior_observations(self):
        from desktop_agent.ctf_chat_context import CtfChatContext

        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            old = root / 'runs' / 'older'
            old.mkdir(parents=True)
            (old / 'dreamhack-session.json').write_text(json.dumps({
                'schema': 'ctf-session/v1', 'session_id': str(uuid4()),
                'target_kind': 'dreamhack', 'target_ip': 'host3.dreamhack.games:16167',
                'problem': 'MTaquitous', 'pending': None,
                'history': [{'id': 'old-menu', 'action': 'input', 'terminal': 'terminal1',
                             'command': '', 'input': '1',
                             'result': {'status': 'running', 'output': 'Index?'}}],
            }), encoding='utf-8')
            (old / 'result.json').write_text(json.dumps({'status': 'paused',
                                                         'reason': '풀이 미완료'}), encoding='utf-8')
            CtfChatContext(root).bind(old)
            dashboard.return_value.knowledge.return_value = []
            agent.return_value.run.side_effect = lambda: self.completed_mock_ctf(agent)
            message = '/계속 host3.dreamhack.games 23078 이전 문제를 이어 풀어줘'
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=[message, '/종료']), write=lambda _: None), 0)
            self.assertEqual(agent.call_args.args[0], 'host3.dreamhack.games:23078')
            self.assertEqual(agent.call_args.kwargs['target_kind'], 'dreamhack')
            self.assertTrue(agent.call_args.kwargs['allow_target_change'])
            self.assertEqual(agent.call_args.kwargs['previous']['history'][0]['id'], 'old-menu')
            self.assertEqual(CtfChatContext(root).folder, agent.call_args.args[5])
            transport.return_value.probe.assert_called_once()

            transport.return_value.probe.side_effect = RuntimeError('new instance unavailable')
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(side_effect=[
                '/계속 host3.dreamhack.games 23079 새 주소에서 이어 풀어줘', '/종료']),
                write=lambda _: None), 0)
            self.assertEqual(agent.call_count, 1)
            self.assertIsNone(CtfChatContext(root).folder)

    def test_console_write_escapes_unrepresentable_challenge_text(self):
        data = io.BytesIO()
        console = io.TextIOWrapper(data, encoding='cp949', errors='strict')
        with mock.patch.object(sys, 'stdout', console):
            chat_cli._console_write('MTE panic ╎ address')
            console.flush()
        self.assertIn(b'\\u254e', data.getvalue().lower())

    def test_pending_followup_never_probes_or_replays(self):
        from desktop_agent.chat_history import ChatHistory

        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            self.prior_ctf(root, pending={'action': 'input', 'id': 'uncertain'})
            output = []
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=['계속 진행해', '/종료']), write=output.append), 0)
            self.assertTrue(any('결과가 불명확' in text for text in output))
            self.assertEqual(len(list((root / 'runs').iterdir())), 1)
            transport.assert_not_called()
            agent.assert_not_called()
            saved = ChatHistory(root / 'conversation.json')
            self.assertEqual(len(saved.messages), 2)
            self.assertEqual(saved.messages[0]['text'], 'user flag 값을 찾기')

    def test_question_routes_to_native_chat_without_ssh(self):
        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='chat'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent, \
                mock.patch.object(chat_cli, 'answer_chat_turn', return_value=('기록을 요약했습니다.', str(uuid4()))) as answer:
            root = Path(tmp)
            self.prior_ctf(root)
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=['왜 멈췄어?', '/종료']), write=lambda _: None), 0)
            answer.assert_called_once()
            transport.assert_not_called()
            agent.assert_not_called()

    def test_changed_target_starts_fresh_attempt_with_current_user_target(self):
        from desktop_agent.ctf_chat_context import CtfChatContext

        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            self.prior_ctf(root)
            output = []
            dashboard.return_value.knowledge.return_value = []
            agent.return_value.run.side_effect = lambda: self.completed_mock_ctf(
                agent, reason='새 대상 상태 확인 필요')
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(side_effect=[
                'host3.dreamhack.games:11111 에서 이어서 해', '/종료']), write=output.append), 0)
            transport.return_value.probe.assert_called_once()
            self.assertEqual(agent.call_args.args[0], 'host3.dreamhack.games:11111')
            self.assertIsNone(agent.call_args.kwargs['previous'])
            self.assertEqual(agent.call_args.kwargs['target_kind'], 'dreamhack')
            self.assertEqual(CtfChatContext(root).folder, agent.call_args.args[5])

    def test_explicit_new_target_without_prior_run_is_classified_and_started(self):
        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf') as classify, \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            dashboard.return_value.knowledge.return_value = []
            agent.return_value.run.side_effect = lambda: self.completed_mock_ctf(
                agent, reason='현재 인스턴스 준비 필요')
            goal = 'host3.dreamhack.games:11111 MTaquitous 문제를 진행해'
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(side_effect=[goal, '/종료']),
                                           write=lambda _: None), 0)
            classify.assert_called_once()
            self.assertEqual(agent.call_args.args[0], 'host3.dreamhack.games:11111')
            self.assertIsNone(agent.call_args.kwargs['previous'])
            transport.return_value.probe.assert_called_once()

    def test_question_with_address_does_not_start_new_target(self):
        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='chat'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent, \
                mock.patch.object(chat_cli, 'answer_chat_turn', return_value=('주소를 설명했습니다.', str(uuid4()))) as answer:
            root = Path(tmp)
            message = 'host3.dreamhack.games:11111 주소가 무슨 뜻이야?'
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(side_effect=[message, '/종료']),
                                           write=lambda _: None), 0)
            answer.assert_called_once()
            transport.assert_not_called()
            agent.assert_not_called()

    def test_explicit_tryhackme_ip_starts_new_attempt_after_classification(self):
        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf') as classify, \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'DashboardRecorder') as dashboard, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            dashboard.return_value.knowledge.return_value = []
            agent.return_value.run.side_effect = lambda: self.completed_mock_ctf(
                agent, reason='VPN 연결 확인 필요')
            message = '10.10.12.34 이어서 해'
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(side_effect=[message, '/종료']),
                                           write=lambda _: None), 0)
            classify.assert_called_once()
            self.assertEqual(agent.call_args.args[:2], ('10.10.12.34', message))
            self.assertEqual(agent.call_args.kwargs['target_kind'], 'tryhackme')
            self.assertIsNone(agent.call_args.kwargs['previous'])
            transport.return_value.probe.assert_called_once()

    def test_new_chat_after_reopen_does_not_reuse_old_ctf_target(self):
        from desktop_agent.ctf_chat_context import CtfChatContext

        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent, \
                mock.patch.object(chat_cli, 'answer_chat_turn', return_value=('새 대화 응답', str(uuid4()))) as answer, \
                mock.patch.object(chat_cli, 'classify_followup') as classify:
            root = Path(tmp)
            self.prior_ctf(root)
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=['/새대화', '/종료']), write=lambda _: None), 0)
            self.assertIsNone(CtfChatContext(root).folder)
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=['계속 진행해', '/종료']), write=lambda _: None), 0)
            answer.assert_called_once()
            classify.assert_not_called()
            transport.assert_not_called()
            agent.assert_not_called()

    def test_new_target_probe_failure_clears_old_target_binding(self):
        from desktop_agent.ctf_chat_context import CtfChatContext

        with TemporaryDirectory() as tmp, \
                mock.patch.object(chat_cli, 'CodexPlanner'), \
                mock.patch.object(chat_cli, 'classify_followup', return_value='continue_ctf'), \
                mock.patch.object(chat_cli, 'DashboardRecorder'), \
                mock.patch.object(chat_cli, 'SSHTransport') as transport, \
                mock.patch.object(chat_cli, 'CtfAgent') as agent:
            root = Path(tmp)
            old = self.prior_ctf(root)
            context = CtfChatContext(root)
            context.bind(old)
            transport.return_value.probe.side_effect = RuntimeError('SSH unavailable')
            goal = 'host3.dreamhack.games:11111 새 문제를 진행해'
            self.assertEqual(chat_cli.main(root=root, read=mock.Mock(
                side_effect=[goal, '/종료']), write=lambda _: None), 0)
            agent.assert_not_called()
            self.assertIsNone(CtfChatContext(root).folder)
