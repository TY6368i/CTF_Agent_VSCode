"""Discover a small explicit Windows app catalog; models never invent host commands."""
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from .budget import check_stop
from .process_runner import run_process

APP_DEFS = {
    'kakao': ('카카오톡: 내 프로필, 나와의 채팅, 메시지', ['kakaotalk.exe']),
    'notepad': ('Windows 메모장: 문서 입력', ['notepad.exe']),
    'kali_vm': ('VirtualBox의 Kali Linux VM 화면: 기존 실습 환경 조작', ['virtualboxvm.exe']),
}


def with_guest_catalog(apps, settings):
    result = [dict(app) for app in apps]
    if settings.get('kali_ssh_host'):
        result.append({'app_id': 'kali_ssh', 'description':
                       '등록된 Kali Linux의 명령·파일·CLI 도구 작업. ifconfig 등 터미널 명령은 이 경로를 우선 선택. '
                       'GUI 버튼 클릭은 지원하지 않음.'})
    return result


def discover_apps():
    import psutil
    running = {}
    for proc in psutil.process_iter(['name', 'exe']):
        try:
            if proc.info['name'] and proc.info['exe']:
                running.setdefault(proc.info['name'].lower(), proc.info['exe'])
        except psutil.Error:
            pass
    bases = [Path(os.environ.get(key, fallback)) for key, fallback in (
        ('ProgramFiles', 'C:/Program Files'), ('ProgramFiles(x86)', 'C:/Program Files (x86)'),
        ('LOCALAPPDATA', str(Path.home() / 'AppData/Local')))]
    paths = {
        'kakao': [p / 'Kakao/KakaoTalk/KakaoTalk.exe' for p in bases],
        'notepad': [Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/notepad.exe'],
        'kali_vm': [p / 'Oracle/VirtualBox/VirtualBoxVM.exe' for p in bases],
    }
    apps = []
    for app_id, (description, names) in APP_DEFS.items():
        candidates = [Path(running[n]) for n in names if n in running] + paths[app_id]
        located = shutil.which(names[0])
        if located:
            candidates.append(Path(located))
        executable = next((p.resolve() for p in candidates if p.is_file()), None)
        if executable:
            apps.append({'app_id': app_id, 'description': description,
                         'processes': names, 'executable': str(executable)})
    return apps


def parse_vms(text):
    return [{'name': m.group(1), 'uuid': m.group(2)} for line in text.splitlines()
            if (m := re.fullmatch(r'"(.*)"\s+\{([0-9a-fA-F-]{36})\}', line.strip()))]


def choose_kali(vms, configured=''):
    matches = [v for v in vms if (v['name'] == configured or v['uuid'] == configured)] if configured else [
        v for v in vms if 'kali' in v['name'].casefold()]
    if len(matches) != 1:
        raise RuntimeError('Kali VM을 하나로 식별하지 못했습니다. settings.json의 kali_vm_name에 실제 VM 이름을 한 번 설정하세요.')
    return matches[0]


def ensure_kali_running(app, settings, folder, stop, log):
    check_stop(stop)
    manage = Path(app['executable']).with_name('VBoxManage.exe')
    if not manage.is_file():
        raise RuntimeError('VirtualBox 설치에서 VBoxManage.exe를 찾지 못했습니다.')
    result = run_process([str(manage), 'list', 'vms'], folder=folder, stop=stop,
                         timeout=15, prefix='vms')
    if result['returncode']:
        raise RuntimeError('등록된 VirtualBox VM 목록을 읽지 못했습니다.')
    vm = choose_kali(parse_vms(result['stdout']), settings.get('kali_vm_name', ''))
    running = run_process([str(manage), 'list', 'runningvms'], folder=folder, stop=stop,
                          timeout=15, prefix='running-vms')
    if running['returncode']:
        raise RuntimeError('실행 중인 VM 상태를 확인하지 못했습니다.')
    started = vm['uuid'] not in [r['uuid'] for r in parse_vms(running['stdout'])]
    if started:
        log('Kali VM을 시작합니다.')
        result = run_process([str(manage), 'startvm', vm['uuid'], '--type', 'gui'],
                             folder=folder, stop=stop, timeout=60, prefix='start-vm')
        if result['returncode']:
            raise RuntimeError('Kali VM 시작 실패. 실행 기록의 start-vm.stderr.txt를 확인하세요.')
    app['vm_name'] = vm['name']
    return started


def prepare_app(app, settings, folder, stop, window_reader, log):
    check_stop(stop)
    names = app['processes']
    if app['app_id'] == 'kali_vm':
        ensure_kali_running(app, settings, folder, stop, log)
    elif not window_reader(set(names)):
        log(app['description'].split(':')[0] + '을 실행합니다.')
        subprocess.Popen([app['executable']], shell=False)
    started = time.monotonic()
    while time.monotonic() - started < 45:
        check_stop(stop)
        windows = window_reader(set(names))
        if app.get('vm_name'):
            windows = [w for w in windows if app['vm_name'].casefold() in w['title'].casefold()]
        if windows:
            return app
        stop.wait(.3)
    raise RuntimeError('앱은 실행했지만 조작할 창을 찾지 못했습니다. 잠금·권한·VM 표시 상태를 확인하세요.')
