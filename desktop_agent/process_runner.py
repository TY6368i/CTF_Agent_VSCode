"""Cancellable, shell-free child processes. Prompts go through UTF-8 stdin files."""
import os
import signal
import subprocess
import time
from pathlib import Path
from .budget import check_stop


def terminate_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        # Only this invocation's PID and descendants, never all node/codex processes.
        taskkill = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/taskkill.exe'
        subprocess.run([str(taskkill), '/PID', str(proc.pid), '/T', '/F'],
                       capture_output=True, timeout=5,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def run_process(argv, *, folder, stop, timeout=180, env=None, stdin_path=None,
                prefix='process', max_bytes=2_000_000):
    """Return exit code and capped tails. Never run untrusted text through a host shell."""
    check_stop(stop)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out_path, err_path = folder / (prefix + '.stdout.txt'), folder / (prefix + '.stderr.txt')
    start = time.monotonic()
    proc = None
    options = ({'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt'
               else {'start_new_session': True})
    with open(stdin_path, 'rb') if stdin_path else open(os.devnull, 'rb') as source:
        with out_path.open('wb') as out, err_path.open('wb') as err:
            try:
                try:
                    proc = subprocess.Popen(list(argv), stdin=source, stdout=out, stderr=err,
                                            cwd=folder, env=env, shell=False, **options)
                except OSError as exc:
                    if getattr(exc, 'winerror', None) == 193:
                        raise RuntimeError(
                            'Windows가 실행 파일을 시작하지 못했습니다 (WinError 193): ' + str(argv[0]) +
                            '\n텍스트 실행 스크립트, 손상된 파일 또는 Windows와 맞지 않는 실행 파일인지 확인하세요. '
                            'Codex 연결 점검 중이라면 diagnostics/launcher.json에 선택한 경로가 있습니다.'
                        ) from exc
                    raise
                while True:
                    check_stop(stop)
                    if time.monotonic() - start >= timeout:
                        raise TimeoutError('명령 응답 시간이 초과되었습니다.')
                    if out_path.stat().st_size + err_path.stat().st_size > max_bytes:
                        raise RuntimeError('명령 출력이 제한 크기를 초과했습니다.')
                    if proc.poll() is not None:
                        break
                    stop.wait(.1)
                check_stop(stop)
            finally:
                if proc is not None and proc.poll() is None:
                    terminate_tree(proc)
    def tail(path):
        with path.open('rb') as handle:
            handle.seek(max(0, path.stat().st_size - 12000))
            return handle.read().decode('utf-8', errors='replace')
    return {'returncode': proc.returncode, 'stdout': tail(out_path), 'stderr': tail(err_path)}
