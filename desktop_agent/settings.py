"""Non-secret settings in JSON; Jev secret protected with Windows DPAPI."""
import os
from pathlib import Path
from .protocol import extract_json, write_json

DEFAULTS = {'codex_path': '', 'codex_model': '', 'codex_daybreak': False,
            'codex_timeout_seconds': 180,
            'jev_model': 'jev-latest', 'kali_vm_name': '', 'max_seconds': 1200,
            'ctf_max_seconds': 0, 'ctf_max_steps': 0,
            'max_plans': 8, 'max_actions': 30,
            'kali_ssh_host': '', 'kali_ssh_user': 'kali', 'kali_ssh_port': 22,
            'kali_ssh_key': '~/.ssh/jev_kali_ed25519', 'kali_command_timeout_seconds': 120,
            'web_target_url': ''}


def data_dir():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'JevDesktopAgent'


def load_settings(folder):
    path = Path(folder) / 'settings.json'
    settings = dict(DEFAULTS)
    if path.exists():
        value = extract_json(path.read_text(encoding='utf-8-sig'))
        if not isinstance(value, dict) or set(value) - set(DEFAULTS):
            raise ValueError('settings.json에 알 수 없는 설정이 있습니다.')
        settings.update(value)
    for key in ('codex_path', 'codex_model', 'jev_model', 'kali_vm_name',
                'kali_ssh_host', 'kali_ssh_user', 'kali_ssh_key', 'web_target_url'):
        if not isinstance(settings[key], str) or any(ord(c) < 32 for c in settings[key]):
            raise ValueError('설정 문자열 오류: ' + key)
    if type(settings['codex_daybreak']) is not bool:
        raise ValueError('Daybreak 설정은 true 또는 false여야 합니다.')
    for key, lo, hi in [('codex_timeout_seconds', 10, 1200), ('max_seconds', 1, 1200),
                        ('ctf_max_seconds', 0, 86400), ('ctf_max_steps', 0, 100000),
                        ('max_plans', 1, 20), ('max_actions', 1, 100),
                        ('kali_ssh_port', 1, 65535), ('kali_command_timeout_seconds', 1, 120)]:
        value = settings[key]
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError('설정 숫자 범위 오류: ' + key)
    if settings['kali_ssh_host']:
        from .ssh_transport import validate_connection
        validate_connection(settings)
    if settings['web_target_url']:
        from .web_audit import target_url
        if target_url(settings['web_target_url']) != settings['web_target_url']:
            raise ValueError('저장된 웹 대상 URL 형식 오류')
    if not path.exists():
        write_json(path, settings)
    return settings


def save_ssh_target(folder, target, port=22):
    from .ssh_transport import validate_connection
    settings = load_settings(folder)
    user, separator, host = target.partition('@')
    if not separator:
        raise ValueError('예: /칼리설정 kali@172.30.1.33')
    settings.update(kali_ssh_host=host, kali_ssh_user=user, kali_ssh_port=port)
    validate_connection(settings)
    write_json(Path(folder) / 'settings.json', settings)
    return settings


def save_dashboard_settings(folder, ssh_target, port, web_target, minutes, *, daybreak=None):
    """Validate the visible controls together before writing any setting."""
    from .ssh_transport import validate_connection
    from .web_audit import target_url
    settings = load_settings(folder)
    ssh_target = ssh_target.strip()
    if ssh_target:
        user, separator, host = ssh_target.partition('@')
        if not separator or not user or not host:
            raise ValueError('Kali 주소는 사용자명@IP 형식으로 입력하세요.')
    else:
        user, host = settings['kali_ssh_user'], ''
    try:
        port_number = int(port)
        minute_value = float(minutes)
    except (TypeError, ValueError):
        raise ValueError('포트와 시간 제한을 숫자로 입력하세요.') from None
    if (not isinstance(port, str) or not port.isdecimal()
            or not 1 <= port_number <= 65535):
        raise ValueError('SSH 포트는 1~65535의 정수여야 합니다.')
    if not 1 / 60 <= minute_value <= 20 or not minute_value == minute_value:
        raise ValueError('시간 제한은 1초~20분이어야 합니다.')
    if daybreak is not None and type(daybreak) is not bool:
        raise ValueError('Daybreak 설정은 선택하거나 해제해야 합니다.')
    seconds = round(minute_value * 60)
    settings.update(kali_ssh_user=user, kali_ssh_host=host,
                    kali_ssh_port=port_number, max_seconds=seconds,
                    web_target_url=target_url(web_target) if web_target.strip() else '')
    if daybreak is not None:
        settings['codex_daybreak'] = daybreak
    if host:
        validate_connection(settings)
    write_json(Path(folder) / 'settings.json', settings)
    return settings


def load_key(folder):
    value = os.environ.get('TYPESAFE_API_KEY', '').strip()
    if value:
        return value
    path = Path(folder) / 'jev-key.dpapi'
    if not path.exists():
        return ''
    import win32crypt
    return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1].decode('utf-8')


def save_key(folder, value):
    import win32crypt
    if not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError('Jev 키 형식을 확인하세요.')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    encrypted = win32crypt.CryptProtectData(value.strip().encode('utf-8'), 'Jev Desktop Agent', None, None, None, 0)
    path = folder / 'jev-key.dpapi'
    temp = path.with_suffix('.tmp')
    temp.write_bytes(encrypted)
    temp.replace(path)
