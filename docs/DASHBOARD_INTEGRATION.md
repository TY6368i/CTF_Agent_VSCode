# CTF 대시보드 통합 안내

## 실행

Windows에서 `SETUP.bat` 후 `START.bat`을 실행하거나 VS Code F5로 `app.py`를 시작한다. 기존 Tk 작업창과 로컬 브라우저 대시보드가 하나의 프로세스에서 열린다. 대시보드는 실행할 때마다 선택한 `127.0.0.1` 포트에만 바인딩한다. 브라우저의 **문제 폴더** 버튼으로 Windows 폴더 선택 창을 연다. **메시지**에 질문이나 작업 목표를 입력하고 **보내기**를 누른다. 최초 Codex CLI 로그인은 `LOGIN_CODEX.bat`, Kali 설정과 점검은 기존 `/칼리설정`, `/칼리점검`을 사용한다. 일반 작업의 기본 제한은 1,200초이며 CTF 전체 시간·단계 상한은 기본 0(제한 없음)이다.

기록은 `%LOCALAPPDATA%/JevDesktopAgent/ctf_agent.sqlite3`에 저장된다. 세션 원본 JSON과 실행 결과는 기존 `%LOCALAPPDATA%/JevDesktopAgent/runs`에 남는다. 대시보드의 기존 수동 세션·데모 버튼은 관찰용 기록이며 실행기를 시작하지 않는다.

## 구조와 데이터 흐름

Dreamhack 원격 인스턴스 실행은 **메시지**에 `/드림핵 host.dreamhack.games:port 문제 이름과 목표`를 입력해 시작한다. 이 명령에는 문제 폴더가 필요하지 않다. 기존 Codex CLI·고정 Kali SSH·지속 터미널을 사용하고, GitHub 공개 자료는 참고로만 읽는다. 저장소 코드는 자동 실행하지 않는다. 결과 Flag는 실제 인스턴스 출력에 있을 때만 미검증 후보가 된다. **Dreamhack 문제 가져오기**는 별도 자료 기록 기능이다.

새 대화의 첫 메시지에는 현재 실습 주소와 목표를 함께 적을 수 있다. 대화가 있는 동안에는 일반 메시지로 직전 실행이나 첨부 자료에 관해 질문한다. 주소를 언급한 후속 질문도 대화 답변으로 처리한다. Windows 작업창과 대시보드는 같은 최근 질문·답변을 표시한다.


### Dreamhack 문제 자료 가져오기

**작업 설정 → Dreamhack 문제 가져오기**에 문제 이름과 유형을 입력한다. 문제 설명, 복사한 Host·Port 블록, 다운로드한 파일 1개는 선택 사항이다. 접속 정보는 기록용이며 외부 포트와 컨테이너 내부 포트를 구분해 표시한다. 가져온 기록은 자동으로 선택된다. **문제 입력**, **결과 수집**, **결과 검증** 노드에서 각각 원문 설명, 파일 관찰, 후보 근거를 볼 수 있다.

파일 한도는 8 MiB다. ZIP은 처음 64개 항목 중 지원하는 일반 파일(각 2 MiB, 전체 확장 8 MiB)만 메모리에서 읽는다. 파일별 형식·SHA-256·크기와 파일에 들어 있는 ASCII `DH{…}` 후보를 최대 16개 위치까지 기록한다. 위치는 각 파일 첫 바이트를 0으로 센 값이다. 여러 후보는 모두 미검증으로 남는다. 첨부 없이 저장하면 문제 정보만 남는다. 이 가져오기 기능은 원격 인스턴스 풀이와 정답 제출을 지원하지 않는다.

**관찰 세션 → 자동 추적**은 가장 최근 에이전트 실행을 1초마다 확인한다. 목록에서 이전 세션을 선택하면 그 세션을 계속 표시한다. 수동·데모 기록에는 별도 출처가 붙고, 출처를 저장하기 전에 만든 세션은 **기존 기록**으로 볼 수 있다. 새 에이전트 실행의 세션 ID는 로컬 실행 폴더 이름과 같다. **세션 현황**에서 Windows 실행기 연결 여부도 확인할 수 있다. 업데이트 전부터 열려 있던 Windows 작업창에는 재시작 후 적용된다.

