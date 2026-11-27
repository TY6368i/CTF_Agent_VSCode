"""Interactive text chat using the project's authenticated Codex CLI."""

from pathlib import Path
import re
import sqlite3
import sys
from threading import Event

from desktop_agent.budget import BudgetExpired, RunBudget
from desktop_agent.chat_context import legacy_chat_turn, open_conversation
from desktop_agent.chat_history import ChatConflictError
from desktop_agent.ctf_chat_context import CtfChatContext
from desktop_agent.chat_intent import classify_followup
from desktop_agent.chat_reply import answer_chat_turn
from desktop_agent.codex_planner import CodexPlanner, CyberAccessRestricted
from desktop_agent.ctf_agent import CtfAgent, ctf_target_ip, load_previous_session
from desktop_agent.dashboard_bridge import DashboardRecorder, infer_category
from desktop_agent.dialog_goal import DialogGoal
from desktop_agent.dialog_goal_runner import recover_saved_goal, run_goal_dialog, remember_cancelled_chat
from desktop_agent.ctf_intent import natural_ctf_target
from desktop_agent.protocol import new_id, write_json
from desktop_agent.settings import data_dir, load_settings
from desktop_agent.ssh_transport import SSHTransport


_TRYHACKME_IP = re.compile(r'(?<![\w.])10(?:\.\d{1,3}){3}(?![\w.])')


def _console_write(value):
    """Keep a challenge's Unicode output from aborting a CP949 console run."""
    try:
        print(value)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        escaped = str(value).encode(encoding, errors='backslashreplace').decode(encoding)
        print(escaped)


def _continue_ctf(message, root, settings, budget, write, context):
    """Run one journaled attempt against the current explicit or recorded target."""
    followup = message.startswith('/계속 ')
    problem = message[len('/계속 '):].strip() if followup else message
    if not problem:
        raise ValueError('이어갈 요청 내용을 입력하세요.')
    stated_target = natural_ctf_target(problem)
    if stated_target is None:
        ips = set(_TRYHACKME_IP.findall(problem))
        if ips:
            if len(ips) != 1:
                raise ValueError('TryHackMe 실습 대상 IP를 하나만 입력하세요.')
            stated_target = 'tryhackme', ctf_target_ip(ips.pop()), problem
    if followup:
        previous = load_previous_session(context.folder)
        kind = previous['target_kind']
        if stated_target and stated_target[0] != kind:
            raise ValueError('이전 작업과 다른 CTF 유형입니다. 새 작업을 시작하세요.')
        target = stated_target[1] if stated_target else previous['target_ip']
        retarget = target != previous['target_ip']
        if retarget:
            context.clear()
    elif stated_target:
        kind, target, problem = stated_target
        previous = None
        retarget = False
        context.clear()
    else:
        previous = load_previous_session(context.folder)
        kind, target = previous['target_kind'], previous['target_ip']
        retarget = False

    folder = root / 'runs' / new_id()
    folder.mkdir(parents=True, exist_ok=False)
    write(('이전 CTF 기록을 참고해 ' if previous else '현재 지정한 실습 주소로 ')
          + '새 SSH 세션을 시작합니다 · ' + target)
    recorder = None
    category = infer_category(None, ' '.join(previous['problems']) if previous else problem)
    try:
        recorder = DashboardRecorder(problem, category,
                                     target, settings.get('ctf_max_seconds', 0), write,
                                     run_id=folder.name)
    except Exception as exc:
        write('대시보드 연결 오류 · ' + str(exc))
    planner = CodexPlanner(settings, write, observer=recorder)
    result = None
    try:
        SSHTransport(settings).probe(folder / 'ssh-probe', budget)
        knowledge = recorder.knowledge(problem, category) if recorder else []
        result = CtfAgent(target, problem, planner, settings, budget, folder,
                          write, previous=previous, observer=recorder, knowledge=knowledge,
                          target_kind=kind, allow_target_change=retarget).run()
    except BudgetExpired as exc:
        result = {'status': 'timeout', 'reason': str(exc)}
    except InterruptedError as exc:
        result = {'status': 'stopped', 'reason': str(exc)}
    except CyberAccessRestricted as exc:
        result = {'status': 'access_restricted', 'reason': str(exc)}
    except Exception as exc:
        result = {'status': 'error', 'reason': str(exc)}
    finally:
        if result is not None:
            result['folder'] = str(folder)
            write_json(folder / 'result.json', result)
            if recorder:
                if result.get('answer_candidate'):
                    recorder.candidate(result['answer_candidate'], result.get('evidence', []))
                recorder.finish(result)

    if (folder / 'ctf-session.json').is_file() or (folder / 'dreamhack-session.json').is_file():
        context.bind(folder)

    summary = legacy_chat_turn(folder)
    write('Codex> ' + result['reason'])
    if result.get('answer_candidate'):
        write('답 후보 · ' + result['answer_candidate'] + ' (플랫폼 검증 전)')
    write('기록 · ' + str(folder))
    return summary[1] if summary else result['reason']


