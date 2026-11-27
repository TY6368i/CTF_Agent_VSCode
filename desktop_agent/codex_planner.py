"""Official Codex CLI transport; no browser automation or direct OpenAI API client."""
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from .budget import check_stop
from .step_observer import observed_phase
from .process_runner import run_process
from .protocol import ACTIONS, KEYS, CHECKS, dump, extract_json, unique_pairs, validate_reply, write_json, now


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


def _validated_thread_id(value):
    try:
        if isinstance(value, str) and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise ValueError('Codex 대화 ID가 올바르지 않습니다.')


def _completed_thread(events, expected_id):
    """Check machine events in their original order, including the start beyond the output tail."""
    thread_id = None
    completed = False
    if not events.is_file() or events.stat().st_size > 2_000_000:
        raise ValueError('Codex 대화 이벤트 기록을 확인할 수 없습니다.')
    with events.open(encoding='utf-8-sig') as stream:
        for line in stream:
            event = json.loads(line, object_pairs_hook=unique_pairs)
            if not isinstance(event, dict):
                raise ValueError('Codex 대화 이벤트 형식이 잘못되었습니다.')
            kind = event.get('type')
            if kind == 'thread.started':
                if thread_id is not None or completed:
                    raise ValueError('한 요청에 여러 Codex 대화가 기록되었습니다.')
                thread_id = _validated_thread_id(event.get('thread_id'))
                if expected_id is not None and thread_id != expected_id:
                    raise ValueError('응답이 요청한 Codex 대화에 속하지 않습니다.')
            elif kind == 'turn.completed':
                if thread_id is None or completed:
                    raise ValueError('Codex 대화 완료 이벤트 순서가 잘못되었습니다.')
                completed = True
            elif kind == 'turn.failed':
                raise ValueError('Codex 대화 응답이 완료되지 않았습니다.')
    if thread_id is None or not completed:
        raise ValueError('Codex 대화 시작 또는 완료 이벤트를 확인할 수 없습니다.')
    return thread_id


