# VS Code에서 시작하기

이 배포본은 이전 CTF_Agent_Web_Integrity_v3 소스를 복구해 VS Code 프로젝트로 구성한 버전입니다.
기존 실행 엔진과 테스트를 포함하며, 새 앱을 빈 틀로 다시 쓴 것이 아닙니다.

## 1. 환경 준비
- Windows 10/11에서 실행합니다. Kali 내부나 WSL에서 Windows 앱을 실행하지 마세요.
- Windows Python 3.11 또는 3.12와 Python Launcher(py)를 설치합니다.
- VS Code에서 이 폴더의 CTF-Agent.code-workspace 파일을 엽니다.
- 권장 확장 Python, Python Debugger를 설치합니다.
- 터미널에서 .\SETUP.bat을 실행합니다. 최초에는 패키지 다운로드가 필요합니다.
- F5 → 'CTF Agent: Windows 앱 실행'을 선택합니다.
- 앱은 왼쪽 작업 바로 가기, 가운데 명령 입력·실행 기록, 오른쪽 연결·웹 대상 설정으로 구성됩니다. 왼쪽에서 CTF/이어가기/웹 점검/폴더/점검/기록을 클릭할 수 있습니다.
- 디버깅 중단은 먼저 앱의 /중지로 요청하고, 작업이 멈춘 것을 확인한 후 창을 닫습니다.
  디버거를 강제 종료하면 원격에서 이미 시작한 작업까지 취소되지는 않습니다.

## 2. Codex 연결
기존에 로그인된 Codex CLI가 있다면 재사용합니다.
없다면 .\INSTALL_CODEX.bat을 실행하고 .\LOGIN_CODEX.bat에서 로그인합니다.
설치 스크립트는 Node.js와 npm을 요구합니다.

앱에서 /점검으로 로컬 설치·로그인 상태를 확인합니다.
기본 모델은 복구된 코드의 gpt-6-sol이며, 사용 가능 여부는 계정에 따라 다릅니다.
VS Code의 Terminal → Run Task → 'CTF: 모델 설정'에서 사용 가능한 모델 ID를 입력하고 앱을 다시 시작하세요.
코드에서 인증 정책을 해제하거나 다른 계정으로 자동 전환하지 않습니다.

## 3. 폴더 분석 먼저 확인
앱에서 /폴더를 입력하고 examples/sample_task 폴더를 선택합니다.
그다음 '자료의 주문 총액을 계산하고 파일 근거와 함께 보고해 줘'를 입력합니다.
예제의 기대 총액은 7,600원입니다. 실제 모델 호출과 계정 사용량이 발생합니다.
폴더 자료와 실행 결과는 Codex CLI를 통해 모델 서비스에 전달됩니다.

## 4. Kali 연결
기존 SSH 키 인증과 서버 지문 등록이 완료된 Kali에 연결합니다.
앱 입력 예:

    /칼리설정 kali@<Kali의 SSH IP>
    /칼리점검

오른쪽 설정에서도 `kali@<Kali SSH IP>`와 SSH 포트(1~65535)를 입력하고 **변경 저장**을 누를 수 있습니다. 웹 점검 대상 HTTPS 도메인과 작업 시간 제한(최대 20분)도 같은 곳에서 저장합니다. 웹 대상 입력 뒤 **이 주소 웹 점검**을 누르면 해당 주소로 읽기 점검을 시작합니다. 현재 실행 중인 작업은 시작할 때의 설정을 사용하며, 변경분은 다음 작업부터 적용됩니다.

<Kali의 SSH IP>는 실제 주소로 바꿉니다. TryHackMe 실습 대상 IP와 다릅니다.
SSH 개인 키 기본 위치는 ~/.ssh/jev_kali_ed25519입니다.
다른 키는 %LOCALAPPDATA%\JevDesktopAgent\settings.json의 kali_ssh_key를 수정합니다.
JSON에서는 Windows 경로를 C:/Users/사용자/.ssh/id_ed25519처럼 슬래시로 적으면 편합니다.
암호화된 키의 인증 준비는 미리 완료해야 하며 비밀번호를 코드에 넣지 않습니다.
실제 명령 예: 'Kali의 현재 사용자와 작업 디렉터리를 확인해 줘'.

