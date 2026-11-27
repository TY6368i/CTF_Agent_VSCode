"""Publish bounded execution metadata while keeping observers outside agent control."""
from contextlib import contextmanager
import logging
import time


def terminal_snapshot(state):
    """The interactive SSH stream exposes a shell prompt, never an exit code."""
    return {
        'running': ('running', '프로그램 실행 중'),
        'ready': ('success', '셸 프롬프트 복귀 확인 · 종료 코드 미수집'),
        'closed': ('failed', 'SSH 터미널 종료'),
    }.get(state, ('blocked', '터미널 상태 미확인'))


def emit(observer, *args, **details):
    if observer is None:
        return
    try:
        observer.emit(*args, **details)
    except Exception as exc:
        logging.getLogger(__name__).warning('Dashboard event unavailable (%s)', type(exc).__name__)


@contextmanager
def observed_phase(observer, kind, step, environment):
    """Measure an operation that signals failure by raising."""
    started = time.monotonic()
    emit(observer, kind, 'running', step, environment)
    try:
        yield
    except Exception as exc:
        emit(observer, 'error', 'failed', step, environment, error_type=type(exc).__name__,
             duration_seconds=time.monotonic() - started)
        raise
    else:
        emit(observer, kind, 'success', step, environment,
             duration_seconds=time.monotonic() - started)


@contextmanager
def attempted(observer, environment, step, *, kind='command'):
    """An exception means no confirmed result. Never consume it or repeat the action."""
    emit(observer, kind, 'running', step, environment)
    try:
        yield
    except Exception as exc:
        emit(observer, 'error', 'blocked', step, environment, error_type=type(exc).__name__,
             reason='실행 결과를 확인할 수 없습니다.')
        raise
