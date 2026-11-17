# v4 내부 파일 프로토콜

사용자는 UI에 자연어만 입력한다. 이 문서의 JSON은 프로그램과 GPT 웹이 주고받는 내부 형식이다.
v3의 jev-plan/v1 수동 계획은 새 실행기에서 사용하지 않는다.

## GPT 요청

schema는 desktop-request/v2이다.
session_id는 현재 작업, request_id는 이번 질문의 UUID다. goal은 사용자가 입력한 원문으로 유지한다.
scope는 사용자가 정한 실행 파일 이름 목록이다. observation은 현재 창과 UIA/Win32/OCR 요소, 읽기 오류, 생략 수다.
history는 최근 실행 시도와 후조건 결과다. reason은 초기 계획/재계획/완료 검토 사유다.

질문 파일: request.json 및 그 JSON을 포함한 prompt.txt.

## GPT 응답

```json
{
  "schema": "desktop-plan/v2",
  "session_id": "요청에서 받은 값",
  "request_id": "요청에서 받은 값",
  "status": "plan",
  "reason": "현재 화면에서 필요한 작업 설명",
  "steps": [
    {
      "id": "step1",
      "instruction": "빈 편집창에 요청한 문구를 입력한다",
      "action": "type_text",
      "target": {
        "text": "",
        "role": "Edit",
        "source": "any",
        "window_title": "메모장"
      },
      "value": "오늘 할 일",
      "expected": {"kind": "input_equals", "value": "오늘 할 일"}
    }
  ]
}
```

이 예시의 ID는 설명용이다. 프로그램은 실제 요청의 UUID와 다르면 거부한다.

status:
- plan: 1~12개 실행 단계
- done: 원래 목표 달성 판단. steps=[]; 코드가 마지막 구체적 후조건과 검증 이력을 추가 확인
- need_user: 사람에게 확인할 이유. steps=[]

action: click/double_click/type_text/press_key/scroll.
target은 좌표 대신 요소의 의미를 기술한다. source는 any/uia/win32/ocr/anchor.
value는 입력 원문 또는 제한된 키 이름, 스크롤 up/down이다. 클릭에서는 빈 문자열이다.
expected는 screen_changed/text_present/text_absent/window_title_contains/input_equals/message_sent 중 하나다.
type_text는 같은 원문 input_equals를 요구한다. Enter에는 단순 screen_changed를 허용하지 않는다.
카카오톡 Enter 전송은 message_sent 후조건의 원문과 실제 입력창 내용을 대조한다.

JSON만 저장하며 코드를 실행하지 않는다. 필드/문자열/개수/ID 검증은 protocol.validate_reply가 담당한다.

## 파일 경계와 실행

web_planner가 내려받은 JSON 또는 표시된 JSON 본문을 response.json으로 저장한다.
engine은 그 파일을 다시 읽어 검증하고 accepted.json을 저장한 뒤 계획으로 사용한다.
web_status.json에는 submitting/submitted/received 상태와 응답 취득 경로만 남긴다.

각 행동 전에 session.json에 pending과 attempted를 원자적으로 기록한다.
실제 입력 후 input_requested, 후조건 충족 후 verified를 기록한다.
입력/Enter 결과 불명확 또는 예외 시 pending을 유지한다. 자동 반복 전송하지 않는다.

## 확장 시 함께 바꿀 곳

새 행동은 protocol 허용 형식, engine 후보·후조건, windows 실제 입력, GPT PROMPT, 테스트를 함께 수정한다.
웹 화면 변경은 config.json과 web_planner에서 대응한다. 브라우저 전체 HTML/세션 쿠키를 실행기 입력으로 넘기지 않는다.
새 파일 형식이나 추가 필드가 필요하면 문서·검증·샘플을 함께 변경한다.