## 5. 주요 입력
| 입력 | 기능 |
|---|---|
| /폴더 | 자료 폴더 선택 |
| /폴더해제 | 선택 해제 |
| 자연어 목표 | 계획·실행·결과 확인 |
| /ctf <현재 실습 IP> <문제 한 문항의 내용> | 사용자 시작 TryHackMe 실습의 한 문항을 Kali SSH로 시도 |
| /계속 <추가 질문 한 문항> | 같은 앱 실행 중 직전 /ctf 기록을 참고해 새 작업 시작 |
| /ignite <현재 실습 IP> | 본인이 시작한 Ignite 실습 |
| /웹점검 https://소유도메인 | 고정된 읽기 점검 |
| /무결성점검 https://capstone12.duckdns.org | 기존 프로젝트 전용 합성 행 1건 제출 |
| /로그 | 작업 기록 열기 |
| /중지 또는 F8 | 새 실행 중지 요청 |

/무결성점검은 실제 DB에 표식 행을 추가합니다. 일반 실행이나 F5 시작만으로 호출하지 않습니다.
이 기능의 범위와 결과 해석은 docs/LEGACY_README.md에 있습니다.
`/ctf`는 사용자가 시작한 10.x.x.x TryHackMe 실습 머신 한 대와 한 문항을 대상으로 합니다. 예: `/ctf 10.10.12.34 user flag 값을 찾아줘`. 먼저 `/칼리설정`, `/칼리점검`으로 SSH 키·VPN 연결을 확인하고 TryHackMe에서 머신을 시작하세요. 두 지속 터미널에서 최대 20분·60단계를 시도합니다. 실제 출력에 나타난 답만 후보로 보고하며 플랫폼에 자동 제출하지 않습니다. 여러 문항, 첨부 파일이 필요한 문제, 모든 CTF 유형의 성공은 아직 보장하지 않습니다. `/폴더`의 자료 분석 경로는 별도입니다. 임의 웹사이트 전체 취약점 분석도 구현 완료가 아닙니다.

같은 앱을 닫지 않았다면 `/계속 앞서 찾은 값의 근거를 확인해 줘`처럼 후속 질문을 입력할 수 있습니다. 직전 `/ctf`의 문제·답 후보·터미널 관찰을 새 계획에 전달합니다. 직전 실행의 pending이 남았으면 이어가기를 거부하며, 이전 명령을 자동 재실행하지 않습니다. 새 실행은 새 세션·시간 한도를 사용합니다. 앱 재시작 후 세션 자동 복구는 지원하지 않습니다.

## 6. 코드 수정 위치
| 파일 | 역할 |
|---|---|
| app.py | 사용자 입력·상태 표시·명령 분기 |
| desktop_agent/codex_planner.py | Codex CLI 계획 요청 |
| desktop_agent/folder_agent.py | 폴더 분석 반복 |
| desktop_agent/folder_workspace.py | 로컬 자료 읽기 |
| desktop_agent/guest_agent.py | 독립 Kali 명령 반복 |
| desktop_agent/ssh_transport.py | SSH 접속 및 결과 검사 |
| desktop_agent/ignite_agent.py | Ignite 문제별 실행 루프 |
| desktop_agent/ctf_agent.py, goal_spec.py | 일반 TryHackMe 한 문항 실행·출력 후보 검증 |
| desktop_agent/interactive_ssh.py | 지속 터미널 |
| desktop_agent/web_audit.py | 웹 읽기 점검 |
| desktop_agent/web_integrity.py | 기존 웹 기록 무결성 점검 |
| desktop_agent/engine.py, windows.py | Windows UIA/OCR/JEV |
| tests/ | 회귀 테스트 |

Kali/폴더 분석 경로는 JEV 키 없이 사용합니다. 기존 Windows GUI 후보 선택 경로는 JEV 키가 필요합니다.
JEV 도입으로 토큰 감소가 입증된 버전이라는 의미는 아닙니다.

## 7. 테스트와 기록
VS Code Terminal → Run Task → 'CTF: 테스트' 또는 아래 명령:

    .\.venv\Scripts\python.exe -m unittest discover -s tests -v

환경 진단은 'CTF: 환경 진단' 작업을 사용합니다.
모의 테스트는 실제 계정·Windows·VPN·Kali의 종단 간 성공을 보장하지 않습니다.
기존 사용자 설정·로그는 %LOCALAPPDATA%\JevDesktopAgent에 남으며 프로젝트와 분리됩니다.
오류가 나면 새 실행의 result.json, 해당 session 파일, diagnostics를 확인합니다.
pending 상태는 실제 실행 여부가 불명확하다는 뜻입니다. 같은 작업을 바로 반복하지 마세요.

## 8. 개발 원칙
전체 개발 지침은 AGENTS.md, 실행 계약은 docs/ARCHITECTURE.md를 확인합니다.
docs/LEGACY_README.md는 이전 버전 설명을 포함하므로 최신 사용법은 이 문서를 우선합니다.
로그, 개인 키, 로그인 자료, .venv는 Git과 배포물에 넣지 않습니다.