class CodexPlanner:
    label = 'Codex CLI'

    def __init__(self, config=None, log=None, runner=run_process, command=None, observer=None):
        self.observer = observer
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
        if self.config.get('codex_daybreak') is True:
            found = re.fullmatch(r'codex(?:-cli)?\s+(\d+)\.(\d+)\.(\d+)(?:-([\w.]+))?',
                                 version['stdout'].strip())
            numbers = tuple(int(part) for part in found.group(1, 2, 3)) if found else ()
            prerelease = bool(found and found.group(4))
            if not numbers or numbers < (0, 163, 0) or (numbers == (0, 163, 0) and prerelease):
                raise RuntimeError('Daybreak 실행에는 Codex CLI 0.163.0 이상이 필요합니다. '
                                   '현재 선택된 CLI: ' + version['stdout'].strip() + '. '
                                   'Codex CLI를 업데이트하거나 settings.json의 codex_path를 '
                                   '지원 버전으로 지정하세요.')
        auth = self.runner(command + ['login', 'status'], folder=folder, stop=stop, timeout=15,
                           env=subscription_env(), prefix='auth')
        auth_text = (auth['stdout'] + auth['stderr']).lower()
        if auth['returncode'] != 0:
            raise RuntimeError('Codex 로그인이 필요합니다. LOGIN_CODEX.bat에서 ChatGPT 계정으로 로그인하세요.')
        if 'api key' in auth_text or 'api_key' in auth_text:
            raise RuntimeError('Codex가 API 키로 로그인되어 있습니다. LOGIN_CODEX.bat에서 ChatGPT 로그인을 사용하세요.')
        return {'version': version['stdout'].strip(), 'authenticated': True}

    def request_json(self, prompt, schema, folder, stop, *, images=(), text_only=False):
        with observed_phase(self.observer, 'analysis', 'Codex CLI 응답 파일 요청', 'codex'):
            value, _ = self._request_json(prompt, schema, folder, stop, images=images, text_only=text_only)
            return value

    def request_chat(self, prompt, schema, folder, stop, *, thread_id=None, images=()):
        """Return (schema response, native thread UUID) for a new or explicitly resumed chat."""
        if thread_id is not None:
            _validated_thread_id(thread_id)
        with observed_phase(self.observer, 'analysis', 'Codex CLI 대화 요청', 'codex'):
            return self._request_json(prompt, schema, folder, stop, images=images, text_only=True,
                                      native_chat=True, thread_id=thread_id)

    def _request_json(self, prompt, schema, folder, stop, *, images=(), text_only=False,
                      native_chat=False, thread_id=None):
        check_stop(stop)
        folder = Path(folder).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        response = folder / 'response.json'
        status = folder / 'codex_status.json'
        events = folder / 'codex.stdout.txt'
        if response.exists() or status.exists() or (native_chat and events.exists()):
            raise RuntimeError('이 Codex 요청은 이미 시도했습니다. 이전 응답을 새 응답으로 사용하지 않습니다.')
        prompt_file = folder / 'prompt.txt'
        # Preserve LF on Windows. The CLI reads bytes from stdin, and request
        # framing must not depend on the host's newline translation.
        prompt_file.write_bytes(prompt.encode('utf-8'))
        write_json(folder / 'output.schema.json', schema)
        argv = self.base_command() + ['exec', '--sandbox', 'read-only']
        if thread_id is not None:
            argv.append('resume')
        argv.extend(['--skip-git-repo-check', '-c', 'forced_login_method="chatgpt"',
                     '-c', 'model_provider="openai"', '--output-schema', str(folder / 'output.schema.json'),
                     '--output-last-message', str(response)])
        if self.config.get('codex_daybreak') is True:
            argv.extend(['-c', 'daybreak=true'])
        if native_chat:
            argv.append('--json')
        if text_only:
            # A chat reply has no executable action in its response schema.
            # Restrict CLI capabilities for this invocation as well.
            if not native_chat:
                argv.append('--ephemeral')
            argv.extend(['-c', 'web_search="disabled"', '-c', 'mcp_servers={}', '-c', 'agents.enabled=false'])
            for feature in ('shell_tool', 'unified_exec', 'apps', 'plugins', 'hooks',
                            'browser_use', 'computer_use', 'code_mode', 'multi_agent_v2',
                            'image_generation'):
                argv.extend(['-c', 'features.' + feature + '=false'])
        image_paths = []
        if len(images) > 2:
            raise ValueError('Codex 사진 입력은 최대 2개입니다.')
        for item in images:
            path = Path(item)
            if (not path.is_absolute() or path.is_symlink() or not path.is_file()
                    or path.suffix.lower() not in ('.png', '.jpg', '.jpeg')
                    or path.stat().st_size > 8 * 1024 * 1024):
                raise ValueError('Codex 사진 사본을 확인할 수 없습니다.')
            image_paths.append(str(path.resolve()))
        for path in image_paths:
            argv.extend(['--image', path])
        if image_paths:
            write_json(folder / 'image-inputs.json', {'files': image_paths})
        # An existing settings.json may contain an empty value from earlier builds.
        # Pin Sol for this app without changing account access or retrying blocks.
        model = self.config.get('codex_model') or 'gpt-6-sol'
        argv.extend(['--model', model])
        if thread_id is not None:
            argv.append(thread_id)
        argv.append('-')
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
            actual_id = _completed_thread(events, thread_id) if native_chat else None
            check_stop(stop)
            received = {'status': 'received', 'finished_at': now()}
            if actual_id:
                received['thread_id'] = actual_id
            write_json(status, received)
            return value, actual_id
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
                  '인사, 일반 질문, 설명 요청처럼 실제 앱 조작을 요청하지 않은 경우에는 unsupported로 답하세요. '
                  '앱 이름이 명확하지 않거나 여러 앱이 반드시 필요하면 unsupported로 답하세요.\n' +
                  dump({'goal': goal, 'catalog': catalog}))
        result = self.request_json(prompt, schema, folder, stop, text_only=True)
        if (not isinstance(result, dict) or set(result) != {'app_id', 'reason'}
                or result['app_id'] not in apps + ['unsupported']
                or not isinstance(result['reason'], str) or len(result['reason']) > 2000):
            raise ValueError('앱 선택 응답 형식이 잘못되었습니다.')
        return result