def _goal_message(store, history, message, planner, folder, max_seconds, write):
    """Handle text-goal mode before any execution routing, under the shared turn lock."""
    command, _, argument = message.partition(' ')
    if command == '/목표종료':
        if store.snapshot()['pending_message'] and not recover_saved_goal(store, history):
            history.detach_thread()
        store.clear()
        write('목표 대화를 종료했습니다. 이전 문답은 유지됩니다.')
        return True
    if command in ('/목표', '/시간'):
        mode, seconds, goal = 'goal', None, argument.strip()
        if command == '/시간':
            minutes, _, goal = goal.partition(' ')
            if not minutes.isdecimal() or not 1 <= int(minutes) <= 20:
                raise ValueError('사용법: /시간 <1~20분의 정수> <대화 목표>')
            mode, seconds = 'timed', int(minutes) * 60
        if not goal.strip():
            raise ValueError('글로 완성할 대화 목표를 입력하세요.')
        state = store.configure(goal, mode=mode, seconds=seconds)
        if state['pending_message']:
            if recover_saved_goal(store, history):
                write('마지막 답변이 저장돼 있습니다. 후속 메시지를 입력하세요.')
            else:
                store.pause()
                write('시간을 설정했습니다. /계속 으로 중지된 메시지를 재개하세요.')
            return True
        message = goal
    else:
        state = store.snapshot()
        if state['status'] == 'idle':
            return False
        if command == '/중지':
            if store.pause()['status'] == 'paused':
                write('대화를 일시정지했습니다. /계속 으로 이어갈 수 있습니다.')
            else:
                write('진행 중인 목표 대화가 없습니다.')
            return True
        if state['status'] == 'completed':
            # This transcript remains a chat after a goal finishes, even if
            # there is a CTF journal from a previous task on disk.
            with remember_cancelled_chat(store, message):
                reply, thread_id = answer_chat_turn(
                    message, history.messages, {}, planner, folder, RunBudget(seconds=max_seconds),
                    thread_id=history.thread_id)
            history.add_turn(message, reply, thread_id=thread_id)
            write('Codex> ' + reply)
            return True
        if state['status'] == 'expired':
            write('대화 시간이 끝났습니다. /시간 <분> <목표>로 새 시간을 지정하세요.')
            return True
        resume = command == '/계속'
        if state['pending_message']:
            if recover_saved_goal(store, history):
                if resume and not argument.strip():
                    write('마지막 답변은 대화에 저장됐습니다. 다음 메시지를 입력하세요.')
                    return True
            state = store.pause()
        if state['status'] == 'paused':
            state = store.resume()
        if resume:
            message = argument.strip() or state['pending_message'] or '앞선 문답을 참고해서 대화 목표를 이어가 줘.'
    try:
        result = run_goal_dialog(store, history, planner, message, folder, Event(),
                                 max_seconds=max_seconds, on_reply=lambda reply: write('Codex> ' + reply))
    except KeyboardInterrupt:
        store.pause()
        raise
    write('목표 대화 · ' + result['reason'])
    return True


