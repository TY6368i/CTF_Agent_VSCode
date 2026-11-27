import unittest
from unittest.mock import patch
from fastapi import HTTPException, Response
from dashboard import app as dashboard


class DreamhackControlTests(unittest.TestCase):
    def test_explicit_dreamhack_goal_starts_without_folder(self):
        previous_handler = dashboard.control_handler
        previous_folder = dashboard.control_state['selected_folder']
        previous_target = dashboard.control_state['ctf_target']
        calls = []
        try:
            dashboard.control_handler = lambda action, goal: calls.append((action, goal))
            dashboard.control_state['selected_folder'] = ''
            dashboard.control_state['ctf_target'] = ''
            goal = '/드림핵 host3.dreamhack.games:11872 MTaquitous flag 파일 읽기'
            response = dashboard.control(
                dashboard.ControlRequest(action='start', goal=goal),
                x_ctf_token=dashboard.CONTROL_TOKEN)
            self.assertTrue(response['queued'])
            self.assertEqual(calls, [('start', goal)])
            question = '왜 멈췄어?'
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='start', goal=question),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            self.assertEqual(calls[-1], ('start', question))
            with self.assertRaises(HTTPException) as exc:
                dashboard.control(
                    dashboard.ControlRequest(action='start', goal='  '),
                    x_ctf_token=dashboard.CONTROL_TOKEN)
            self.assertEqual(exc.exception.status_code, 422)
        finally:
            dashboard.control_handler = previous_handler
            dashboard.control_state['selected_folder'] = previous_folder
            dashboard.control_state['ctf_target'] = previous_target

    def test_natural_target_and_chat_followup_work_without_folder(self):
        previous_handler = dashboard.control_handler
        previous_state = dict(dashboard.control_state)
        calls = []
        try:
            dashboard.control_handler = lambda action, goal: calls.append((action, goal))
            dashboard.control_state.update(selected_folder='', ctf_target='')
            goal = 'MTaquitous flag를 찾아줘 host9.dreamhack.games:31567'
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='start', goal=goal),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            dashboard.control_state['ctf_target'] = 'host9.dreamhack.games:31567'
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='start', goal='앞선 메뉴의 다음 단계를 확인해 줘'),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            self.assertEqual(len(calls), 2)
            # Desktop routes a conversational reference to an earlier host.
            question = 'host9.dreamhack.games 포트가 무슨 의미였지?'
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='start', goal=question),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='select_file'),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            self.assertEqual(calls[-1], ('select_file', ''))
            self.assertTrue(dashboard.control(
                dashboard.ControlRequest(action='select_image'),
                x_ctf_token=dashboard.CONTROL_TOKEN)['queued'])
            self.assertEqual(calls[-1], ('select_image', ''))
        finally:
            dashboard.control_handler = previous_handler
            dashboard.control_state.clear()
            dashboard.control_state.update(previous_state)

    def test_conversation_history_requires_the_control_token(self):
        messages = [{'role': 'user', 'text': '이전 답을 요약해 줘'},
                    {'role': 'assistant', 'text': '기록에 남은 답입니다.'}]
        with patch.dict(dashboard.control_state, chat_messages=messages):
            for token in ['', 'incorrect']:
                self.assertNotIn('chat_messages', dashboard.get_control_state(Response(), token))
            reply = Response()
            state = dashboard.get_control_state(reply, dashboard.CONTROL_TOKEN)
            self.assertEqual(state['chat_messages'], messages)
            self.assertEqual(reply.headers['Cache-Control'], 'no-store')
