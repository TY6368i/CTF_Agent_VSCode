"""One optional deadline shared by routing, planning, observation and execution."""
import math
import threading
import time


class BudgetExpired(TimeoutError):
    pass


class RunBudget:
    def __init__(self, event=None, seconds=1200, clock=time.monotonic, *, timeout_message=None):
        self.event = event or threading.Event()
        self.clock = clock
        self.started = clock()
        self.deadline = None if seconds is None else self.started + seconds
        self.timeout_message = timeout_message or '최대 20분에 도달하여 추가 실행을 중단했습니다.'

    def remaining(self):
        if self.deadline is None:
            return math.inf
        return max(0.0, self.deadline - self.clock())

    def is_set(self):
        return self.event.is_set() or self.remaining() <= 0

    def set(self):
        self.event.set()

    def check(self):
        if self.event.is_set():
            raise InterruptedError('사용자가 중지했습니다.')
        if self.remaining() <= 0:
            raise BudgetExpired(self.timeout_message)

    def wait(self, seconds):
        self.event.wait(seconds if self.deadline is None else min(seconds, self.remaining()))
        return self.is_set()


def check_stop(stop):
    if hasattr(stop, 'check'):
        stop.check()
    elif stop.is_set():
        raise InterruptedError('사용자가 중지했습니다.')
