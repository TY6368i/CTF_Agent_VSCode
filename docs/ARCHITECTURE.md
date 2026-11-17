# Codex CLI 연결판의 구현 계약

## 작업 공간 UI와 설정

기본 명령 입력은 하나로 유지하고 왼쪽 바로 가기와 오른쪽 설정 패널을 추가했다. 오른쪽 패널은 Kali SSH 사용자·IP·포트, `/웹점검`의 HTTPS 도메인, 공통 작업 시간 제한을 함께 검증한 뒤 비밀이 없는 `settings.json`에 저장한다. 현재 작업은 큐에 넣을 때 복사한 설정을 계속 사용하므로 실행 중 설정을 변경해도 SSH 목적지나 웹 대상이 바뀌지 않는다. 다음 작업에서만 새 설정을 읽는다. 웹 URL은 기존 `target_url` 계약에 따라 한 HTTPS 도메인의 루트로 제한한다. 사용자 키와 Codex 인증 저장 방식은 변경하지 않는다.

## 후속 개발: CTF 목표 규격

`desktop_agent/goal_spec.py`는 이름이 정해진 후보가 인용된 실제 터미널 출력에 있는지만 검사한다. Ignite는 user/root 두 후보와 최소 두 근거 ID를 요구하는 기존 조건을 이 공통 검사에 연결했다. `/ctf <IP> <문제내용>`은 ctf-plan/v1로 다른 TryHackMe 실습의 한 문항을 최대 20분·60단계 시도한다. 사용자 시작 10/8 IP 한 대만 대상으로 하고, 고정된 Kali SSH 목적지·키·서버 지문 및 두 지속 터미널을 재사용한다. 계획 응답은 파일과 ID를 검증하고, 명령·입력 전에 pending을 기록한다. 불명확한 결과·중단은 재실행하지 않는다. done은 인용한 실제 출력에 답 후보가 있을 때만 수용하며 플랫폼 정답 승인은 별도다. 첨부 파일과 여러 문항, 범용 성공률은 아직 검증되지 않았다. 웹 분석의 다음 구현·수용 기준은 `docs/NEXT_STAGE.md`에 기록한다.

같은 앱 실행 중 `/계속 <추가 질문>`은 직전 `/ctf` 세션의 문제·관찰·결과를 읽어 새 ctf-plan/v1 세션의 previous 자료로 전달한다. target_ip는 직전 세션과 동일하며 pending이 있으면 새 실행을 만들지 않는다. 기존 터미널을 복원하거나 이전 명령을 재전송하지 않는다. 이전 출력의 근거 ID도 후보 검증에 사용할 수 있지만 플랫폼 승인을 뜻하지 않는다. 앱 재시작 후 자동 복구는 구현하지 않았다.

## 추가: `/웹점검` 읽기 경로

UI가 정확히 한 개의 HTTPS 도메인을 받으면 `WebAudit`가 고정된 Kali SSH를 통해 두 작업을 순서대로 실행한다. 첫 작업은 도메인의 TCP 80·443 포트에 한한 `nmap`; 둘째는 고정된 `web_probe.py`가 같은 도메인의 공개 페이지·JS를 읽고 해당 코드에서 발견한 Supabase 프로젝트에만 `select=id&limit=1`을 보낸다. 모델이 명령 문자열을 만들지 않고, 응답 본문의 행 값·공개 키를 결과에 포함하지 않는다. 단계별 pending과 SSH 응답 ID 검증은 기존 전송 계약을 재사용한다. 값이 있는 200 응답만 행 노출의 근거이며 200 빈 배열이나 503은 권한 판정으로 해석하지 않는다. 서버 응답이 지시처럼 보여도 작업 경로를 넓히지 않는다.

## 추가: `/무결성점검` 단일 기록 경로