def main(*, root=None, read=input, write=print):
    if write is print:
        write = _console_write
    root = data_dir() if root is None else root
    session_dir = root / 'terminal-chat' / new_id()
    goal_store = None
    try:
        settings = load_settings(root)
        planner = CodexPlanner(settings)
        planner.diagnose(session_dir / 'diagnostics', RunBudget(seconds=settings['max_seconds']))
        history = open_conversation(root)
        ctf_context = CtfChatContext(root)
        goal_store = DialogGoal(root)
        write('Codex CLI 대화  ·  /새대화로 처음부터 시작하고 /종료로 닫습니다.')
        write('대화 목표는 /목표 <원하는 결과물> 또는 /시간 <분> <원하는 결과물>로 시작합니다. '
              '/목표종료는 문답을 보관하고 목표만 닫습니다.')
        if history.load_error:
            write(history.load_error)
        if history.messages:
            last_user, last_reply = history.messages[-2:]
            write('이전 대화\n나> ' + last_user['text'] + '\nCodex> ' + last_reply['text'])

        while True:
            message = read('나> ').strip()
            if not message:
                continue
            if message == '/종료':
                return 0
            if len(message) > 4000:
                write('한 메시지에 4,000자까지 입력할 수 있습니다.')
                continue

            try:
                history = open_conversation(root)
                if message == '/새대화':
                    with history.turn_lock():
                        history.clear()
                        ctf_context.clear()
                        goal_store.clear()
                    write('새 대화를 시작합니다.')
                    continue
                if history.load_error:
                    write('기록을 확인하거나 /새대화로 시작하세요.')
                    continue
                with history.turn_lock():
                    if _goal_message(goal_store, history, message, planner, session_dir / new_id(),
                                     settings['max_seconds'], write):
                        continue
                    budget = RunBudget(seconds=settings['max_seconds'])
                    previous_folder = ctf_context.folder
                    mentions_target = ('dreamhack.games' in message.casefold()
                                       or _TRYHACKME_IP.search(message))
                    intent = ('continue_ctf' if message.startswith('/계속 ') and previous_folder
                              else classify_followup(message, planner, session_dir / new_id(), budget)
                              if previous_folder or mentions_target else 'chat')
                    if intent == 'continue_ctf':
                        ctf_seconds = settings.get('ctf_max_seconds', 0)
                        budget = RunBudget(seconds=ctf_seconds or None,
                                           timeout_message='CTF 실행 시간 제한에 도달했습니다.')
                        summary = _continue_ctf(message, Path(root), settings, budget, write,
                                                ctf_context)
                        history.add_turn(message, summary)
                        continue
                    with remember_cancelled_chat(goal_store, message):
                        reply, thread_id = answer_chat_turn(
                            message, history.messages, {}, planner, session_dir / new_id(),
                            budget, thread_id=history.thread_id)
                    write('Codex> ' + reply)
                    try:
                        history.add_turn(message, reply, thread_id=thread_id)
                    except ChatConflictError:
                        raise
                    except OSError as exc:
                        write('답변 기록을 저장하지 못했습니다. ' + str(exc))
                        return 1
            except ChatConflictError as exc:
                write(str(exc))
            except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                write('대화 요청 오류 · ' + str(exc))
    except (EOFError, KeyboardInterrupt):
        write('')
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        write(str(exc))
        return 1
    finally:
        if goal_store is not None:
            try:
                latest = open_conversation(root)
                with latest.turn_lock():
                    goal_store.pause()
            except ChatConflictError:
                # Another window owns the turn and its timer.
                pass
            except (OSError, sqlite3.Error) as exc:
                write('목표 대화 종료 상태를 저장하지 못했습니다. ' + str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
