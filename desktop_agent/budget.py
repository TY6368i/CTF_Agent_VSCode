"""One deadline shared by routing, planning, observation and execution."""
import threading
import time


class BudgetExpired(TimeoutError):
    pass


class RunBudget:
    def __init__(self, event=None, seconds=1200, clock=time.monotonic):
        self.event = event or threading.Event()
        self.clock = clock
        self.started = clock()
        self.deadline = self.started + seconds

    def remaining(self):
        return max(0.0, self.deadline - self.clock())

    def is_set(self):
        return self.event.is_set() or self.remaining() <= 0

    def set(self):
        self.event.set()

    def check(self):
        if self.event.is_set():
            raise InterruptedError('사용자가 중지했습니다.')
        if self.remaining() <= 0:
            raise BudgetExpired('최대 20분에 도달하여 추가 실행을 중단했습니다.')

    def wait(self, seconds):
        self.event.wait(min(seconds, self.remaining()))
        return self.is_set()


def check_stop(stop):
    if hasattr(stop, 'check'):
        stop.check()
    elif stop.is_set():
        raise InterruptedError('사용자가 중지했습니다.')
