"""Build a conversational turn from a finished CTF run's local records."""

import json
from pathlib import Path

from .chat_history import ChatConflictError, ChatHistory
from .protocol import unique_pairs


_STATUS = {
    'completed': '실행이 완료됐습니다.',
    'needs_user': '추가 확인이 필요해 실행을 멈췄습니다.',
    'timeout': '실행 시간 제한에 도달했습니다.',
    'paused': '실행을 일시 중지했습니다.',
    'stopped': '사용자가 실행을 중지했습니다.',
    'access_restricted': 'Codex 접근 제한으로 실행을 멈췄습니다.',
    'error': '실행 중 오류가 발생했습니다.',
}


def _read_record(path, limit):
    if path.is_symlink():
        raise ValueError
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError
    record = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_pairs)
    if not isinstance(record, dict):
        raise ValueError
    return record


def legacy_chat_turn(folder):
    """Return (last question, summary) or None. Unsettled actions stay recorded."""
    if folder is None:
        return None
    try:
        folder = Path(folder)
        names = ('dreamhack-session.json', 'ctf-session.json')
        journals = [folder / name for name in names if (folder / name).is_file()]
        if folder.is_symlink() or len(journals) != 1:
            return None
        session = _read_record(journals[0], 8 * 1024 * 1024)
        result = _read_record(folder / 'result.json', 64 * 1024)
        problem = session['problem']
        history = session['history']
        pending = session['pending']
        if (session.get('schema') != 'ctf-session/v1' or not isinstance(problem, str)
                or not problem.strip() or not isinstance(history, list)
                or any(not isinstance(entry, dict) for entry in history)
                or pending is not None and not isinstance(pending, dict)):
            return None
        status = result['status']
        lines = [_STATUS[status]]
        reason = result.get('reason', '')
        if not isinstance(reason, str):
            return None
        if status in ('needs_user', 'paused') and reason.strip():
            lines.append(' '.join(reason[:600].split()))
        lines.append(f'터미널 행동 결과 {len(history)}건을 기록했습니다.')
        if pending is not None:
            lines.append('결과가 확인되지 않은 행동이 남아 있습니다.')
        candidate = result.get('answer_candidate', '')
        if not isinstance(candidate, str):
            return None
        if candidate.strip():
            if result.get('platform_verified') is True:
                lines.append('답 후보를 플랫폼에서 검증한 기록이 있습니다.')
            else:
                lines.append('답 후보가 있으며 플랫폼 검증은 확인되지 않았습니다.')
        else:
            lines.append('답 후보는 기록되지 않았습니다.')
        summary = ' '.join(lines)
        # Validate that text from the JSON can be displayed and saved as UTF-8.
        problem = problem.strip()[:4000]
        problem.encode('utf-8')
        summary.encode('utf-8')
        return problem, summary
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def open_conversation(root):
    """Open the shared local transcript, importing the latest run on first use."""
    root = Path(root)
    path = root / 'conversation.json'
    exists = path.exists()
    history = ChatHistory(path)
    if exists or history.load_error:
        return history

    from .ctf_agent import latest_session_folder
    try:
        with history.turn_lock():
            # A second client may have saved or reset the chat during startup.
            if not path.exists():
                turn = legacy_chat_turn(latest_session_folder(root / 'runs'))
                if turn:
                    history.add_turn(*turn)
    except ChatConflictError:
        return ChatHistory(path)
    except (OSError, ValueError) as exc:
        history.load_error = '이전 실행 요약을 불러오지 못했습니다: ' + str(exc)
    return history