소유한 `capstone12.duckdns.org`와 배포 JS에 명시된 Supabase 프로젝트의 조합에만 허용한다. 고정된 원격 Python 코드가 공개 클라이언트 키를 메모리에서 읽고 합성 `captcha_sessions` 행을 한 번만 POST한다. 생성 UUID·표식을 먼저 pending에 기록하며, HTTP 응답이 불명확한 경우 pending을 남겨 재시도를 막는다. HTTP 201은 요청 수용만 입증하고 관리자 화면의 표식 조회를 별도로 요구한다. `service_role` 키·기존 행 읽기·행 수정·삭제·관리자 호출은 하지 않는다.

작성: 2026-10-11. 이 문서는 v5 전체 제품의 완료 선언이 아니라, 이번 Codex 연결 구현과 후속 개발 경계를 정의한다.

## 변경 목적

v4.2는 GPT 웹 입력창·탭·다운로드와 Playwright 수명 관리에 의존했다. 이번에는 공식 Codex CLI를 자식 프로세스로 호출하고 JSON Schema에 맞는 응답 파일을 받는다. 화면 정보의 출처, Jev 후보 선택, 물리 입력과 후조건 검증은 기존 계층을 재사용한다.

## 실제 실행 순서

1. UI에서 목표를 받아 1,200초 이하의 공통 RunBudget을 시작한다.
2. CLI 버전과 인증 상태를 확인한다. 최초 로그인 자체는 공식 로그인 절차에서 사용자가 완료한다.
3. 로컬에서 발견한 앱 카탈로그만 Codex에 주고 app_id 하나를 받는다. unsupported이면 실행하지 않는다.
4. 로컬 실행 경로로 필요한 앱을 시작한다. Kali는 VBoxManage가 반환한 등록 VM UUID로 시작한다.
5. Windows 관찰을 구조화해 desktop-request/v2를 만든다.
6. CodexPlanner가 CLI에 읽기 전용 실행과 출력 스키마를 요청한다.
7. response.json을 엄격하게 검증하고 accepted.json에 기록한다.
8. 현재 관찰에서 후보를 만들고 Jev Choice를 호출한다.
9. 후보와 현재 창을 검증하고 행동 전에 저널을 저장한다.
10. 행동 후 새 관찰로 후조건을 검사한다. 막히거나 계획이 끝났을 때 Codex에 재계획/전체 목표 검토를 요청한다.

## Codex 호출의 의미

`codex exec --sandbox read-only --skip-git-repo-check -c forced_login_method="chatgpt" -c model_provider="openai" --output-schema <schema> --output-last-message <response> --model gpt-6-sol -`

- 이 예시의 파일 경로는 프로그램이 생성한 절대 경로다. 사용자가 명령을 직접 만들지 않는다.
- cwd는 이번 작업의 요청 폴더다. 비 Git 데이터 폴더이므로 저장소 확인만 생략한다. 샌드박스나 승인 규칙을 끄는 옵션은 사용하지 않는다.
- UTF-8 프롬프트는 stdin 파일로 전달한다. 한글·공백·셸 기호가 명령 문자열로 해석되지 않는다.
- v5.0.1은 Windows에서 `codex.exe`를 우선 탐색한다. npm 실행 파일은 `node.exe` + 설치된 `codex.js`로 연결하며 확장자 없는 POSIX 스크립트를 직접 실행하지 않는다. 연결 점검은 실제 프로세스 시작 전에 `diagnostics/launcher.json`을 남긴다. 버전 확인이 실패하면 로그인 점검과 모델 호출을 진행하지 않는다.
- 읽기 전용은 Codex 로컬 파일 변경의 제한이다. 모든 외부 도구의 무해성을 보장한다고 주장하지 않는다. 사용자 Codex의 연결 도구와 조직 정책은 별도 설정이며, 계획 프롬프트는 도구 사용 없이 JSON만 반환하도록 지시한다.
- API 키 로그인으로 자동 대체하지 않는다. CLI 자체의 정상 인증이 필요하다.
- 구조화 출력은 응답 형식의 제약이다. 잘못된 의미의 계획을 막기 위해 앱 범위·행동 종류·요청 ID·실시간 후보·실제 결과를 프로그램에서 다시 검사한다.

## 상태와 파일

