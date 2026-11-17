"""Official Codex CLI transport; no browser automation or direct OpenAI API client."""
import os
import shutil
from pathlib import Path
from .budget import check_stop
from .process_runner import run_process
from .protocol import ACTIONS, KEYS, CHECKS, dump, extract_json, validate_reply, write_json, now


def object_schema(properties):
    return {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}


def reply_schema(request):
    text = {'type': 'string'}
    step = object_schema({
        'id': text, 'instruction': text,
        'action': {'type': 'string', 'enum': sorted(ACTIONS)},
        'target': object_schema({'text': text, 'role': text,
            'source': {'type': 'string', 'enum': ['any', 'uia', 'win32', 'ocr', 'anchor']},
            'window_title': text}),
        'value': text,
        'expected': object_schema({'kind': {'type': 'string', 'enum': sorted(CHECKS)}, 'value': text})})
    return object_schema({
        'schema': {'type': 'string', 'enum': ['desktop-plan/v2']},
        'session_id': {'type': 'string', 'enum': [request['session_id']]},
        'request_id': {'type': 'string', 'enum': [request['request_id']]},
        'status': {'type': 'string', 'enum': ['plan', 'done', 'need_user']},
        'reason': text, 'steps': {'type': 'array', 'items': step}})


def codex_command(configured='', *, windows=None):
    """Resolve native Codex or npm's JS entry point without executing a shell shim.

    npm installs an extensionless POSIX shell script next to codex.cmd. Windows
    CreateProcess cannot execute that script, even if shutil.which finds it.
    The platform argument allows this regression to be tested on non-Windows CI.
    """
    windows = os.name == 'nt' if windows is None else windows
    names = ('codex.exe', 'codex.cmd', 'codex', 'codex.ps1') if windows else ('codex', 'codex.cmd')
    candidate = configured
    if not candidate:
        for name in names:
            candidate = shutil.which(name)
            if candidate:
                break
    if not candidate:
        raise RuntimeError('Codex CLI가 없습니다. INSTALL_CODEX.bat을 실행한 뒤 다시 시작하세요.')
    # Preserve the npm prefix before resolving symlinks to bin/codex.js.
    candidate = Path(candidate).expanduser().absolute()
    if not candidate.is_file():
        raise RuntimeError('설정한 Codex 실행 파일을 찾지 못했습니다: ' + str(candidate))
    resolved = candidate.resolve()
    suffix = resolved.suffix.lower()
    script = None
    if suffix in ('.js', '.mjs'):
        script = resolved
    elif candidate.suffix.lower() in ('.cmd', '.bat', '.ps1') or (windows and not suffix):
        script = candidate.parent / 'node_modules/@openai/codex/bin/codex.js'
    if script is not None:
        if not script.is_file():
            raise RuntimeError('Codex npm 실행 스크립트를 찾지 못했습니다: ' + str(script) +
                               '\nINSTALL_CODEX.bat으로 설치 상태를 복구하세요.')
        # Match npm's adjacent-node preference, but never pick an extensionless
        # node/PowerShell/batch shim as a Windows executable.
        node_name = 'node.exe' if windows else 'node'
        node = candidate.parent / node_name
        if not node.is_file():
            found = shutil.which(node_name)
            node = Path(found).expanduser().absolute() if found else None
        if (node is None or not node.is_file()
                or (windows and node.suffix.lower() != '.exe')):
            raise RuntimeError('Codex 실행에 필요한 ' + node_name +
                               '를 찾지 못했습니다. Node.js 설치 후 프로그램을 다시 시작하세요.')
        return [str(node.resolve()), str(script.resolve())]
    if windows and suffix != '.exe':
        raise RuntimeError('Windows에서 직접 실행할 수 없는 Codex 파일입니다: ' + str(resolved) +
                           '\ncodex.exe 또는 공식 npm 설치본을 사용하세요.')
    return [str(resolved)]


def subscription_env():
    env = dict(os.environ)
    # Do not leak Jev credentials or silently switch to usage-billed API auth.
    for key in ('TYPESAFE_API_KEY', 'OPENAI_API_KEY', 'CODEX_API_KEY'):
        env.pop(key, None)
    return env


class CyberAccessRestricted(RuntimeError):
    """The Codex service refused this cybersecurity request under account policy."""


