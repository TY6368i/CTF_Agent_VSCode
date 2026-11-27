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

MAX_CHARS = 24000  # Bounded displayed tail in bytes; reader keeps draining.
HEAD_BYTES = 4000
_ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))')
_PROMPT_TOKEN = re.compile(r'__IGNITE_END_[0-9a-f]{32}__')


class Terminal:
    def __init__(self, argv, stop, name):
        self.stop, self.name = stop, name
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, bufsize=0)
        self.chunks = queue.Queue(maxsize=256)
        self.overflow = threading.Event()
        self.dropped_bytes = 0
        self._reported_dropped_bytes = 0
        self._reader_scan_tail = b''
        self._prompt_seen_marker = None
        self.marker = self._token()
        self.state = 'starting'
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        # Bash prints this prompt only when the foreground job exits. Unlike
        # a queued `printf` command, it cannot be consumed by a nested read,
        # REPL, or reverse-shell session as if it were user input.
        # Keep the random prompt token out of child-process environment so a
        # challenge binary cannot echo PS1 and impersonate a shell prompt.
        self._write("export -n PS1; PS1=$'\\n" + self.marker + "\\n'\n")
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
                marker = self.marker.encode('ascii') if self.marker else b''
                scan = self._reader_scan_tail + data
                if marker and re.search(rb'(?:^|\r?\n)' + re.escape(marker) + rb'(?:\r?\n|$)', scan):
                    self._prompt_seen_marker = self.marker
                self._reader_scan_tail = scan[-96:]
                self._queue_latest(data)
        finally:
            self._queue_latest(None)

    def _queue_latest(self, chunk):
        """Keep recent output and the prompt while an unattended child prints."""
        while True:
            try:
                self.chunks.put_nowait(chunk)
                return
            except queue.Full:
                try:
                    dropped = self.chunks.get_nowait()
                except queue.Empty:
                    continue
                if dropped is not None:
                    self.dropped_bytes += len(dropped)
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

    @staticmethod
    def _clean_output(raw):
        # A previous shell prompt may arrive just as the next action starts.
        # It is never evidence that the new command has finished.
        return _PROMPT_TOKEN.sub('', _ANSI.sub('', raw)).strip()

    def _collect(self, marker, wait_seconds, idle_seconds):
        deadline = time.monotonic() + wait_seconds
        last = time.monotonic()
        head, tail, count, ended = bytearray(), bytearray(), 0, False
        dropped_before = self._reported_dropped_bytes

        def finish(status, reason):
            dropped_now = self.dropped_bytes
            lost = dropped_now - dropped_before
            self._reported_dropped_bytes = dropped_now
            truncated = count > MAX_CHARS or lost > 0
            if count > MAX_CHARS:
                kept_tail = tail[-(MAX_CHARS - HEAD_BYTES):]
                omitted = max(0, count + lost - len(head) - len(kept_tail))
                raw = (head.decode('utf-8', 'replace') +
                       f'\n[... {omitted} output bytes omitted ...]\n' +
                       kept_tail.decode('utf-8', 'replace'))
            else:
                raw = tail.decode('utf-8', 'replace')
            if lost:
                raw = (f'[... 출력 큐에서 {lost}바이트 유실: 아래 첫 부분이 실제 출력 시작이 아닐 수 있음 ...]\n'
                       + raw)
            raw = self._clean_output(raw)
            return {'status': status, 'output': raw,
                    'reason': reason + ('_output_truncated' if truncated else ''),
                    'truncated': truncated, 'total_bytes': count + lost}
        # The remote shell starts with `stty -echo`; marker text cannot be
        # mistaken for an echoed command. Strip color/OSC sequences for JSON.
        while time.monotonic() < deadline:
            check_stop(self.stop)
            try:
                chunk = self.chunks.get(timeout=min(.1, max(.01, deadline-time.monotonic())))
            except queue.Empty:
                if tail and time.monotonic() - last >= idle_seconds:
                    break
                if self.process.poll() is not None:
                    ended = True
                    break
                continue
            if chunk is None:
                ended = True
                break
            count += len(chunk)
            if len(head) < HEAD_BYTES:
                head.extend(chunk[:HEAD_BYTES - len(head)])
            tail.extend(chunk)
            if len(tail) > MAX_CHARS:
                del tail[:-MAX_CHARS]
            last = time.monotonic()
            raw = tail.decode('utf-8', 'replace')
            if marker and re.search(r'(?:^|\r?\n)' + re.escape(marker) + r'(?:\r?\n|$)', raw):
                self.state = 'ready'
                return finish('ready', 'marker')
        if ended:
            self.state = 'closed'
            return finish('closed', 'ssh_closed')
        if marker and self._prompt_seen_marker == marker:
            self.state = 'ready'
            return finish('ready', 'marker')
        self.state = 'running' if marker else self.state
        return finish(self.state, 'output_idle' if time.monotonic() - last >= idle_seconds else 'wait_limit')

    def command(self, command, wait_seconds, idle_seconds, *, interactive=False):
        if self.state != 'ready':
            raise ValueError(self.name + '에서 이전 프로그램이 실행 중입니다. input 또는 wait를 사용하세요.')
        # The prompt token belongs to this command. A late prompt from the
        # previous command must not make this one appear complete. Set PS1 on
        # the same shell line before starting the command; nothing is queued
        # after it that an interactive child could consume as input.
        self.marker = self._token()
        self._prompt_seen_marker = None
        self.state = 'running'
        self._write("PS1=$'\\n" + self.marker + "\\n'; " + command + '\n')
        result = self._collect(self.marker, wait_seconds, idle_seconds)
        if not interactive and result['status'] != 'ready':
            # A long command is still running; preserve the terminal so the
            # planner can wait instead of launching a duplicate.
            result['reason'] += '_command_still_running'
        return result

    def send(self, value, wait_seconds, idle_seconds):
        if self.state != 'running' or not self.marker:
            raise ValueError(self.name + '에 입력받을 대화형 프로그램이 없습니다.')
        # The foreground program may have exited while Codex was planning.
        # Inspect already queued output before writing, so an old shell prompt
        # cannot turn a menu answer into a Bash command.
        prior = self._collect(self.marker, .05, .05)
        if prior['status'] != 'running':
            return {**prior, 'reason': ('prompt_before_input' if prior['status'] == 'ready'
                                       else 'ssh_closed_before_input'), 'sent': False}
        if prior['output']:
            # The planner did not see this late output. Let it decide again
            # using the newly observed menu or prompt before sending input.
            return {**prior, 'reason': 'output_before_input', 'sent': False}
        self._write(value + '\n')
        result = self._collect(self.marker, wait_seconds, idle_seconds)
        result['sent'] = True
        return result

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
