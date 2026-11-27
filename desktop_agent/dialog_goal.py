"""A shared, local checkpoint for an explicitly started text conversation."""

from contextlib import contextmanager
import math
from pathlib import Path
import sqlite3
import time
from uuid import uuid4


def _text(value, label):
    if (not isinstance(value, str) or not value.strip() or len(value) > 4000
            or any(ord(c) < 32 and c not in '\r\n\t' for c in value)):
        raise ValueError(label + ' 내용을 1~4,000자로 입력하세요.')
    return value.strip()


class DialogGoal:
    """Each transition reads and updates the same row under a SQLite write lock."""

    def __init__(self, root, *, clock=time.time):
        self.path = Path(root) / 'dialog-goal.sqlite3'
        self.clock = clock
        self.owner = uuid4().hex
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS dialog_goal (
                id INTEGER PRIMARY KEY CHECK(id=1),
                goal TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
                remaining REAL, started REAL, pending TEXT NOT NULL, owner TEXT,
                pending_revision TEXT, seconds INTEGER, pending_origin TEXT
            )""")
            columns = {row['name'] for row in db.execute('PRAGMA table_info(dialog_goal)')}
            if 'pending_origin' not in columns:
                db.execute('ALTER TABLE dialog_goal ADD COLUMN pending_origin TEXT')
            db.execute("""INSERT OR IGNORE INTO dialog_goal(id, goal, mode, status, pending)
                          VALUES(1, '', 'goal', 'idle', '')""")

    @contextmanager
    def _transaction(self):
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=1)
            db.row_factory = sqlite3.Row
            with db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        except sqlite3.Error as exc:
            raise OSError('대화 목표 저장소를 열거나 갱신할 수 없습니다. ' + str(exc)) from exc
        finally:
            if db is not None:
                db.close()

    def _state(self, db):
        row = dict(db.execute('SELECT * FROM dialog_goal WHERE id=1').fetchone())
        if row['started'] is not None:
            elapsed = max(0, self.clock() - row['started'])
            row['remaining'] = max(0, row['remaining'] - elapsed)
            if row['remaining'] == 0:
                db.execute("""UPDATE dialog_goal SET status='expired', remaining=0,
                              started=NULL, owner=NULL WHERE id=1""")
                row.update(status='expired', owner=None)
        return row

    def _snapshot(self, db):
        row = self._state(db)
        return {'goal': row['goal'], 'mode': row['mode'], 'status': row['status'],
                'remaining_seconds': None if row['remaining'] is None else math.ceil(row['remaining']),
                'seconds': row['seconds'], 'pending_message': row['pending'],
                'pending_revision': row['pending_revision'], 'pending_origin': row['pending_origin']}

    def snapshot(self):
        with self._transaction() as db:
            return self._snapshot(db)

    def configure(self, goal, mode='goal', seconds=None):
        goal = _text(goal, '대화 목표')
        if mode not in ('goal', 'timed'):
            raise ValueError('대화 목표 모드를 확인하세요.')
        if mode == 'timed' and (type(seconds) is not int or not 1 <= seconds <= 1200):
            raise ValueError('대화 시간은 1초~20분으로 지정하세요.')
        if mode == 'goal':
            seconds = None
        with self._transaction() as db:
            row = self._state(db)
            if row['owner']:
                raise ValueError('진행 중인 대화를 먼저 일시정지하세요.')
            same_expired_goal = row['status'] == 'expired' and row['goal'] == goal
            pending = row['pending'] if same_expired_goal else ''
            revision = row['pending_revision'] if same_expired_goal else None
            origin = row['pending_origin'] if same_expired_goal else None
            db.execute("""UPDATE dialog_goal SET goal=?, mode=?, status='active',
                          seconds=?, remaining=?, started=?, pending=?, pending_revision=?,
                          pending_origin=?, owner=NULL WHERE id=1""",
                       (goal, mode, seconds, seconds, self.clock() if seconds is not None else None,
                        pending, revision, origin))
            return self._snapshot(db)

    def begin_turn(self, message, *, revision=None):
        message = _text(message, '대화 메시지')
        if revision is not None and (not isinstance(revision, str) or not 1 <= len(revision) <= 128):
            raise ValueError('대화 기록 식별자를 확인하세요.')
        with self._transaction() as db:
            row = self._state(db)
            if row['status'] != 'active':
                raise ValueError('활성 대화 목표가 필요합니다. 남은 시간과 일시정지 상태를 확인하세요.')
            if row['owner']:
                raise ValueError('이미 답변을 요청했습니다. 중단된 요청은 일시정지 후 재개하세요.')
            origin = row['pending_origin']
            if not origin and row['pending'] and row['pending'] != message:
                origin = row['pending']
            db.execute('UPDATE dialog_goal SET pending=?, pending_revision=?, pending_origin=?, owner=? WHERE id=1',
                       (message, revision, origin, self.owner))
            return self._snapshot(db)

    def _settle(self, db, row, completed):
        if type(completed) is not bool:
            raise ValueError('목표 달성 여부를 확인하세요.')
        if completed:
            db.execute("""UPDATE dialog_goal SET status='completed', remaining=?, started=NULL,
                          pending='', pending_revision=NULL, pending_origin=NULL, owner=NULL WHERE id=1""",
                       (row['remaining'],))
        else:
            db.execute("""UPDATE dialog_goal SET pending='', pending_revision=NULL, pending_origin=NULL,
                          owner=NULL WHERE id=1""")
        return self._snapshot(db)

    def finish_turn(self, completed=False):
        with self._transaction() as db:
            row = self._state(db)
            if row['status'] != 'active' or row['owner'] != self.owner:
                raise ValueError('이 답변 요청은 종료되었거나 다른 창에서 변경됐습니다.')
            return self._settle(db, row, completed)

    def settle_saved_turn(self, message, revision, completed=False):
        """Caller verified the transcript ends in this complete pair under its turn lock."""
        with self._transaction() as db:
            row = self._state(db)
            if not message or row['pending'] != message or not revision or revision != row['pending_revision']:
                raise ValueError('이 대화 차례의 답변이 기록됐는지 확인할 수 없습니다.')
            return self._settle(db, row, completed)

    def pause(self):
        with self._transaction() as db:
            row = self._state(db)
            if row['status'] == 'active':
                db.execute("""UPDATE dialog_goal SET status='paused', remaining=?,
                              started=NULL, owner=NULL WHERE id=1""", (row['remaining'],))
            return self._snapshot(db)

    def resume(self, *, seconds=None):
        with self._transaction() as db:
            row = self._state(db)
            if row['status'] == 'expired':
                if type(seconds) is not int or not 1 <= seconds <= 1200:
                    raise ValueError('시간이 만료되었습니다. 재개할 시간을 1초~20분으로 지정하세요.')
                db.execute('UPDATE dialog_goal SET remaining=?, seconds=? WHERE id=1', (seconds, seconds))
            elif row['status'] != 'paused' or seconds is not None:
                raise ValueError('일시정지한 대화는 남은 시간으로 재개할 수 있습니다.')
            started = self.clock() if row['mode'] == 'timed' else None
            db.execute("UPDATE dialog_goal SET status='active', started=? WHERE id=1", (started,))
            return self._snapshot(db)

    def complete(self):
        with self._transaction() as db:
            row = self._state(db)
            if row['status'] not in ('active', 'paused', 'expired') or row['owner']:
                raise ValueError('진행 중인 답변이 있으면 종료한 뒤 목표 달성을 확인하세요.')
            return self._settle(db, row, True)

    def clear(self):
        with self._transaction() as db:
            db.execute("""UPDATE dialog_goal SET goal='', mode='goal', status='idle',
                          remaining=NULL, seconds=NULL, started=NULL, pending='', pending_revision=NULL,
                          pending_origin=NULL, owner=NULL WHERE id=1""")
            return self._snapshot(db)