대시보드의 입체 보기는 분석·실행·검증 계층을 세 장의 회로 보드로 표시한다. **펼쳐 보기**로 세 보드를 나란히 놓을 수 있다. 장치나 이름표를 선택하면 오른쪽 **노드 상세**에 해당 장치의 최근 이벤트와 출력이 표시된다. 세션과 이벤트는 기존 API에서 읽으며 WebGL을 사용할 수 없는 브라우저에서는 2D 목록으로 노드를 선택할 수 있다.

![3D 토폴로지의 입체 보기](topology-preview.png)

| 구성 | 역할 |
|---|---|
| `app.py` | Tk·COM 작업 스레드, FastAPI 서버 시작, 브라우저 조작 요청을 Tk 큐에 전달 |
| `desktop_agent/codex_planner.py` | 공식 Codex CLI와 스키마·응답 파일 검증 |
| `desktop_agent/folder_workspace.py`, `folder_agent.py` | 제한된 Windows 폴더 읽기, 계획 반복, 필요시 Kali 업로드·명령 |
| `desktop_agent/ctf_agent.py`, `interactive_ssh.py` | 10/8 TryHackMe 대상, 두 지속 SSH 터미널과 대화형 프로그램 |
| `desktop_agent/ssh_transport.py`, `guest_runner.py` | 고정 SSH 설정, 원격 명령 응답 검증 |
| `desktop_agent/dashboard_bridge.py` | 실행 이벤트를 SQLite에 기록하고 FTS5 검색 결과를 계획 요청에 첨부 |
| `desktop_agent/step_observer.py` | 실행 중인 단계, 반환된 관찰 결과, 오류를 대시보드로 전달 |
| `dashboard/app.py` | 세션·이벤트·Flag 후보·검증·지식 API |
| `dashboard/static` | 로컬 Three.js 시각화, 1초 상태 조회, 터미널 로그 |

폴더 분석과 `/ctf`는 계획 수락, 명령 시작, 실제 결과를 이벤트로 기록한다. 명령 선택 이유는 `reason`, 다음 행동은 `next_plan`, 출력·오류·종료 코드·소요 시간은 결과 이벤트에 담긴다. 명령 시작 이벤트는 실행기의 기존 pending 저널을 쓴 다음 기록한다. 출력이 불명확하면 pending을 보존하며 자동 재실행하지 않는다. 대시보드 기록 실패는 명령의 성공 여부를 바꾸지 않는다.

완료된 작업의 요약은 지식 테이블에 저장한다. 중지·시간 초과·오류·일시 중지된 작업도 `partial` 지식으로 도구 종류, 실패 원인 분류, 최근 가설과 실패 이유의 짧은 문장을 남긴다. 주소·인증 정보·Flag를 가린 이유 문장만 사용하며 원문 명령·출력·오류 출력은 복사하지 않는다. 실행 ID별로 한 건만 저장하고 자세한 근거는 원본 실행 이벤트에서 확인한다. 후속 목표에 대한 FTS5 키워드 검색 결과는 Codex 요청에 참고 자료로 넣으며 관찰 자료로 취급한다. 현재 유형 식별은 파일 이름·확장자에 따른 Web/Pwn/Rev/Misc 추정이며, 보장된 분류기는 아니다.

Flag는 실제 출력과 일치하고 해당 실행 이벤트 ID가 있을 때만 `candidate`가 된다. 완료된 명령의 종료 코드 0만으로 `verified`가 되지 않는다. 채점기 승인 근거는 별도 `/api/runs/{id}/verification` 호출로만 기록한다. 대시보드에서 임의의 검증 완료 버튼은 제공하지 않는다.

## API

