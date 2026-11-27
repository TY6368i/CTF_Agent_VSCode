"""Continue a text deliverable in the same CLI conversation."""

from contextlib import contextmanager
from uuid import uuid4

from .budget import BudgetExpired, RunBudget
from .chat_reply import answer_goal_turn


CONTINUE_MESSAGE = '[자동 이어쓰기] 앞 답변에서 이어서 현재 대화 목표를 진행해 줘.'


@contextmanager
def remember_cancelled_chat(store, message):
    """Keep an interrupted ordinary text question available to the resume button.

    The caller holds the shared transcript lock. Execution jobs use their own journals.
    """
    try:
        yield
    except (InterruptedError, KeyboardInterrupt, BudgetExpired):
        if store.snapshot()['status'] in ('idle', 'completed'):
            store.configure(message)
            store.begin_turn(message)
            store.pause()
        raise


def recover_saved_goal(store, history):
    """Called under the transcript lock before retrying an interrupted turn."""
    state = store.snapshot()
    rows = history.messages
    if (not state['pending_revision'] or state['pending_revision'] != history.saved_revision
            or len(rows) < 2 or rows[-2]['text'] != state['pending_message']):
        return False
    store.settle_saved_turn(rows[-2]['text'], history.saved_revision, completed=history.saved_goal_met)
    return True


def run_goal_dialog(store, history, planner, message, folder, stop_event, *,
                    max_seconds=1200, prepare=None, on_reply=None, expected_goal=None):
    """Persist each accepted reply. No command, SSH or web routing in this path."""
    with history.turn_lock():
        if history.load_error:
            raise ValueError(history.load_error)
        state = store.snapshot()
        if state['status'] != 'active' or expected_goal is not None and state['goal'] != expected_goal:
            raise ValueError('대화 목표가 변경됐습니다. 현재 목표를 확인하세요.')
        if recover_saved_goal(store, history):
            if message == state['pending_message'] or history.saved_goal_met:
                return {'status': 'answered', 'reason': '직전 답변이 이미 대화에 저장되어 있습니다.'}
            state = store.snapshot()
        # A stopped CLI may have written an unseen turn to its native thread.
        # Bootstrap from committed messages on this explicit retry.
        thread = None if state['pending_message'] else history.thread_id
        context, images = {}, ()
        seen = set()
        first = True
        try:
            while True:
                state = store.snapshot()
                if state['status'] == 'expired':
                    raise BudgetExpired('설정한 대화 시간이 끝났습니다.')
                if state['status'] != 'active':
                    raise InterruptedError('대화가 일시정지됐습니다.')
                remaining = state['remaining_seconds']
                seconds = min(max_seconds, remaining) if remaining is not None else max_seconds
                budget = RunBudget(stop_event, seconds, timeout_message='이번 대화 요청의 제한 시간이 끝났습니다.')
                commit = uuid4().hex
                pending = store.begin_turn(message, revision=commit)
                budget.check()
                if first:
                    planner.diagnose(folder / 'diagnostics', budget)
                    if prepare:
                        context, images = prepare(budget)
                    first = False
                turn_context = context
                if pending.get('pending_origin'):
                    turn_context = {**context, 'interrupted_user_message': pending['pending_origin']}
                reply, thread, status = answer_goal_turn(
                    message, history.messages, turn_context, planner, folder, budget,
                    goal=state['goal'], thread_id=thread, images=images)
                budget.check()
                checkpoint = store.snapshot()
                if checkpoint['status'] == 'expired':
                    raise BudgetExpired('설정한 대화 시간이 끝났습니다.')
                if checkpoint['status'] != 'active' or checkpoint['pending_revision'] != commit:
                    raise InterruptedError('대화가 변경되어 이전 요청의 답변을 저장하지 않았습니다.')
                history.add_turn(message, reply, thread_id=thread, revision=commit, goal_met=status == 'goal_met')
                store.finish_turn(completed=status == 'goal_met')
                if on_reply:
                    on_reply(reply)
                if status == 'goal_met':
                    return {'status': 'completed', 'reason': '대화 목표에 대한 답변을 마쳤습니다.'}
                if status == 'needs_input':
                    return {'status': 'answered', 'reason': '답변을 입력하면 같은 목표에서 이어갑니다.'}
                normalized = ' '.join(reply.split())
                if normalized in seen:
                    store.pause()
                    return {'status': 'paused', 'reason': '같은 답변이 반복되어 대화를 일시정지했습니다.'}
                seen.add(normalized)
                message = CONTINUE_MESSAGE
        except BaseException:
            # Includes Ctrl+C in the console. Leave the unsaved message for an explicit retry.
            store.pause()
            raise
