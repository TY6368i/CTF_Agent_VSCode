import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock

from desktop_agent.chat_intent import classify_followup


class FollowupIntentTests(unittest.TestCase):
    def test_current_message_only_and_bounded_response(self):
        planner = Mock()

        def answer(prompt, schema, folder, stop, *, text_only):
            self.assertTrue(text_only)
            self.assertTrue(folder.is_dir())
            self.assertFalse(schema['additionalProperties'])
            request = json.loads(prompt[prompt.index('\n{'):])
            self.assertEqual(request['message'], '멈추지 말고 이어서 해')
            self.assertEqual(set(request), {'session_id', 'request_id', 'message'})
            return {'session_id': request['session_id'],
                    'request_id': request['request_id'], 'intent': 'continue_ctf'}

        planner.request_json.side_effect = answer
        with TemporaryDirectory() as tmp:
            self.assertEqual(classify_followup('멈추지 말고 이어서 해', planner,
                                               Path(tmp), Event()), 'continue_ctf')
        planner.request_json.assert_called_once()

    def test_stale_id_extra_field_and_invalid_intent_rejected(self):
        with TemporaryDirectory() as tmp:
            for change in ({'session_id': 'stale'}, {'request_id': 'stale'},
                           {'intent': 'other'}, {'target': 'invented'}):
                planner = Mock()

                def answer(prompt, schema, folder, stop, *, text_only):
                    request = json.loads(prompt[prompt.index('\n{'):])
                    return {'session_id': request['session_id'],
                            'request_id': request['request_id'], 'intent': 'chat', **change}

                planner.request_json.side_effect = answer
                with self.subTest(change=change), self.assertRaises(ValueError):
                    classify_followup('왜 멈췄어?', planner, Path(tmp), Event())

    def test_classifier_is_instructed_to_route_explicit_new_target_action(self):
        planner = Mock()

        def answer(prompt, schema, folder, stop, *, text_only):
            self.assertIn('새 host3.dreamhack.games:12345 문제 풀어줘', prompt)
            request = json.loads(prompt[prompt.index('\n{'):])
            return {'session_id': request['session_id'],
                    'request_id': request['request_id'], 'intent': 'continue_ctf'}

        planner.request_json.side_effect = answer
        with TemporaryDirectory() as tmp:
            self.assertEqual(classify_followup('새 host3.dreamhack.games:12345 문제 풀어줘',
                                               planner, tmp, Event()), 'continue_ctf')

    def test_cancelled_or_invalid_input_never_calls_model(self):
        planner = Mock()
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                classify_followup('', planner, tmp, Event())
            stop = Event()
            stop.set()
            with self.assertRaises(InterruptedError):
                classify_followup('계속해', planner, tmp, stop)
        planner.request_json.assert_not_called()
