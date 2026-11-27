"""Standalone Linux helper sent by SSH; standard library only, no installation.

Read one bounded JSON request on stdin and return one JSON result. This is an
execution transport under the logged-in account, NOT a security sandbox.
"""
import json
import math
import os
from pathlib import Path
import pwd
import selectors
import signal
import subprocess
import sys
import time

MAX_OUTPUT = 24000


def execute(request):
    if not isinstance(request, dict) or set(request) != {'id', 'argv', 'cwd', 'timeout_seconds'}:
        raise ValueError('Invalid guest request')
    ident, args, cwd, seconds = (request[k] for k in ('id', 'argv', 'cwd', 'timeout_seconds'))
    if not isinstance(ident, str) or not 1 <= len(ident) <= 80:
        raise ValueError('Invalid request ID')
    if (not isinstance(args, list) or not 1 <= len(args) <= 100 or
            any(not isinstance(a, str) or '\0' in a or len(a) > 16000 for a in args)
            or not args[0] or args[0].startswith('-') or sum(map(len, args)) > 24000):
        raise ValueError('Invalid argv')
    if (not isinstance(cwd, str) or not os.path.isabs(cwd) or '\0' in cwd or
            not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or
            not math.isfinite(seconds) or not 0 < seconds <= 120):
        raise ValueError('Invalid cwd or timeout')
    started = time.monotonic()
    result = {'id': ident, 'argv': args, 'cwd': cwd, 'returncode': None,
              'stdout': '', 'stderr': '', 'timed_out': False, 'output_limited': False,
              'error': '', 'elapsed_seconds': 0.0}
    buffers = {'stdout': bytearray(), 'stderr': bytearray()}
    proc = None
    try:
        env = dict(os.environ)
        env['PATH'] = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
        env['PYTHONIOENCODING'] = 'utf-8'
        proc = subprocess.Popen(args, cwd=cwd, env=env, shell=False,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
        with selectors.DefaultSelector() as selector:
            for name, stream in (('stdout', proc.stdout), ('stderr', proc.stderr)):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            while selector.get_map() or proc.poll() is None:
                if time.monotonic() - started >= seconds:
                    result['timed_out'] = True
                    break
                for key, _ in selector.select(min(.05, seconds)):
                    chunk = os.read(key.fileobj.fileno(), 4096)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    room = MAX_OUTPUT - sum(len(b) for b in buffers.values())
                    buffers[key.data].extend(chunk[:room])
                    if len(chunk) > room:
                        result['output_limited'] = True
                        break
                if result['output_limited']:
                    break
    except Exception as exc:
        result['error'] = str(exc)[:2000]
    finally:
        if proc is not None:
            # Also clear background children left in our process group after the
            # main command exits. Detached services are not supported here.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            result['returncode'] = proc.returncode
            proc.stdout.close()
            proc.stderr.close()
    for name, value in buffers.items():
        result[name] = value.decode('utf-8', errors='replace')
    result['elapsed_seconds'] = round(time.monotonic() - started, 3)
    return result


def main():
    raw = sys.stdin.buffer.read(100001)
    if len(raw) > 100000:
        raise ValueError('Guest request too large')
    request = json.loads(raw.decode('utf-8'))
    if request == {'probe': True}:
        value = {'schema': 'kali-probe/v1', 'user': pwd.getpwuid(os.getuid()).pw_name,
                 'home': str(Path.home()), 'cwd': os.getcwd(), 'system': os.uname().sysname,
                 'python': sys.version.split()[0]}
    elif request.get('upload') is True:
        value = receive_upload(request)
    elif request.get('verify_upload') is True:
        value = verify_upload(request)
    else:
        value = execute(request)
    sys.stdout.buffer.write(json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8'))
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
