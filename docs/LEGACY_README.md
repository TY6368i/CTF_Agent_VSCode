# CTF Agent — Ignite 실습 + 웹 읽기 점검 + 폴더 분석

## 웹 읽기 점검 (추가 기능)

`/칼리설정 kali@<Kali SSH IP>`와 `/칼리점검`을 마친 뒤 다음 명령을 입력합니다.

```text
/웹점검 https://capstone12.duckdns.org
```

이 경로는 Codex 모델 호출 없이 등록된 Kali SSH에서 **고정된 읽기 절차**를 수행합니다. 지정한 HTTPS 도메인의 80·443번 포트만 `nmap`으로 짧게 확인하고, 첫 페이지와 같은 도메인의 자바스크립트 최대 3개를 읽습니다. 공개 코드에서 같은 출처의 API 경로, Supabase 함수·테이블 이름 후보를 추출하지만 이 후보를 임의로 호출하지는 않습니다. 공개 코드에 Supabase 프로젝트 URL과 공개 클라이언트 키가 함께 있으면 `captcha_sessions`, `captcha_pointer_batches`, `captcha_attempts`에서 `id` 한 행만 익명 조회합니다. 행 값과 키는 보고하지 않고 HTTP 상태와 행이 노출됐는지만 저장합니다. 다른 호스트의 페이지나 스크립트로 이동하지 않습니다. 발견된 Supabase 호스트는 프로젝트 연결 여부를 확인하기 위한 예외입니다.

`/로그`의 새 실행 폴더에 `web-findings.json`, `web-audit-session.json`, 단계별 SSH 요청·응답, `result.json`을 남깁니다. `nmap`이 Kali에 없으면 포트 상태를 확인할 수 없어도 HTTP 점검은 계속합니다. 조회 결과가 모두 200 빈 배열이면 점검 자체는 `completed`이며 `assessment`는 `no_anonymous_row_observed`입니다. 이 응답만으로 RLS 차단과 빈 테이블을 구분할 수 없습니다. 503·연결 오류는 `inconclusive`로 처리합니다. 공개 키를 발견한 것과 관리자 권한 획득은 별개입니다. Kali가 인터넷에 접근할 수 있어야 하며, Windows/실제 Kali와 대상 사이트를 통한 종단 간 실행은 아직 시험하지 않았습니다.

이 버전은 자동 취약점 탐색 전체나 로그인/권한 상승을 수행하지 않습니다. `nmap`도 모든 포트를 훑지 않고 지정한 도메인에만 한 번 실행합니다. `/웹점검`은 DB를 변경하지 않습니다.

## 운영 사이트 기록 무결성 점검

소유 사이트의 익명 기록 입력이 검증되지 않은 reCAPTCHA 성공 주장을 수용하는지 확인하려면 다음 명령을 한 번 실행합니다.

```text
/무결성점검 https://capstone12.duckdns.org
```

이 명령은 위 주소와 배포된 자바스크립트 속 Supabase 프로젝트 호스트를 대조하고, `captcha_sessions`에 `action=submit`, `recaptcha_ok=true`, `recaptcha_score=1.0`, `recaptcha_hostname=audit.invalid`인 **표식 있는 행 한 건**을 익명 키로 제출합니다. 요청에 실제 인증 토큰은 넣지 않습니다. 결과에는 공개 키나 기존 DB 행을 기록하지 않습니다. HTTP 201 등이 나와도 관리자 화면에서 `record_id` 또는 `meta.audit_marker`를 찾아 실제 저장을 확인해야 합니다. 테스트 행은 연구 집계에서 제외하세요. 사용자가 관리자 화면에서 증거를 확보한 뒤 이 ID 하나만 삭제하면 정리할 수 있습니다.

`web-integrity-session.json`의 `pending`과 `web-integrity-result.json`에 실행 상태를 기록합니다. 연결이 끊겨 응답이 불명확하면 같은 명령을 바로 다시 보내지 않고 행 ID를 관리자 화면에서 먼저 확인하세요. 재실행하면 표식이 다른 새 행을 한 건 더 만들 수 있습니다. 익명 입력은 기존 RLS 정책에서 허용하므로, 수용 자체는 RLS 우회가 아닙니다. 인증되지 않은 클라이언트의 성공·점수 주장이 기록되며 이 기록을 신뢰하는 통계나 판정이 있다면 무결성 문제입니다. 실제 CAPTCHA 인증 우회나 관리자 권한 상승은 이 테스트의 결과가 아닙니다.

