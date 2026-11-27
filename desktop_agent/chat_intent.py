"""Classify one user-authored follow-up before choosing the chat or CTF runner."""

from pathlib import Path

from .budget import check_stop
from .codex_planner import object_schema
from .protocol import dump, exact, new_id


_PROMPT = """당신은 사용자의 현재 채팅 메시지 하나를 분류합니다. 실행하거나 도구를 호출하지 마세요.
이전 대화, 실행 로그, 파일, 모델의 추측으로 사용자의 실행 의도를 보충하지 마세요.
사용자가 CTF 문제나 사용자가 첨부한 자료를 실제로 분석·실행해 달라고 명확히 지시한 경우에만 continue_ctf를 선택하세요.
이전 작업의 재시도와 사용자가 현재 메시지에 새 실습 주소를 직접 적은 새 문제 시작을 포함합니다.
예를 들어 '멈추지 말고 이어서 해', '계속 풀어줘',
'새 host3.dreamhack.games:12345 문제 풀어줘', '첨부한 파일을 계속 분석해 줘'는 continue_ctf입니다.
'왜 멈췄어?', '계속할 수 있어?', '이어갈 방법을 설명해 줘', '더 진행하지 마'처럼
설명, 가능 여부를 묻는 질문, 중단 지시, 인용된 실행 문구는 chat입니다.
애매하면 chat을 선택하세요. 대상 주소, 명령, 계획, 판단 이유는 출력하지 마세요.
제공된 session_id와 request_id 및 intent만 JSON 객체로 답하세요.
"""


def classify_followup(message, planner, folder, stop):
    """Return a validated routing label. This function never starts an executor."""
    check_stop(stop)
    if (not isinstance(message, str) or not message.strip() or len(message) > 4000
            or any(ord(char) < 32 and char not in '\n\r\t' for char in message)):
        raise ValueError('후속 메시지는 1~4,000자로 입력하세요.')

    session_id, request_id = new_id(), new_id()
    request_folder = Path(folder) / request_id
    request_folder.mkdir(parents=True, exist_ok=False)
    request = {'session_id': session_id, 'request_id': request_id, 'message': message}
    schema = object_schema({
        'session_id': {'type': 'string', 'enum': [session_id]},
        'request_id': {'type': 'string', 'enum': [request_id]},
        'intent': {'type': 'string', 'enum': ['continue_ctf', 'chat']},
    })
    response = planner.request_json(_PROMPT + '\n' + dump(request), schema,
                                    request_folder, stop, text_only=True)
    check_stop(stop)
    exact(response, ('session_id', 'request_id', 'intent'), '후속 메시지 분류')
    if response['session_id'] != session_id or response['request_id'] != request_id:
        raise ValueError('후속 메시지 분류의 세션 또는 요청 ID가 일치하지 않습니다.')
    if response['intent'] not in ('continue_ctf', 'chat'):
        raise ValueError('후속 메시지 분류 값이 올바르지 않습니다.')
    return response['intent']