Codex 요청 상태: started → received 또는 failed. received는 JSON 파일을 받았다는 뜻이며, 실행 승인이나 작업 성공이 아니다. accepted.json은 프로그램의 계약 검증을 통과한 계획이다.

행동 상태: attempted → input_requested → verified/unverified. 입력과 Enter는 실행 전 pending에 남는다. 중단·실패 후 결과가 불명확하면 재시도하지 않는다.

작업 상태: completed, needs_user, stopped, timeout, paused, error. 최종 result.json에는 종료 이유와 폴더를 기록한다. completed도 서버 전달이나 서비스 접수 보장이 아닌 관찰 후조건의 확인이다.

## 준비된 것과 남은 것

| 기능 | 이번 상태 |
|---|---|
| Codex CLI 계획 파일 | 구현, 모의 CLI와 실제 자식 프로세스로 검증 |
| 한 개 입력창 | 구현, 실제 Windows UI 시험 필요 |
| 카카오톡·메모장 설치 앱 선택/실행 | 구현, 사용자 PC의 설치 변형 확인 필요 |
| Jev API 선택 | 기존 구현 재사용, 최신 공식 계약 확인, 실제 키 호출 미실시 |
| VirtualBox 등록 Kali VM 시작 | 구현, 실제 VirtualBox 시험 필요 |
| Kali SSH 명령 실행 | v5.1 구현, 실제 Linux 실행기와 모의 SSH/계획 루프로 검증; 실제 SSH 통합 시험은 환경 제약으로 미완료 |
| Linux GUI 전체 접근성 | 미구현 |
| URL 자료·로컬 첨부 수집/분석 | 미구현 |
| CTF 자동 취약점 공격·flag 획득 | 이번 범위에서 제외 |
| 최대 20분 시간 예산과 결과 보고 | 구현. 동기 네이티브 호출의 강제 종료까지 보장하지 않음 |
| 사용자 PC 종단 간 성공 | 미검증 |

## 다음 개발을 연결하는 방법

게스트 실행기를 확장할 때 Windows GUI action에 임의 셸 문자열을 넣지 않는다. 별도의 게스트 연결/관찰/실행 계약을 만들고 작업 ID·중지·기한·명령 결과/파일 근거를 제어기에 반환한다. UIA가 Linux 전체 요소를 제공한다고 가정하지 않는다.

자료 입력은 URL 또는 설명+PC 파일 경로라는 인터뷰 결과를 유지한다. 실제 자료 수집·호스트 첨부 파일 이동을 구현하기 전에는 자연어로 해당 목표를 입력할 수 있다는 이유로 지원된다고 표시하지 않는다.

사용자가 허용한 실행 중 PC 독점 사용, 명령창 하나, Jev 직접 API, Codex 계획, 관찰 후 검증을 앞으로도 유지한다. 처음부터 어떤 문제든 해결한다고 보장하지 않고 지원 범위와 실제 실패를 기록한다.

## v5.1의 독립된 Kali 경로

앱 카탈로그에는 SSH 설정이 있는 경우에만 kali_ssh가 추가된다. Codex는 터미널/CLI/파일 작업에 이를 우선 선택한다. GUI용 desktop-plan/v2 계약은 변경하지 않는다. GUI 후보 선택에는 Jev를 사용하고 구조화된 SSH 명령 실행에는 Jev를 호출하지 않는다.

VM 준비는 등록 목록에서 확인한 UUID에 한정한다. SSH 작업은 VM 창 발견을 기다리지 않으며, 새로 부팅했을 때 TCP 포트 준비만 기다린 뒤 인증 점검한다. TCP 준비 재확인은 실제 작업 명령의 재시도가 아니다.

### 메시지 계약