기존 v1 API인 `GET/POST /api/runs`, `GET /api/runs/{id}`, `POST /api/runs/{id}/events`, `POST /api/runs/{id}/validate`, `POST /api/runs/{id}/verification`, `GET/POST /api/knowledge`를 유지한다. `POST /api/runs/{id}/close`와 로컬 UI 큐용 `GET /api/control/state`, `POST /api/control`을 추가했다. 조작 POST에는 홈페이지에 발급한 세션 토큰 헤더가 필요하다. 3D 그래픽은 이 API를 읽기만 하며 명령 실행을 직접 제어하지 않는다.

## 검증과 남은 범위

사진 첨부 경로는 PNG·JPEG·GIF·WebP 최대 2장을 자료 파일·폴더와 함께 받으며, 검증·축소한 사본을 기존 Codex CLI의 공식 `--image` 옵션으로 전달한다. 로컬 합성 사진을 사용한 실제 Codex CLI 시험에서 지배 색을 정확히 읽었고, 사진만 첨부한 FolderAgent 실행도 근거 ID를 포함한 결과를 남겼다. 사용자 실패 기록의 `r2 -q -c 'aaa; pdf @ main'` 출력은 24KB 초과로 과거 실행에 pending을 남겼다. 수정 후 실제 Kali에서 35KB 출력을 받아 처음과 끝을 보존하고 `truncated=true` 및 프롬프트 복귀를 확인했다. 과거 pending을 자동 해제하거나 그 명령을 재실행하지 않는다.

2026-11-19: 사용자가 제공한 실패 저널에서 `timeout 5 nc` 종료 뒤 메뉴 입력이 Bash로 전달된 사실과, 이전 프롬프트 표식이 새 `nc`의 완료로 오인된 사실을 확인했다. 수정된 터미널은 실제 Kali SSH에서 로컬 메뉴에 `1`을 한 번 전달했고, 이미 끝난 프로그램에는 입력하지 않고 `sent=false`를 반환했다. 실제 Codex CLI(`gpt-6-sol`)로 단일 첨부 파일을 읽고 근거 ID와 함께 지정 값을 보고하는 경로도 확인했다. 이 시험은 로컬 훈련 파일을 사용했으며 Dreamhack 문제 풀이·Flag 검증을 뜻하지 않는다.

Kali에서 `msfconsole` 설치를 확인하고 기존 지속 SSH 터미널로 시작했다. 제한된 시험 시간 안에 프롬프트나 `version` 응답이 돌아오지 않아 Metasploit 대화형 후속 명령과 세션 유지는 미검증이다. 시험 SSH PTY는 종료했다.

Dreamhack 명령·GitHub 참고 검색·폴더 없는 대시보드 시작·실제 출력 근거 후보와 매 실행의 동적 Host:Port를 모의 실행으로 확인했다. 2026-11-19 기준 전체 회귀 테스트는 253개 중 244개 통과, 9개 건너뜀이다. 별도 시험에서 CHAT.bat을 다시 열었을 때와 터미널에서 열린 Windows 채팅창으로 옮겼을 때 모두 CLI의 thread.started ID가 같았다. 후속 요청 본문에서 제외한 임의 표식을 모델이 정확히 답했다. Windows 채팅창과 실제 Codex CLI로 임의 표식을 기억시킨 뒤 앱을 다시 열고, 표식을 반복 입력하지 않은 후속 질문에 정확히 답하는 것과 새 작업 후 기록 초기화를 확인했다. 대화형 입력의 단일 Enter 처리, 거부된 계획의 재계획, Dreamhack 후속 질문의 기록 전달, 선택 폴더의 업로드 저널도 시험했다. 실제 Kali SSH 연결과 사용자가 선택한 문제 폴더의 `deploy/prob`, `deploy/prog.bin` 전송·해시 검증을 확인했다. Kali에서 로컬 테스트 메뉴에 입력 한 줄을 보내 결과를 수집했다. 이전에 제공된 `host3.dreamhack.games:11872`에 대한 이 개발 환경의 TCP 연결은 거부되었다. `MTaquitous` 이름의 GitHub 저장소 검색은 0건이었고, 일반 Pwn 자료 3건을 별도 표시해 받았다. 실제 Dreamhack 인스턴스의 취약점 검증·flag 읽기는 미실시다.