## TryHackMe Ignite 모드

이 모드는 사용자가 **직접 시작한 Ignite 실습 머신**의 현재 IP를 받아, Codex CLI가 한 단계씩 계획하고 Kali의 SSH 터미널 결과를 읽으며 다음 단계를 선택합니다. 고정 풀이 순서나 플래그를 코드에 넣지 않았습니다. 첨부된 이전 실행 로그는 유용한 구조 참고 자료이며, `agent0.py` 원본 코드는 포함되어 있지 않았습니다.

1. TryHackMe [Ignite](https://tryhackme.com/room/ignite)에서 실습 머신을 시작하고, Kali가 같은 TryHackMe 실습망/VPN에 연결됐는지 확인합니다. **Kali의 SSH IP와 Ignite 대상 IP는 다릅니다.**
2. Windows에서 압축을 새 폴더에 풀고 `START.bat` 실행, 필요한 경우 `LOGIN_CODEX.bat`으로 로그인합니다. 기존 `/칼리설정 kali@<Kali SSH IP>`와 `/칼리점검`이 정상이어야 합니다.
3. 입력창에서 `/ignite <TryHackMe 화면에 현재 표시된 10.x.x.x 대상 IP>`를 입력합니다. 예전 로그의 IP를 그대로 재사용하지 마세요. 최대 20분 동안 Codex가 정찰·서비스 분석·실습 취약점 검증·후속 명령을 결정합니다.
4. `terminal1`, `terminal2` 두 SSH 세션을 유지해 대화형 도구/리스너와 별도 명령을 함께 다룰 수 있습니다. 명령·입력·출력과 작업 ID는 `ignite-session.json`에 기록합니다. F8 또는 `/중지`로 새 단계를 멈춥니다.
5. user/root 플래그의 **후보와 관찰한 출력 근거**를 둘 다 얻었을 때만 완료로 보고합니다. 정답란 제출과 TryHackMe의 정답 승인은 사용자가 확인합니다. 20분·단계 한도·SSH 오류면 가능한 진행 상황을 로그에 남기고 중단합니다.

Codex가 `This content was flagged for possible cybersecurity risk` 또는 `access_programs.cyber` 오류를 반환하면 앱은 **접근 제한**으로 표시하고 더 진행하지 않습니다. 이는 계정의 서비스 정책 응답으로, SSH/VPN 재설정이나 프로그램 수정으로 해제되지 않습니다. `/칼리점검` 성공은 SSH 연결만 확인합니다. Ignite 전용 경로는 자연어 목표 대신 `/ignite <현재 실습 IP>`로 시작하지만, 같은 서비스 정책이 적용됩니다. 허용된 계정 접근 상태는 공식 설정에서 확인하세요.

Ignite 계획의 대기 시간 필드에 0이나 상한 초과 값이 와도 실행기는 안전한 범위(대기 1~60초, 출력 유휴 1~8초)로 조정해 기록합니다. 명령·터미널·행동은 바꾸지 않습니다. 다른 응답 형식이 잘못되면 요청 폴더의 `validation-error.json`에 문제가 된 필드의 길이/값을 기록하고 중단합니다. 이미 오류로 종료한 과거 실행을 자동으로 재개하지 않습니다.

이 빌드는 Codex 계획 요청에 `--model gpt-6-sol`을 명시합니다. 기존 `%LOCALAPPDATA%\JevDesktopAgent\settings.json`의 `codex_model`이 비어 있어도 적용되며, 다른 값이 명시돼 있다면 그 값을 유지합니다. 실행 로그에서 `Codex 요청 모델`을 확인하세요. GPT-6 Sol은 공식 문서상 Daybreak Blue와 함께 사용 가능한 모델이지만, ChatGPT 로그인 기반 Codex CLI의 실제 모델 이용 가능 여부와 사이버 접근 권한은 계정에 달려 있습니다. 모델만 바꿔서 이미 차단된 요청이 허용되지는 않으며, 차단되면 자동 재시도 없이 중단합니다. 이 앱은 Responses API의 `access_programs.cyber` 값을 직접 설정하지 않습니다.

Codex CLI와 Kali SSH가 분리되어 있고, Codex에는 JSON 계획만 요청합니다. Windows 셸에 모델 명령을 끼워 넣지 않습니다. 터미널 내 명령은 등록된 Kali 사용자 권한으로 실행되며 격리 샌드박스가 아닙니다. 대상 범위는 프롬프트의 실습 IP 제한과 사용자의 Kali 환경 설정에 의존하므로 대상의 네트워크 격리를 별도로 유지하세요. SSH 연결이 끊긴 뒤 이미 실행된 외부 효과나 분리된 프로세스까지 자동으로 취소·복구하지는 않습니다. 중단·불명확한 결과에는 `pending`을 남기고 자동 재시도하지 않습니다.

이 환경에서는 모의 계획 및 로컬 Bash 터미널의 입출력·중단·근거 검사만 확인했습니다. 실제 Windows, 사용자 Codex 계정, Kali SSH, TryHackMe 머신의 종단 간 성공은 시험하지 않았으며 현재 문제의 플래그를 보장하지 않습니다. 반복 분석으로 실패하면 해당 실행의 `result.json`, `ignite-session.json`과 최근 요청 폴더를 확인하세요. 개인 키·토큰·실습 정답은 프로젝트에 넣지 마세요.

---

# 기존 v5.2 — 폴더 자료 분석 + Codex CLI + Kali SSH

## 이번 버전 사용법

1. ZIP 전체를 새 폴더에 풀고 `START.bat`을 실행합니다. 기존 Codex 로그인과 SSH 설정을 재사용합니다.
2. 입력칸에 `/폴더`를 입력해 폴더를 선택하거나 `/폴더 C:\CTF\sample`처럼 경로를 입력합니다. 선택 폴더는 프로그램을 닫을 때까지 유지됩니다. `/폴더해제`로 해제합니다.
3. 예: `선택한 폴더의 문제 설명과 자료를 분석해 줘. Windows에서 먼저 읽고 Linux 도구가 필요한 경우 Kali에서 확인한 뒤 근거와 결론을 정리해 줘.`
4. Kali가 필요할 때 기존 `/칼리설정 kali@IP`, `/칼리점검` 설정을 사용합니다. SSH 키·서버 지문 등록은 기존 방식입니다.
5. F8 또는 `/중지`로 중단합니다. `/로그`에서 결과와 `folder-session.json`을 확인합니다.

새 폴더 경로는 Jev 없이 동작합니다. 파일 목록과 선택하여 읽은 내용은 Codex CLI를 통해 모델 서비스에 전달됩니다. 관련 자료만 모은 작업 폴더를 선택하세요. Windows에서는 파일 추출·읽기만 하며 모델이 만든 셸 코드를 실행하지 않습니다. 도구 실행이 필요하면 등록된 Kali 계정에서 실행합니다. 기존 GUI 경로는 호환 목적으로 남아 있으며 논문 및 새 폴더 기능의 범위에는 포함하지 않습니다.

## 구현 범위와 한계

- UTF-8/CP949 텍스트, DOCX 본문, PDF 텍스트, ZIP 목록, 바이너리 앞부분 hex. 이미지 OCR·HWP 본문 해석·압축 자동 해제는 이번 폴더 기능에 없습니다. PDF 스캔본은 추출 텍스트가 없을 수 있습니다.
- 폴더당 최대 500개 파일/1,000개 디렉터리, 파일당 8 MiB, 읽기당 12,000자. 링크·정션은 제외합니다. 다음 문자 위치를 지정해 이어 읽을 수 있습니다.
- 필요한 파일만 Kali 임시 디렉터리 `/tmp/ctf-attachment-<ID>/`로 전송하고 SHA-256을 대조합니다. 여러 파일은 각기 별도 디렉터리에 위치합니다. 이름이 같은 기존 파일을 덮어쓰지 않습니다. 중단된 부분 파일은 자동 재사용/삭제하지 않습니다.
- 작업 중 원본 폴더를 수정하지 마세요. 로컬 읽기 보호는 악의적인 동시 파일 교체에 대한 운영체제 수준 격리 기능은 아닙니다.
- Kali 명령은 독립 실행입니다. 지속형 PTY, 대화형 비밀번호, VM 데스크톱 자동 로그인은 지원하지 않습니다.
- 목표·실제 결과·근거 ID를 연결해 반복합니다. 전체 시간은 최대 20분이며 설정의 계획/행동 한도에 먼저 닿을 수 있습니다. 기존 설정은 보존됩니다. `max_plans`는 1~20, `max_actions`는 1~100입니다.
- `completed`는 관찰 결과에 근거한 모델의 목표 판단이며 플랫폼 정답 인증이나 모든 CTF 문제 해결을 보장하지 않습니다.
- 인증/정책/접근 제한 오류는 보고하고 중단합니다. 제한을 우회하는 재작성·모델 전환·자격 증명 대체 기능은 없습니다.

## 검증

Linux 개발 환경에서 전체 104개 테스트 중 103개 통과, 선택적 실제 SSH 통합 테스트 1개 미실행. 새 폴더 시험 7개는 경로 이탈/링크/크기 제한, 로컬 분석 시 SSH 미접속, 과거 ID/잘못된 근거 거부, 실제 게스트 파일 청크 조립·해시 확인, 중지를 검사했습니다. 모의 Codex 응답 및 Linux 파일 실행 시험이며 사용자 Windows·Codex 계정·실제 Kali VM에서의 종단 간 시험은 아직 수행하지 않았습니다.

---
아래는 기존 v5.1.1 기능 기록입니다. 새 폴더 기능은 위 설명을 우선 적용합니다.

# Jev Desktop Agent v5.1.1 Preview — Codex + Kali SSH

사용자는 명령 입력창 하나에 목표를 입력합니다. Codex CLI가 다음 행동을 계획하고, 프로그램이 실행 결과를 받아 다시 계획하는 과정을 반복합니다.

- **Kali 명령·파일 작업:** SSH로 등록된 계정에서 실행하고 표준출력, 표준오류, 종료 코드를 받습니다. `ifconfig` 전용이 아니며 설치된 CLI 도구와 스크립트를 실행할 수 있습니다.
- **Windows 화면 작업:** 기존 UIA·Win32·OCR 관찰 → Jev 후보 선택 → 입력 → 재관찰 경로를 사용합니다.
- Codex 연결은 공식 CLI와 ChatGPT 로그인입니다. GPT 웹을 클릭하지 않으며 OpenAI API 키를 직접 요구하지 않습니다. GUI 작업의 Jev API는 별도입니다.

현재는 개발판입니다. SSH 명령 실행 기능 추가가 CTF 자동 풀이, 모든 Linux GUI 조작 또는 임의의 자연어 목표 달성을 보장하지는 않습니다.

## v5.1.1 수정과 로그인 구분

Kali의 SSH 계정 로그인과 VM 창의 데스크톱 로그인은 별개입니다. 이 버전은 SSH 키로 계정에 접속해 명령을 실행하며, **VM 로그인 화면에 사용자명·비밀번호를 입력하는 기능은 아직 없습니다.** VM 창이 로그인 화면에 머물러 있어도 SSH 명령은 실행될 수 있습니다.

v5.1의 결과 설명 검증이 정상적인 줄바꿈/탭 또는 2000자 초과 설명까지 거부하는 결함을 수정했습니다. 결과 설명에는 최대 12000자와 줄바꿈/탭을 허용하고 명령·경로·ID의 검증은 유지합니다. 계획 검증 실패는 `validation-error.json`에 기록하며 이미 실행한 명령을 반복하지 않습니다.

사용자 화면의 ifconfig 출력과 일치하는 실행 후 보고 실패 경로를 모의 응답으로 재현해 수정했습니다. 해당 화면만으로 실제 Codex 응답의 어느 필드가 잘못되었는지까지 확정할 수는 없습니다. 같은 오류가 남으면 최신 요청의 response.json과 validation-error.json으로 구분합니다.

## 기존 사용자가 이번 버전을 실행하는 방법

1. 실행 중인 이전 프로그램을 닫고 ZIP 전체를 **새 폴더**에 압축 해제합니다.
2. `START.bat`을 실행합니다. 창 제목에 **v5.1.1**이 표시되는지 확인합니다. 같은 Windows 사용자라면 기존 Codex 로그인과 Jev 키를 재사용합니다.
3. Kali에서 SSH 서비스가 실행 중이고, Windows에서 SSH 키 인증 접속까지 성공했다면 프로그램 입력칸에 다음을 한 번 입력합니다.

```text
/칼리설정 kali@172.30.1.33
```

위 IP는 이번 사용자 환경의 예시입니다. VM의 IP가 바뀌면 새 IP로 같은 명령을 입력합니다. 포트가 22가 아니면 `/칼리설정 kali@IP 2222`처럼 끝에 포트를 붙입니다.

4. 같은 입력칸에서 연결을 확인합니다.

```text
/칼리점검
```

계정, 홈 경로, Linux와 Python 3 실행을 확인합니다. 이 점검은 Codex나 Jev 모델을 호출하지 않습니다.

5. 같은 입력칸에 목표를 입력합니다.

```text
칼리에서 ifconfig 실행하고 결과 보여줘
```

추가 예시:

```text
칼리의 현재 작업 경로와 그 안의 파일 목록을 알려줘
칼리 홈 폴더에 있는 example.txt의 내용을 읽어줘
칼리 홈 폴더에 hello.txt를 만들고 안녕이라고 쓴 다음 내용을 확인해줘
칼리의 Python 버전을 확인해줘
```

파일 경로가 불명확하면 실제 목록을 확인한 뒤 다음 단계를 판단합니다. 없는 파일을 있다고 가정하지 않습니다. 모델의 판단 오류나 환경 제약으로 중단될 수 있으며 그때의 출력과 이유를 기록합니다.

## 처음 설치하는 경우

Windows 10/11, Python 3.11 또는 3.12, Codex 사용이 가능한 ChatGPT 계정이 필요합니다. 화면 조작에는 Windows 한국어 OCR과 TypeSafe API 키도 필요합니다.

1. Codex CLI가 없다면 `INSTALL_CODEX.bat`을 실행합니다. 이 설치 방식에는 Node.js와 npm이 필요합니다.
2. `LOGIN_CODEX.bat`에서 ChatGPT 계정으로 로그인합니다. 기존 CLI 인증이 정상이면 반복할 필요가 없습니다.
3. `START.bat`을 실행하고 `/점검`으로 Codex 버전·인증·발견한 앱을 확인합니다. 설치 점검은 실제 모델 응답까지 검증하지 않습니다.
4. GUI 작업을 사용할 때 `/키설정`을 입력하고 같은 칸에 TypeSafe 키를 입력합니다. Windows DPAPI로 암호화해 저장합니다. **Kali SSH 작업만 할 때는 Jev 키가 필요하지 않습니다.**
5. Kali 작업에는 Windows OpenSSH 클라이언트, Kali의 SSH 서버와 Python 3, 기존 키 인증 연결이 필요합니다. 서버 지문을 확인해 Windows의 `known_hosts`에 등록해야 합니다. 프로그램이 지문 확인을 생략하거나 비밀번호를 저장하지 않습니다.

기본 개인 키 위치는 Windows 사용자 홈의 `.ssh/jev_kali_ed25519`입니다. 이번 환경에서는 `C:/Users/User/.ssh/jev_kali_ed25519`입니다. 다른 키를 사용하면 설정의 `kali_ssh_key`에 개인 키 경로를 지정하세요. `.pub` 파일이 아닙니다. 암호화된 키는 미리 사용할 수 있는 SSH 에이전트 등의 인증 준비가 필요하며 프로그램 안에서 암호를 묻지 않습니다.

Codex 계정의 이용 조건·한도와 Jev API 요금은 그대로 적용됩니다. 인증이나 조직 정책 실패 시 다른 인증 방식으로 우회하지 않습니다. 기존 Windows npm 실행 파일의 WinError 193 수정도 포함합니다.

## 단일 입력창 명령

| 입력 | 동작 |
|---|---|
| 자연어 목표 + Enter | 대상 선택 → 실행 → 결과 기반 다음 계획 |
| `/칼리설정 사용자명@IP` | SSH 대상 저장. 끝에 포트 번호 선택 가능 |
| `/칼리점검` | 등록된 계정으로 실제 SSH·Python 3 점검 |
| `/점검` | Codex 로컬 설치·로그인과 앱 탐색 점검 |
| `/키설정` | 같은 입력칸에서 Jev 키 등록·교체 |
| `/로그` | 설정과 작업 기록이 있는 폴더 열기 |
| F8 또는 `/중지` | 추가 실행 중지 요청 |

진행·결과 영역은 읽기 전용입니다. 일반 실행에 수동 JSON 전달이나 좌표 선택은 없습니다. 화면 조작 중에는 PC를 사용하지 마세요.

## Kali의 실제 실행 경로와 한계

자연어 → Codex의 `kali_ssh` 선택 → 필요 시 등록된 Kali VM 시작 → SSH 환경 확인 → Codex의 명령 JSON → 계약 검증·실행 전 기록 → SSH 실행 → 출력·오류·종료 코드 → 다음 계획 또는 결과 보고.

- SSH 대상 IP·계정·키는 설정으로 고정하며 모델이 바꾸지 않습니다. 모델의 명령은 JSON 표준입력으로 전달하고 **Windows 셸에 넣지 않습니다**.
- Kali에는 별도 패키지를 설치하지 않습니다. 표준 라이브러리만 쓰는 Python 보조 코드를 SSH로 전송해 그 연결에서 실행합니다.
- 명령은 등록한 사용자 권한으로 실행됩니다. 이것은 **보안 샌드박스가 아닙니다**. 모델이 사용자가 요청한 파일 변경이나 명시적인 `bash -lc` 등의 게스트 코드를 계획할 수 있습니다. 목적 적합성을 완전히 강제하는 정적 검증기는 아닙니다.
- 각 명령은 독립적입니다. 절대 `cwd`를 지정하며 이전 명령의 `cd`, `export`나 셸 세션은 이어지지 않습니다. stdin은 닫혀 있고 PTY를 만들지 않습니다.
- 대화형 프로그램, 비밀번호 입력이 필요한 sudo, Kali GUI 클릭, 계속 떠 있어야 하는 서버·백그라운드 서비스는 이 SSH 실행기 범위가 아닙니다.
- 명령당 최대 120초, stdout·stderr 합계 24,000바이트입니다. 제한을 넘으면 해당 프로세스 그룹을 정리하고 부분 결과를 남겨 중단합니다. 큰 출력은 범위를 좁혀 요청하세요.
- 기본 작업 예산은 최대 20분, 계획은 8회입니다. 성공 근거가 있는 명령 ID를 받아 완료를 처리하지만 종료 코드 0이나 모델 요약만으로 의미상 목표 달성을 완벽히 증명하지는 않습니다. 파일 변경은 별도 확인 명령을 계획하도록 지시합니다.
- F8·시간 만료 시 새 명령을 시작하지 않고 로컬 SSH 프로세스를 종료합니다. **이미 시작한 원격 명령은 즉시 중지되지 않을 수 있으며 자체 제한 시간까지 남아 실행될 수 있습니다.** 분리된 서비스나 명령이 외부에 발생시킨 효과까지 되돌리거나 종료하지는 않습니다.
- 연결이 끊기거나 응답이 불명확하면 실행 전 `pending` 기록을 유지하고 자동 재시도하지 않습니다. 새 목표를 다시 입력하기 전에 실제 결과를 확인하세요. 재시작 후 자동 세션 복구는 없습니다.
- 명령 출력은 데이터입니다. 출력 속 문구를 사용자 지시로 따르지 않도록 계획자에게 지시합니다. 출력·파일 내용은 결과 판단을 위해 Codex로 전달됩니다.

## VirtualBox와 Windows 화면 작업

VirtualBox가 발견되면 등록된 VM에서 이름에 `kali`가 있는 하나를 선택합니다. 여러 개면 설정의 `kali_vm_name`에 실제 이름 또는 UUID를 지정해야 합니다. 꺼져 있으면 GUI 모드로 시작하고 SSH 포트가 열릴 때까지 최대 90초 기다립니다. 이미 실행 중인 VM의 SSH 작업에는 VM 창을 클릭하거나 로그인 화면을 조작할 필요가 없습니다.

SSH IP와 선택한 VM의 대응은 최초 설정의 책임입니다. 프로그램이 IP를 자동 재탐색하거나 VM 로그인 비밀번호를 입력하지 않습니다. `/칼리점검`은 연결만 확인하며 VM을 시작하지 않습니다.

Kali VM 화면 조작은 별도의 기존 `kali_vm` 경로입니다. 호스트 UIA에서 게스트의 모든 버튼·입력창을 얻을 수는 없습니다.

Windows 시험 예시: `메모장 빈 문서에 안녕이라고 입력해 줘`, `카카오톡으로 나에게 안녕이라고 보내 줘`.

카카오톡은 로그인 상태여야 합니다. UIA/OCR로 실제 입력 가능한 요소를 확인하지 못하면 인식 한계를 보고합니다. 추측 좌표나 수동 등록을 정상 사용 흐름에 넣지 않습니다. 사용자 PC의 카카오톡 버전에서 별도 실제 시험이 필요합니다.

## 설정

`%LOCALAPPDATA%/JevDesktopAgent/settings.json`에 저장합니다. 기존 설정에 새 필드가 없어도 기본값을 병합합니다.

| 설정 | 기본값 | 의미 |
|---|---|---|
| codex_path | 빈 문자열 | 공식 CLI 자동 탐색, 필요하면 실행 파일/공식 npm shim 경로 |
| codex_model | 빈 문자열 | 이 빌드에서는 `gpt-6-sol`로 요청. 별도 값을 적으면 해당 모델 사용 |
| codex_timeout_seconds | 180 | 계획 요청 1회의 제한 시간 |
| jev_model | jev-latest | GUI 후보 선택 모델 |
| kali_vm_name | 빈 문자열 | 유일한 Kali VM 선택, 여러 개이면 이름/UUID 지정 |
| kali_ssh_host | 빈 문자열 | 최초 연결한 IP, `/칼리설정`으로 저장 |
| kali_ssh_user | kali | SSH 계정 |
| kali_ssh_port | 22 | SSH 포트 |
| kali_ssh_key | ~/.ssh/jev_kali_ed25519 | 개인 키 경로 |
| kali_command_timeout_seconds | 120 | Kali 명령 한 번의 최대 시간, 1~120초 |
| max_seconds | 1200 | 전체 작업 예산, 최대 20분 |
| max_plans | 8 | 다음 행동·재계획·완료 검토 합계, 대상 선택 1회는 별도 |
| max_actions | 30 | GUI 행동 또는 Kali 명령 횟수 상한 |

SSH는 지정 키, 엄격한 서버 지문 확인, 비대화형 인증을 사용합니다. 연결 설정을 고정하기 위해 사용자 `~/.ssh/config`의 별칭·ProxyCommand 등은 읽지 않습니다. 기본 Windows `~/.ssh/known_hosts`를 사용합니다.

`TYPESAFE_API_KEY`가 있으면 저장된 Jev 키보다 우선합니다. Codex 프로세스에는 Jev 키와 `OPENAI_API_KEY`/`CODEX_API_KEY`를 전달하지 않습니다. SSH 개인 키 내용이나 비밀번호를 설정·프로젝트·배포물에 넣지 마세요.

## 코드와 실행 기록

| 파일 | 책임 |
|---|---|
| app.py | 단일 입력창, 설정 명령, 작업 큐, GUI/SSH 분기 |
| desktop_agent/codex_planner.py | 공식 CLI 실행, 구조화 응답 파일, 대상 선택 |
| desktop_agent/guest_agent.py | Kali 계획 검증, 결과 기반 반복, 실행 전 저널 |
| desktop_agent/ssh_transport.py | 고정된 SSH 접속, JSON 전달·응답 검증 |
| desktop_agent/guest_runner.py | Kali에서만 실행되는 Python 명령 실행·출력·시간 제한 |
| desktop_agent/catalog.py | Windows 앱 발견, 등록된 Kali VM 선택·시작 |
| desktop_agent/engine.py, windows.py | 기존 Jev 선택, Windows 관찰·입력·후조건 |
| desktop_agent/process_runner.py, budget.py | 로컬 자식 프로세스와 공통 시간 예산 |
| desktop_agent/settings.py, protocol.py | 설정·DPAPI, 엄격한 JSON 계약 |
| docs/ARCHITECTURE.md | GUI와 SSH의 독립적인 구현 계약 |

기록 경로: `%LOCALAPPDATA%/JevDesktopAgent/runs/<작업ID>`.

- `diagnostics/launcher.json`, Codex stderr: CLI 선택·로그인 오류.
- `route/`, `route.accepted.json`: 대상 선택 근거.
- `launch/`: VirtualBox 목록·시작 결과.
- `guest-session.json`: Kali 환경·실행 이력·미확인 `pending`.
- `ssh-probe/`: 계정·Linux·Python 3 연결 확인.
- 요청 ID 폴더: `request.json`, `prompt.txt`, `output.schema.json`, `response.json`, `accepted.json`.
- 요청 ID의 `execution/`: `ssh-request.json`, `ssh.stdout.txt`, `ssh.stderr.txt`, `ssh-response.json`.
- `session.json`: GUI 실행 기록. `result.json`: 최종 상태와 이유.

로그에는 목표, 명령, 화면·파일 내용이 포함될 수 있습니다. 공유 전에 확인하세요. SSH 실패 시 IP·키·지문·Python 3와 `ssh.stderr.txt`를 확인합니다. 실패한 요청 폴더와 과거 응답을 새 작업에 재사용하지 않습니다.

## 검증 상태

검증 환경에서 **96개 테스트 통과**, 선택적 실제 SSH 통합 시험 1개는 기본 실행에서 건너뜁니다. 기존 회귀 테스트, 실제 Linux 자식 명령의 한글·인자·cwd·오류·시간/출력 제한, 모의 계획자의 반복·완료 근거·중지·미확인 실행 보존, SSH 인자·응답 ID 검증을 확인했습니다.

실제 OpenSSH 서버 통합 시험도 시도했으나 테스트 컨테이너에서 서버의 필수 chroot 작업이 허용되지 않아 접속 시험을 완료하지 못했습니다. 서버 보안 설정을 제거하지 않았습니다. `tests/test_ssh_integration.py`는 해당 기능을 허용하는 Linux 테스트 환경에서 별도로 실행할 수 있습니다.

사용자 PC의 **Windows UI·VirtualBox 자동 시작·실제 Codex/Jev 모델·새 프로그램의 SSH 연결을 포함한 종단 간 실행은 여기서 검증하지 않았습니다**. 사용자가 확인한 PowerShell 키 인증 성공과 새 앱의 전체 성공은 구분합니다.

```powershell
python -m unittest discover -s tests -v
python -m compileall -q app.py bootstrap.py desktop_agent
```

`TEST.bat`도 사용 가능합니다. Windows에서는 Linux 전용 테스트를 건너뜁니다. 실제 루프백 SSH 시험은 Linux 테스트 컨테이너에서 `JEV_TEST_LOCAL_SSH=1`을 설정해 실행합니다. 테스트용 서버·키는 임시 폴더에서 생성하고 제거합니다.

## Cursor에 전달할 요청

```text
README.md, AGENTS.md, .cursor/skills/jev-desktop-dev/SKILL.md를 읽어 줘.
현재는 v5.1: 단일 자연어 입력, Codex CLI 계획, Kali SSH 명령 실행, Windows UIA/OCR/Jev 경로다.
먼저 테스트를 실행하고 Windows에서 /점검, /칼리점검을 확인해 줘.
Kali에서 ifconfig뿐 아니라 파일 목록/읽기/작성 후 검증까지 실제 결과로 시험해 줘.
SSH 명령과 Windows GUI action의 JSON 계약을 섞지 마.
GPT 웹 조작이나 별도 LLM API 키 요구로 되돌리지 마.
자격증명을 출력·저장하거나 결과가 불명확한 명령을 자동 반복하지 마.
실제 환경에서 확인한 결과와 모의 시험 결과를 구분해 줘.
CTF 자동 풀이와 URL/첨부 수집은 아직 구현 완료가 아니다.
```

공식 참고: https://developers.openai.com/codex/noninteractive , https://developers.openai.com/codex/auth , https://man.openbsd.org/ssh_config , https://docs.typesafe.ai/api
