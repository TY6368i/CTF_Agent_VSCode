"""Remember which completed CTF run belongs to the current conversation."""

from pathlib import Path

from .chat_context import legacy_chat_turn
from .chat_history import ChatHistory
from .ctf_agent import latest_session_folder
from .protocol import extract_json, write_json


SCHEMA = 'ctf-chat-context/v1'
MAX_MARKER_BYTES = 2048


class CtfChatContext:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.runs = self.root / 'runs'
        self.path = self.root / 'ctf-chat-context.json'

    def _run(self, name):
        if (not isinstance(name, str) or not name or name in ('.', '..')
                or '/' in name or '\\' in name or Path(name).name != name):
            return None
        folder = self.runs / name
        if (folder.is_symlink() or not folder.is_dir()
                or not (folder / 'result.json').is_file()):
            return None
        journals = [folder / entry for entry in ('dreamhack-session.json', 'ctf-session.json')
                    if (folder / entry).is_file()]
        return folder if len(journals) == 1 and not journals[0].is_symlink() else None

    def _marker(self):
        if not self.path.is_file() or self.path.is_symlink():
            return None
        try:
            if self.path.stat().st_size > MAX_MARKER_BYTES:
                return None
            value = extract_json(self.path.read_text(encoding='utf-8-sig'))
            if (not isinstance(value, dict) or set(value) != {'schema', 'run_name'}
                    or value['schema'] != SCHEMA):
                return None
            return value['run_name']
        except (OSError, ValueError, TypeError):
            return None

    @property
    def folder(self):
        if self.path.exists():
            return self._run(self._marker())
        latest = latest_session_folder(self.runs)
        if latest is None:
            return None
        latest = self._run(latest.name)
        if latest is None:
            return None
        turn = legacy_chat_turn(latest)
        if turn is None:
            return None
        history = ChatHistory(self.root / 'conversation.json')
        if history.load_error:
            return None
        problem = turn[0]
        for row in history.messages:
            if row['role'] != 'user':
                continue
            text = row['text']
            if problem == text or len(problem) >= 12 and problem in text:
                return latest
        return None

    def bind(self, folder):
        selected = Path(folder).expanduser()
        if selected.is_symlink() or not selected.is_dir():
            raise ValueError('CTF 실행 폴더를 확인할 수 없습니다.')
        selected = selected.resolve(strict=True)
        if selected.parent != self.runs or self._run(selected.name) != selected:
            raise ValueError('기록된 CTF 실행 폴더만 연결할 수 있습니다.')
        write_json(self.path, {'schema': SCHEMA, 'run_name': selected.name})

    def clear(self):
        write_json(self.path, {'schema': SCHEMA, 'run_name': None})