`PYTHONUTF8=1`을 설정하고 `py -3 -m unittest discover -s tests -v`, `py -3 -m compileall -q app.py bootstrap.py desktop_agent dashboard`를 실행한다. 2026-11-18 로컬 회귀 테스트 총 138개 중 129개가 통과했고 9개를 건너뛰었다. SQLite FTS5, 실행 이벤트, 후보와 검증 분리는 모의 결과로 검증했다. Chrome에서는 합성 이벤트로 노드 상태와 상세 출력이 갱신되는 것을 확인했다. 320·390·1440px 뷰포트에서 장치 이름표 8개와 화면 너비를 확인했다.

연동 수정 후 회귀 테스트는 총 144개 중 135개 통과, 9개 건너뜀이다. 임시 DB를 사용해 Windows 작업창의 실제 `/점검`에서 이벤트 6개를 확인했다. 이어 실제 Codex CLI와 로컬 파일 읽기로 임시 파일의 지정 값을 보고한 작업은 실행 저널과 같은 ID로 이벤트 13개를 남겼다. 별도 Chrome 시험에서는 계획만 고정하고 실제 폴더 실행기가 파일을 읽도록 했다. 이미 열려 있던 WebGL 대시보드가 새 실행으로 전환됐고 Windows 노드에서 파일 이름과 본문이 일치했다. 실제 Kali SSH 세션, Metasploit, CTF 채점까지 이어지는 실행은 미검증이다.

최종 확인에서는 Chrome의 대시보드를 먼저 열고 Windows 작업창에 파일 읽기 목표를 입력했다. 실제 Codex CLI가 계획한 읽기 결과에 임의로 생성한 장비 라벨이 포함됐고, 브라우저의 Windows 노드 상세와 최종 실행 저널 모두 같은 값을 표시했다. 이때 Kali 노드는 대기 상태였다. [실제 실행 캡처](topology-live-file-check.png)

## 2026-11-21 Dreamhack 실제 실행 검증

사용자가 시작한 `host3.dreamhack.games:17677`의 MTaquitous 인스턴스에서 선택한 문제 파일과 참고 PDF를 읽고 실제 Kali SSH 실행기로 풀이를 진행했다. `ctf_max_seconds=0`, `ctf_max_steps=0`으로 전체 시간·단계 상한 없이 78개 행동을 수행했고, Codex CLI `gpt-6-sol`의 동일 대화 ID를 79개 계획 턴에 사용했다. 두 지속 Kali 터미널에서 로컬 원본 바이너리 분석과 원격 연결을 이어갔다.

실제 원격 출력에서 MTE 실패, 코드 페이지 alias, `MARKER` 실행, `system("cat flag")`의 `DH{…}` Flag 후보 출력을 차례로 관찰했다. 처음에는 코드 페이지를 254바이트 짧게 다시 써 VM이 중단됐고, 4096바이트 전체를 보존한 뒤 원격 marker와 Flag 후보가 출력됐다. 최종 명령에는 Flag 문자열이 하드코딩되지 않았으며, 후보는 현재 인스턴스의 소켓 출력과 실행 기록 ID로 연결돼 있다. **Dreamhack 플랫폼에 후보를 제출해 정답 승인을 받는 시험은 하지 않았다.** 대시보드는 실행 이벤트 406건, 완료 상태, 미검증 Flag 후보를 기록했고, 지식베이스에는 후보·근거 이벤트·검증 상태를 저장했다. 실행 기록은 `%LOCALAPPDATA%/JevDesktopAgent/runs/47f16ee7-9909-4db1-9b8c-ec1068eac284`에 있다.

이후 회귀 검증은 Windows 기본 실행과 Python UTF-8 모드에서 모두 339개 테스트 통과, 9개 건너뜀 및 `compileall` 통과다. 테스트 파일의 UTF-8 읽기를 명시해 기본 CP949 환경에서도 같은 결과를 확인했다. Metasploit 대화형 후속 명령과 Dreamhack 플랫폼 채점은 이 시험에서 검증하지 않았다.
[브라우저에서 CTF 에이전트 시작하기](CTF_AGENT_USAGE.md)

