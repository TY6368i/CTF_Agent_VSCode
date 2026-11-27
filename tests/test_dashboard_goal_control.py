import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response
from pydantic import ValidationError

from dashboard import app as dashboard


class GoalControlTests(unittest.TestCase):
    def setUp(self):
        self.state = {'status': 'idle', 'goal': '비공개 목표', 'pending_message': '중단된 메시지'}
        self.enterContext(patch.dict(dashboard.control_state, goal_dialog=self.state, busy=False))
        self.handler = self.enterContext(patch.object(dashboard, 'control_handler'))
        self.token = dashboard.CONTROL_TOKEN

    def post(self, action, **fields):
        request = dashboard.ControlRequest(action=action, **fields)
        return dashboard.control(request, self.token)

    def test_control_privacy_and_auth_before_queue(self):
        for token in ('', 'invalid', '잘못된 토큰'):
            state = dashboard.get_control_state(Response(), token)
            self.assertNotIn('goal_dialog', state)
            reply = dashboard.ControlRequest(action='dialog_start', goal='목표', mode='goal')
            with self.assertRaises(HTTPException) as error:
                dashboard.control(reply, token)
            self.assertEqual(error.exception.status_code, 403)
        self.handler.assert_not_called()
        self.assertEqual(dashboard.get_control_state(Response(), self.token)['goal_dialog'], self.state)

    def test_transitions_and_steering_before_queued_to_desktop(self):
        self.post('dialog_start', mode='timed', goal='  발표 요약  ', minutes=5)
        self.handler.assert_called_with('dialog_start', {'goal': '발표 요약', 'mode': 'timed', 'minutes': 5})
        self.state['status'] = 'active'
        dashboard.control_state['busy'] = True
        self.post('dialog_pause')
        self.handler.assert_called_with('dialog_pause', {'goal': '', 'mode': None, 'minutes': None})
        dashboard.control_state['busy'] = False
        self.state['status'] = 'paused'
        self.post('dialog_resume', goal='표로 요약해 줘')
        self.handler.assert_called_with('dialog_resume', {'goal': '표로 요약해 줘', 'mode': None, 'minutes': None})
        self.state['status'] = 'expired'
        self.post('dialog_resume', minutes=2)
        self.handler.assert_called_with('dialog_resume', {'goal': '', 'mode': None, 'minutes': 2})
        self.post('dialog_end')
        self.handler.assert_called_with('dialog_end', {'goal': '', 'mode': None, 'minutes': None})

    def test_rejects_invalid_or_busy_transitions(self):
        cases = [
            ('idle', 'dialog_pause', False, {}, 409),
            ('idle', 'dialog_resume', False, {}, 409),
            ('idle', 'dialog_start', True, {'mode': 'goal', 'goal': '채팅'}, 409),
            ('paused', 'dialog_start', False, {'mode': 'goal', 'goal': '채팅'}, 409),
            ('idle', 'dialog_start', False, {'goal': '채팅'}, 422),
            ('idle', 'dialog_start', False, {'mode': 'timed', 'goal': '채팅'}, 422),
            ('idle', 'dialog_start', False, {'mode': 'goal', 'minutes': 3, 'goal': '채팅'}, 422),
            ('expired', 'dialog_resume', False, {}, 422),
            ('active', 'dialog_resume', False, {'minutes': 5}, 422),
            ('active', 'dialog_end', True, {}, 409),
        ]
        for status, action, busy, payload, code in cases:
            with self.subTest(status=status, action=action, busy=busy, payload=payload):
                self.state['status'] = status
                dashboard.control_state['busy'] = busy
                with self.assertRaises(HTTPException) as error:
                    self.post(action, **payload)
                self.assertEqual(error.exception.status_code, code)
        self.handler.assert_not_called()
        for minutes in (0, 21, True):
            with self.subTest(minutes=minutes), self.assertRaises(ValidationError):
                dashboard.ControlRequest(action='dialog_start', mode='timed', goal='요약', minutes=minutes)
