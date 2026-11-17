"""Two persistent Kali SSH shells for a single, bounded CTF run.

This is an execution transport, not a sandbox. The pinned SSH account remains
the only SSH destination; each child has its own remote PTY. An interrupted
or ambiguous action is never replayed automatically.
"""
import os
import queue
import re
import subprocess
import threading
import time
import uuid

from .budget import check_stop
from .ssh_transport import SSHTransport

MAX_CHARS = 24000
_ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))')


class Terminal:
    def __init__(self, argv, stop, name):
        self.stop, self.name = stop, name
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, bufsize=0)
        self.chunks = queue.Queue(maxsize=256)
        self.overflow = threading.Event()
        self.marker = self._token()
        self.state = 'starting'
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        # Bash prints this prompt only when the foreground job exits. Unlike
        # a queued `printf` command, it cannot be consumed by a nested read,
        # REPL, or reverse-shell session as if it were user input.
        self._write("export PS1=$'\\n" + self.marker + "\\n'\n")
        result = self._collect(self.marker, 12, 2)
        if result['status'] != 'ready':
            self.close()
            raise RuntimeError('대화형 SSH 쉘 준비에 실패했습니다: ' + result['output'][-500:])
        self.state = 'ready'

    def _read(self):
        try:
            while True:
                data = os.read(self.process.stdout.fileno(), 4096)
                if not data:
                    break
                try:
                    self.chunks.put_nowait(data)
                except queue.Full:
                    self.overflow.set()
                    break
        finally:
            try:
                self.chunks.put_nowait(None)
            except queue.Full:
                self.overflow.set()

    @staticmethod
    def _token():
        return '__IGNITE_END_' + uuid.uuid4().hex + '__'

    def _write(self, value):
        check_stop(self.stop)
        if self.process.poll() is not None:
            raise RuntimeError(self.name + ' SSH 세션이 종료되었습니다.')
        if not isinstance(value, str) or '\0' in value:
            raise ValueError('터미널 입력 형식 오류')
        self.process.stdin.write(value.encode('utf-8'))
        self.process.stdin.flush()

    def _collect(self, marker, wait_seconds, idle_seconds):
        deadline = time.monotonic() + wait_seconds
        last = time.monotonic()
        pieces, count, ended = [], 0, False
        # The remote shell starts with `stty -echo`; marker text cannot be
        # mistaken for an echoed command. Strip color/OSC sequences for JSON.
        while time.monotonic() < deadline:
            check_stop(self.stop)
            if self.overflow.is_set():
                raise RuntimeError('대화형 터미널 출력 버퍼가 초과되었습니다. 결과가 불명확합니다.')
            try:
                chunk = self.chunks.get(timeout=min(.1, max(.01, deadline-time.monotonic())))
            except queue.Empty:
                if pieces and time.monotonic() - last >= idle_seconds:
                    break
                if self.process.poll() is not None:
                    ended = True
                    break
                continue
            if chunk is None:
                ended = True
                break
            count += len(chunk)
            if count > MAX_CHARS:
                raise RuntimeError('대화형 출력이 24 KB를 초과했습니다. 결과가 불명확합니다.')
            pieces.append(chunk)
            last = time.monotonic()
            raw = b''.join(pieces).decode('utf-8', 'replace')
            if marker and re.search(r'(?:^|\r?\n)' + re.escape(marker) + r'(?:\r?\n|$)', raw):
                raw = raw.replace(marker, '')
                self.state = 'ready'
                return {'status': 'ready', 'output': _ANSI.sub('', raw).strip(), 'reason': 'marker'}
        raw = _ANSI.sub('', b''.join(pieces).decode('utf-8', 'replace')).strip()
        if ended:
            self.state = 'closed'
            return {'status': 'closed', 'output': raw, 'reason': 'ssh_closed'}
        self.state = 'running' if marker else self.state
        return {'status': self.state, 'output': raw,
                'reason': 'output_idle' if time.monotonic() - last >= idle_seconds else 'wait_limit'}

    def command(self, command, wait_seconds, idle_seconds, *, interactive=False):
        if self.state != 'ready':
            raise ValueError(self.name + '에서 이전 프로그램이 실행 중입니다. input 또는 wait를 사용하세요.')
        self.state = 'running'
        self._write(command + '\n')
        result = self._collect(self.marker, wait_seconds, idle_seconds)
        if not interactive and result['status'] != 'ready':
            # A long command is still running; preserve the terminal so the
            # planner can wait instead of launching a duplicate.
            result['reason'] += '_command_still_running'
        return result

    def send(self, value, wait_seconds, idle_seconds):
        if self.state != 'running' or not self.marker:
            raise ValueError(self.name + '에 입력받을 대화형 프로그램이 없습니다.')
        self._write(value + '\n')
        return self._collect(self.marker, wait_seconds, idle_seconds)

    def wait(self, wait_seconds, idle_seconds):
        if self.state != 'running' or not self.marker:
            raise ValueError(self.name + '에서 기다릴 프로그램이 없습니다.')
        return self._collect(self.marker, wait_seconds, idle_seconds)

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()
        self.state = 'closed'


class KaliTerminals:
    def __init__(self, settings, stop, terminal_factory=Terminal):
        self.transport = SSHTransport(settings)
        self.stop = stop
        self.terminal_factory = terminal_factory
        self.terminals = {}

    def get(self, name):
        if name not in ('terminal1', 'terminal2'):
            raise ValueError('터미널은 terminal1 또는 terminal2입니다.')
        if name not in self.terminals:
            # Use the pinned host, key and known_hosts configuration already
            # provided by SSHTransport. -tt enables a remote terminal.
            base = self.transport.command()
            base[base.index('-T')] = '-tt'
            argv = base + ['stty -echo; exec bash --noprofile --norc -i']
            self.terminals[name] = self.terminal_factory(argv, self.stop, name)
        return self.terminals[name]

    def status(self):
        return {name: self.terminals[name].state if name in self.terminals else 'not_started'
                for name in ('terminal1', 'terminal2')}

    def close(self):
        for terminal in self.terminals.values():
            terminal.close()