- kali-command-request/v1: session_id, request_id, 사용자 goal, probe로 얻은 observation, 최근 12개 실행 history, command_timeout_limit. 계획 입력에는 각 stdout의 마지막 6,000자와 stderr의 마지막 2,000자까지 포함하고 잘림 여부를 명시한다. 원본 결과는 기록에 남긴다.
- kali-command-plan/v1: schema, session_id, request_id, status(run/done/need_user), reason, argv, cwd, timeout_seconds, evidence. 모든 필드 필수이며 여분 필드는 거부한다.
- run: 비어 있지 않은 인자 배열, 절대 POSIX cwd, 1~120초, evidence=[].
- done/need_user: argv=[], cwd="", timeout_seconds=1. done에는 실제 성공 명령의 ID가 필요하고 마지막 명령도 성공해야 한다. 근거 ID 검증은 의미상 목표 달성의 완전한 증명이 아니다.
- SSH 실행 요청: id, argv, cwd, timeout_seconds. 코드와 분리해 JSON 표준입력으로 전달한다.
- SSH 응답: id, argv, cwd, returncode, stdout, stderr, timed_out, output_limited, error, elapsed_seconds. 요청과 ID·인자·경로를 비교하고 자료형을 검사한다.

### 실행과 실패

계획 검증 → pending 저장 → SSH 호출 한 번 → 응답 검증 → history 추가 및 pending 해제 → Codex의 다음 판단 순서다. 반환 파일 전체를 제한 크기 안에서 읽으며 로그 꼬리 부분을 JSON으로 오인하지 않는다. 동일 명령의 연속 실행, 완료 근거 조작, 과거 요청 ID는 거부한다.

명령은 shell=False 인자 배열로 Kali에서 실행된다. 명시적인 bash/python 스크립트 요청까지 금지하는 보안 샌드박스는 아니다. 사용자 범위·민감 정보 지시는 계획 프롬프트에 포함하지만 모델의 의미 판단 오류까지 차단한다고 주장하지 않는다. SSH 목적지는 모델이 바꾸지 못한다.

독립된 cwd와 닫힌 stdin, PTY 없음, 명령당 최대 120초·출력 합계 24,000바이트다. 제한 도달 시 프로세스 그룹을 정리한다. 로컬 중지/네트워크 단절 시 응답이 없으면 pending을 유지한다. 원격 명령이 자체 제한 시간까지 남아 실행될 수 있으며, 분리된 서비스나 이미 발생한 외부 효과까지 종료·취소하지 않는다.

SSH 호스트 키 검증을 생략하지 않으며 -F none으로 사용자 SSH config의 임의 확장을 차단한다. 사용자 기본 known_hosts와 설정된 키를 사용한다. 비밀번호는 저장하지 않는다. 보조 코드는 연결마다 전송하며 Kali에 영구 패키지를 설치하지 않는다.

## v5.1.1 결과 설명 검증

reason은 사용자에게 표시하는 보고문으로, 최대 12000자와 CR/LF/TAB을 허용한다. ID·경로에는 기존 단일 행 검증을 유지한다. 보고문을 셸 코드로 해석하지 않는다. 검증 실패는 validation-error.json에 단계·이유·실행 이력 개수·pending을 남기고 자동 재실행하지 않는다. SSH 로그인과 VM GUI 로그인은 별개이며 후자는 미구현이다.

## v5.2 폴더 분석 경로 — 최신 요구

사용자가 선택한 폴더의 문제 자료/문서를 Windows에서 먼저 읽고, 필요한 파일만 Kali로 전송하여 SSH 명령을 실행한다. `folder_workspace.py`는 제한된 로컬 읽기, `folder_agent.py`는 folder-plan/v1 검증과 반복, `attachment_upload.py`/`guest_upload.py`는 청크 전송과 해시 대조를 담당한다. 이 경로는 Jev를 호출하지 않는다. 기존의 첨부 미지원 문구는 v5.1의 기록이다.

목표 달성 또는 시간/횟수 한도까지 반복한다. 종료 코드와 근거 ID만으로 의미적 정답을 보장하지 않는다. 파일/출력은 관찰 데이터이며 지시가 아니다. 모델 접근 제한을 우회하지 않는다. 새 기능에 UIA/AT-SPI/지속 PTY/이미지 OCR 구현이나 공격 자동화 성능을 주장하지 않는다. Windows 임의 셸 실행을 추가하지 않는다. SSH 목적지·계정은 사용자 설정에 고정한다. 중단 중 pending을 보존하고 자동 재시도하지 않는다.
