import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock

from desktop_agent.chat_reply import answer_chat, answer_chat_turn, answer_goal_turn


THREAD = '0258e982-3384-4151-8e26-fde17d21be42'


def echo_answer(prompt, schema, folder, stop, *, images, thread_id):
    fields = schema['properties']
    return {'session_id': fields['session_id']['enum'][0],
            'request_id': fields['request_id']['enum'][0],
            'answer': '첫째 줄\n둘째 줄'}, thread_id or THREAD


class ChatReplyTests(unittest.TestCase):
    def test_followup_carries_bounded_history_and_safe_summary_in_one_request(self):
        planner = Mock()
        planner.request_chat.side_effect = echo_answer
        summary = {'status': 'paused', 'attachments': [{'name': 'notes.txt', 'excerpt': '문서'}]}
        history = [{'role': 'user', 'text': 'A' * 4000} for _ in range(36)]
        history.extend([{'role': 'system', 'text': 'unexpected'},
                        {'role': 'assistant', 'text': '사용자가 선택한 색은 청록색입니다.'}])
        with tempfile.TemporaryDirectory() as tmp:
            answer = answer_chat('그 색이 뭐였지?', history, summary, planner, tmp, Event())
            planner.request_chat.assert_called_once()
            prompt, schema, request_dir, _ = planner.request_chat.call_args.args
            payload = json.loads(prompt[prompt.index('\n{'):])
            self.assertEqual(payload['message'], '그 색이 뭐였지?')
            self.assertEqual(payload['previous_messages'][-1], history[-1])
            self.assertLessEqual(sum(len(r['text']) for r in payload['previous_messages']), 24000)
            self.assertNotIn('unexpected', prompt)
            self.assertEqual(payload['run_summary'], summary)
            self.assertEqual(request_dir, Path(tmp) / payload['request_id'])
            self.assertTrue(request_dir.is_dir())
            self.assertFalse(schema['additionalProperties'])
            self.assertIsNone(planner.request_chat.call_args.kwargs['thread_id'])
            self.assertEqual(answer, '첫째 줄\n둘째 줄')
            answer_chat('응', [], {}, planner, tmp, Event())
            self.assertNotEqual(planner.request_chat.call_args.args[2], request_dir)

    def test_resumed_turn_sends_only_new_message_and_uses_explicit_id(self):
        planner = Mock()
        planner.request_chat.side_effect = echo_answer
        with tempfile.TemporaryDirectory() as tmp:
            _, returned = answer_chat_turn('그 이름이 뭐였지?',
                [{'role': 'user', 'text': 'do not copy this old message'}], {},
                planner, tmp, Event(), thread_id=THREAD)
        prompt = planner.request_chat.call_args.args[0]
        self.assertEqual(returned, THREAD)
        self.assertEqual(planner.request_chat.call_args.kwargs['thread_id'], THREAD)
        self.assertNotIn('previous_messages', prompt)
        self.assertNotIn('do not copy this old message', prompt)

    def test_stale_ids_extra_fields_and_bad_text_never_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            for change in ({'session_id': 'stale'}, {'request_id': 'stale'},
                           {'command': 'extra field'}, {'answer': '   '}, {'answer': 'A' * 8001}):
                with self.subTest(change=next(iter(change))):
                    planner = Mock()
                    planner.request_chat.side_effect = lambda *a, **kw: (
                        {**echo_answer(*a, **kw)[0], **change}, THREAD)
                    with self.assertRaises(ValueError):
                        answer_chat('다시 설명해 줘.', [], {}, planner, tmp, Event())
                    planner.request_chat.assert_called_once()

    def test_cancelled_response_is_not_returned(self):
        stop = Event()
        planner = Mock()

        def cancelled(*args, **kwargs):
            stop.set()
            return echo_answer(*args, **kwargs)

        planner.request_chat.side_effect = cancelled
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InterruptedError):
                answer_chat('무슨 뜻이야?', [], {}, planner, tmp, stop)
            with self.assertRaises(InterruptedError):
                answer_chat('다시', [], {}, planner, tmp, stop)
        planner.request_chat.assert_called_once()

    def test_goal_turn_uses_same_native_thread_and_checks_text_only_status(self):
        planner = Mock()
        goal = '동네 도서관을 소개하는 두 문단을 작성해 줘'
        statuses = iter(['active', 'needs_input', 'goal_met', 'execute'])

        def reply(*args, **kwargs):
            value, thread = echo_answer(*args, **kwargs)
            return {**value, 'status': next(statuses)}, thread

        planner.request_chat.side_effect = reply
        with tempfile.TemporaryDirectory() as tmp:
            thread = None
            for expected in ('active', 'needs_input', 'goal_met'):
                _, thread, status = answer_goal_turn('두 문단으로 써 줘', [], {}, planner, tmp,
                                                     Event(), goal=goal, thread_id=thread)
                self.assertEqual((status, thread), (expected, THREAD))
            with self.assertRaisesRegex(ValueError, '목표 상태'):
                answer_goal_turn('다음', [], {}, planner, tmp, Event(), goal=goal, thread_id=thread)
        calls = planner.request_chat.call_args_list
        self.assertEqual([c.kwargs['thread_id'] for c in calls], [None, THREAD, THREAD, THREAD])
        for args, _ in calls:
            context = json.loads(args[0][args[0].index('\n{'):])
            self.assertEqual(context['goal'], goal)
            self.assertEqual(set(args[1]['properties']), {'session_id', 'request_id', 'answer', 'status'})
            self.assertFalse(args[1]['additionalProperties'])

    def test_interrupted_goal_retries_in_fresh_thread_from_committed_transcript(self):
        stop = Event()
        planner = Mock()
        history = [{'role': 'user', 'text': '보라색 책 표지를 선택할게'},
                   {'role': 'assistant', 'text': '보라색을 반영했습니다.'}]
        goal = '책 소개문을 작성해 줘'

        def stop_before_commit(*args, **kwargs):
            stop.set()
            value, thread = echo_answer(*args, **kwargs)
            return {**value, 'answer': '저장되지 않은 답변', 'status': 'goal_met'}, thread

        planner.request_chat.side_effect = stop_before_commit
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InterruptedError):
                answer_goal_turn('그 색을 활용해 줘', history, {}, planner, tmp, stop,
                                 goal=goal, thread_id=THREAD)
            planner.request_chat.side_effect = lambda *a, **kw: (
                {**echo_answer(*a, **kw)[0], 'status': 'goal_met'}, THREAD)
            answer_goal_turn('그 색을 활용해 줘', history, {}, planner, tmp, Event(), goal=goal)
        original, retry = planner.request_chat.call_args_list
        self.assertIsNone(retry.kwargs['thread_id'])
        self.assertNotEqual(original.args[2], retry.args[2])
        payload = json.loads(retry.args[0][retry.args[0].index('\n{'):])
        self.assertEqual(payload['previous_messages'], history)
        self.assertNotIn('저장되지 않은 답변', retry.args[0])
