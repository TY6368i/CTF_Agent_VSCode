"""Pinned-account SSH transport. Never interpret model text on Windows."""
import base64
import ipaddress
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import time
from .budget import check_stop
from .codex_planner import subscription_env
from .process_runner import run_process
from .protocol import exact, extract_json, write_json


def validate_connection(settings):
    host = settings.get('kali_ssh_host', '')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise ValueError('Kali SSH IP를 설정하세요. 예: /칼리설정 kali@172.30.1.33') from None
    user = settings.get('kali_ssh_user', '')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', user):
        raise ValueError('Kali SSH 사용자 이름 형식 오류')
    port = settings.get('kali_ssh_port', 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('SSH 포트는 1~65535입니다.')
    return host, user, port


class SSHTransport:
    def __init__(self, settings, runner=run_process, executable=None):
        self.settings = settings
        self.host, self.user, self.port = validate_connection(settings)
        self.runner = runner
        self.executable = executable

    def wait_ready(self, stop, seconds=90):
        """Wait only for TCP readiness after boot; never retry an actual action."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            check_stop(stop)
            try:
                with socket.create_connection((self.host, self.port), timeout=2):
                    check_stop(stop)
                    return
            except OSError:
                check_stop(stop)
                stop.wait(.5)
        raise TimeoutError('Kali SSH 포트가 열리지 않았습니다. VM의 현재 IP와 SSH 서비스를 확인하세요.')

    def command(self):
        executable = self.executable
        if not executable:
            native = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
            executable = str(native) if os.name == 'nt' and native.is_file() else shutil.which(
                'ssh.exe' if os.name == 'nt' else 'ssh')
        if not executable:
            raise RuntimeError('Windows OpenSSH 클라이언트를 찾지 못했습니다.')
        key = Path(self.settings['kali_ssh_key']).expanduser().resolve()
        if not key.is_file() or key.suffix.lower() == '.pub':
            raise RuntimeError('SSH 개인 키 경로를 확인하세요: ' + str(key))
        known = Path.home() / '.ssh/known_hosts'
        if not known.is_file():
            raise RuntimeError('SSH 서버 신원이 등록되지 않았습니다. PowerShell에서 지문을 확인하고 먼저 접속하세요.')
        return [str(executable), '-F', 'none', '-T', '-p', str(self.port), '-i', str(key),
                '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                '-o', 'StrictHostKeyChecking=yes', '-o', 'UserKnownHostsFile=' + str(known),
                '-o', 'ConnectTimeout=10', '-o', 'ConnectionAttempts=1',
                '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                '-o', 'ForwardAgent=no', '-o', 'ClearAllForwardings=yes',
                '-l', self.user, self.host]

    def invoke(self, payload, folder, stop, timeout):
        check_stop(stop)
        folder = Path(folder)
        if (folder / 'ssh-request.json').exists():
            raise RuntimeError('이미 시도한 SSH 요청입니다. 결과 불명확 시 자동 재실행하지 않습니다.')
        # The only remote shell text is packaged helper code. Model argv, paths,
        # and command contents travel as JSON stdin, never in shell arguments.
        source = Path(__file__).with_name('guest_runner.py').read_bytes()
        upload_source = Path(__file__).with_name('guest_upload.py').read_bytes()
        source = upload_source + b'\n' + source
        encoded = base64.b64encode(source).decode('ascii')
        bootstrap = "import base64;exec(compile(base64.b64decode('" + encoded + "'),'<jev-guest>','exec'))"
        command = self.command() + ['python3 -c ' + shlex.quote(bootstrap)]
        write_json(folder / 'ssh-request.json', payload)
        output = self.runner(command, folder=folder, stop=stop, timeout=timeout,
                             env=subscription_env(), stdin_path=folder / 'ssh-request.json',
                             prefix='ssh', max_bytes=300000)
        check_stop(stop)
        if output['returncode'] != 0:
            raise RuntimeError('SSH 응답을 받지 못했습니다. IP·키·서버 지문·Python 3를 확인하세요. '
                               '실행 여부가 불명확하므로 자동 재시도하지 않습니다. ' + output['stderr'][-1800:])
        # run_process returns capped log tails. Read the bounded whole JSON file
        # instead; a valid result can be larger than that tail.
        path = folder / 'ssh.stdout.txt'
        if not path.is_file() or path.stat().st_size > 100000:
            raise ValueError('SSH 결과 파일이 없거나 너무 큽니다.')
        value = extract_json(path.read_text(encoding='utf-8'))
        write_json(folder / 'ssh-response.json', value)
        return value

    def probe(self, folder, stop):
        value = self.invoke({'probe': True}, folder, stop, 20)
        exact(value, ('schema', 'user', 'home', 'cwd', 'system', 'python'), 'SSH 점검')
        if (value['schema'] != 'kali-probe/v1' or value['user'] != self.user or value['system'] != 'Linux'
                or any(not isinstance(value[k], str) for k in ('home', 'cwd', 'python'))
                or not value['home'].startswith('/') or not value['cwd'].startswith('/')):
            raise ValueError('설정한 계정의 Linux 환경인지 확인하지 못했습니다.')
        return value

    def execute(self, step, ident, folder, stop):
        check_stop(stop)
        seconds = min(step['timeout_seconds'], self.settings['kali_command_timeout_seconds'])
        if hasattr(stop, 'remaining'):
            seconds = min(seconds, stop.remaining())
        if seconds <= 0:
            check_stop(stop)
            raise TimeoutError('Kali 명령을 실행할 시간이 남지 않았습니다.')
        payload = {'id': ident, 'argv': step['argv'], 'cwd': step['cwd'], 'timeout_seconds': seconds}
        value = self.invoke(payload, folder, stop, seconds + 15)
        exact(value, ('id', 'argv', 'cwd', 'returncode', 'stdout', 'stderr', 'timed_out',
                      'output_limited', 'error', 'elapsed_seconds'), 'SSH 실행 결과')
        if value['id'] != ident or value['argv'] != step['argv'] or value['cwd'] != step['cwd']:
            raise ValueError('다른 명령의 SSH 결과입니다.')
        if (value['returncode'] is not None and type(value['returncode']) is not int
                or any(not isinstance(value[k], str) for k in ('stdout', 'stderr', 'error'))
                or any(type(value[k]) is not bool for k in ('timed_out', 'output_limited'))
                or type(value['elapsed_seconds']) not in (int, float)
                or not math.isfinite(value['elapsed_seconds']) or value['elapsed_seconds'] < 0):
            raise ValueError('SSH 실행 결과의 자료형 오류')
        return value