class CodexPlanner:
    label = 'Codex CLI'

    def __init__(self, config=None, log=None, runner=run_process, command=None):
        self.config = config or {}
        self.log = log or (lambda text: None)
        self.runner = runner
        self.command = command

    def base_command(self):
        return self.command or codex_command(self.config.get('codex_path', ''))

    def diagnose(self, folder, stop):
        check_stop(stop)
        folder = Path(folder)
        command = self.base_command()
        # Write before CreateProcess: a launch failure otherwise leaves no clue
        # about which file PATH/config selected. No prompts or credentials here.
        write_json(folder / 'launcher.json', {'executable': command[0], 'arguments': command[1:]})
        self.log('Codex 실행 경로: ' + command[0])
        version = self.runner(command + ['--version'], folder=folder, stop=stop, timeout=15,
                              env=subscription_env(), prefix='version')
        if version['returncode'] != 0:
            raise RuntimeError('Codex CLI 버전 확인 실패. 설치 상태를 확인하세요. ' +
                               version['stderr'][-1800:].strip())
        auth = self.runner(command + ['login', 'status'], folder=folder, stop=stop, timeout=15,
                           env=subscription_env(), prefix='auth')
        auth_text = (auth['stdout'] + auth['stderr']).lower()
        if auth['returncode'] != 0:
            raise RuntimeError('Codex 로그인이 필요합니다. LOGIN_CODEX.bat에서 ChatGPT 계정으로 로그인하세요.')
        if 'api key' in auth_text or 'api_key' in auth_text:
            raise RuntimeError('Codex가 API 키로 로그인되어 있습니다. LOGIN_CODEX.bat에서 ChatGPT 로그인을 사용하세요.')
        return {'version': version['stdout'].strip(), 'authenticated': True}

    def request_json(self, prompt, schema, folder, stop):
        check_stop(stop)
        folder = Path(folder).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        response = folder / 'response.json'
        status = folder / 'codex_status.json'
        if response.exists() or status.exists():
            raise RuntimeError('이 Codex 요청은 이미 시도했습니다. 이전 응답을 새 응답으로 사용하지 않습니다.')
        prompt_file = folder / 'prompt.txt'
        # Preserve LF on Windows. The CLI reads bytes from stdin, and request
        # framing must not depend on the host's newline translation.
        prompt_file.write_bytes(prompt.encode('utf-8'))
        write_json(folder / 'output.schema.json', schema)
        argv = self.base_command() + [
            'exec', '--sandbox', 'read-only', '--skip-git-repo-check',
            '-c', 'forced_login_method="chatgpt"', '-c', 'model_provider="openai"',
            '--output-schema', str(folder / 'output.schema.json'),
            '--output-last-message', str(response), '-']
        # An existing settings.json may contain an empty value from earlier builds.
        # Pin Sol for this app without changing account access or retrying blocks.
        model = self.config.get('codex_model') or 'gpt-6-sol'
        argv[-1:-1] = ['--model', model]
        self.log('Codex 요청 모델: ' + model)
        write_json(status, {'status': 'started', 'started_at': now()})
        try:
            result = self.runner(argv, folder=folder, stop=stop,
                                 timeout=self.config.get('codex_timeout_seconds', 180),
                                 env=subscription_env(), stdin_path=prompt_file, prefix='codex')
            check_stop(stop)
            if result['returncode'] != 0:
                error_text = (result.get('stderr', '') + '\n' + result.get('stdout', '')).lower()
                if ('flagged for possible cybersecurity risk' in error_text
                        or 'access_programs.cyber' in error_text):
                    raise CyberAccessRestricted(
                        'Codex의 사이버 보안 접근 정책이 이 요청을 차단했습니다. '
                        'Kali 연결 문제는 아닙니다. 현재 계정 권한에서는 자동 진행을 중단합니다. '
                        '계정의 공식 사이버 접근 상태를 확인하세요.')
                detail = result['stderr'][-1800:].strip()
                raise RuntimeError('Codex 실행 실패. 로그인·사용 한도·설치 버전을 확인하세요. ' + detail)
            if not response.is_file() or response.stat().st_size > 100000:
                raise ValueError('Codex JSON 응답이 없거나 너무 큽니다.')
            value = extract_json(response.read_text(encoding='utf-8-sig'))
            write_json(status, {'status': 'received', 'finished_at': now()})
            return value
        except Exception as exc:
            failure = {'status': 'failed', 'error': str(exc), 'finished_at': now()}
            if isinstance(exc, CyberAccessRestricted):
                failure['failure_kind'] = 'cyber_access_restricted'
            write_json(status, failure)
            raise

    def ask(self, prompt, request, folder, stop):
        # Engine still writes and validates request/response independently.
        instructions = (
            '당신은 계획만 반환하는 프로그램 구성 요소입니다. 도구를 실행하거나 파일을 수정하지 마세요. '
            '지정된 스키마의 JSON 객체만 최종 응답으로 반환하세요. '
            '실제 클릭과 입력은 별도 실행기가 수행합니다.\n\n')
        self.request_json(instructions + prompt, reply_schema(request), folder, stop)
        path = Path(folder) / 'response.json'
        validate_reply(path.read_text(encoding='utf-8-sig'), request)
        return path

    def resolve_app(self, goal, catalog, folder, stop):
        apps = [row['app_id'] for row in catalog]
        schema = object_schema({'app_id': {'type': 'string', 'enum': apps + ['unsupported']},
                                'reason': {'type': 'string'}})
        prompt = ('사용자 목표의 작업 대상 앱 하나를 아래 로컬 카탈로그에서 선택하세요. '
                  'kali_ssh가 있으면 Kali의 터미널 명령·파일·CLI 프로그램 작업에 우선 사용하세요. '
                  'kali_vm은 VirtualBox 자체 또는 게스트 화면의 GUI 조작이 명시된 목표에 사용하세요. '
                  '화면 조작 계획은 다음 단계에서 만듭니다. 도구를 쓰지 말고 JSON만 반환하세요. '
                  '앱 이름이 명확하지 않거나 여러 앱이 반드시 필요하면 unsupported로 답하세요.\n' +
                  dump({'goal': goal, 'catalog': catalog}))
        result = self.request_json(prompt, schema, folder, stop)
        if (not isinstance(result, dict) or set(result) != {'app_id', 'reason'}
                or result['app_id'] not in apps + ['unsupported']
                or not isinstance(result['reason'], str) or len(result['reason']) > 2000):
            raise ValueError('앱 선택 응답 형식이 잘못되었습니다.')
        return result
