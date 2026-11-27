"""The recent user-visible conversation, stored locally as complete turns."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, local
from uuid import UUID, uuid4

from .protocol import unique_pairs


MAX_TURNS = 12
MAX_TEXT = 4000
MAX_ANSWER = 8000
MAX_FILE_BYTES = MAX_TURNS * (6 * (MAX_TEXT + MAX_ANSWER) + 200) + 512


class ChatConflictError(OSError):
    """Another process is using this conversation or changed it since loading."""


def _thread_id(value):
    if value is not None:
        try:
            canonical = str(UUID(value)) if isinstance(value, str) else ''
        except ValueError:
            canonical = ''
        if not canonical or canonical != value:
            raise ValueError('Codex 대화 ID 형식이 올바르지 않습니다.')
    return value


def _read(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                stat = os.fstat(stream.fileno())
                return raw, (stat.st_size, stat.st_mtime_ns, hashlib.sha256(raw).digest())
    except FileNotFoundError:
        return None, None
    return raw, hashlib.sha256(raw).digest()


def _clip(text, limit=MAX_TEXT):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('대화 메시지에 내용이 없습니다.')
    if len(text) > limit:
        text = text[:limit - 1] + '…'
    return text


class ChatHistory:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = Lock()
        self._writer = local()
        self.load_error = ''
        self._messages = []
        self._thread_id = None
        self.saved_revision = None
        self.saved_goal_met = False
        self._revision = None
        try:
            raw, self._revision = _read(self.path)
            if raw is None:
                return
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError
            data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs)
            if not isinstance(data, dict) or data.get('schema') not in ('chat-history/v1', 'chat-history/v2'):
                raise ValueError
            messages = data.get('messages')
            if not isinstance(messages, list) or len(messages) > 2 * MAX_TURNS or len(messages) % 2:
                raise ValueError
            for index, message in enumerate(messages):
                expected_role = 'user' if index % 2 == 0 else 'assistant'
                limit = MAX_TEXT if expected_role == 'user' else MAX_ANSWER
                if (not isinstance(message, dict) or set(message) != {'role', 'text'}
                        or message['role'] != expected_role or _clip(message['text'], limit) != message['text']):
                    raise ValueError
                # Reject unpaired surrogates escaped inside an otherwise valid JSON file.
                message['text'].encode('utf-8')
            if data['schema'] == 'chat-history/v2':
                if 'thread_id' not in data:
                    raise ValueError
                thread_id = _thread_id(data['thread_id'])
                if thread_id and not messages:
                    raise ValueError
                self._thread_id = thread_id
            self._messages = messages
            self.saved_revision = data.get('revision')
            self.saved_goal_met = data.get('goal_met') is True
        except (ValueError, OSError, RecursionError):
            self.load_error = '이전 대화 기록을 읽을 수 없습니다.'

    @property
    def messages(self):
        with self._lock:
            return [message.copy() for message in self._messages]

    @property
    def thread_id(self):
        with self._lock:
            return self._thread_id

    @contextmanager
    def turn_lock(self):
        """Reserve the native thread while generating and saving a reply."""
        if getattr(self._writer, 'active', False):
            yield
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + '.lock')
        # Keep a stable file name. Closing the handle releases the kernel lock,
        # including when a client exits in the middle of a turn.
        with lock_path.open('a+b') as stream:
            stream.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ChatConflictError('다른 창에서 이 대화를 사용 중입니다. 답변이 끝난 뒤 다시 시도하세요.') from exc
            if _read(self.path)[1] != self._revision:
                raise ChatConflictError('다른 창에서 대화 기록을 변경했습니다. 최신 기록을 불러온 뒤 다시 시도하세요.')
            self._writer.active = True
            try:
                yield
            finally:
                self._writer.active = False

    def add_turn(self, user, assistant, *, thread_id=None, revision=None, goal_met=False):
        thread_id = _thread_id(thread_id)
        turn = [{'role': 'user', 'text': _clip(user)},
                {'role': 'assistant', 'text': _clip(assistant, MAX_ANSWER)}]
        with self.turn_lock(), self._lock:
            self._save((self._messages + turn)[-2 * MAX_TURNS:], thread_id, revision, goal_met)

    def clear(self):
        with self.turn_lock(), self._lock:
            self._save([], None)

    def detach_thread(self):
        """Keep visible turns but start the next Codex reply in a new native thread."""
        with self.turn_lock(), self._lock:
            if self._thread_id is not None:
                self._save(self._messages, None)

    def _save(self, messages, thread_id, revision=None, goal_met=False):
        record = {'schema': 'chat-history/v2', 'messages': messages,
                  'thread_id': thread_id, 'revision': revision or uuid4().hex}
        if goal_met:
            record['goal_met'] = True
        content = json.dumps(record, ensure_ascii=False, allow_nan=False).encode('utf-8')
        temp = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, prefix=self.path.name + '.',
                                    suffix='.tmp', delete=False) as stream:
                temp = Path(stream.name)
                stream.write(content)
            os.replace(temp, self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        self._messages = messages
        self._thread_id = thread_id
        self._revision = hashlib.sha256(content).digest()
        self.saved_revision = record['revision']
        self.saved_goal_met = goal_met
        self.load_error = ''
