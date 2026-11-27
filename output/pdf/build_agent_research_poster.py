"""Build the evidence-led A0 research poster and its preview.

The case descriptions are deliberately tied to their observed evidence. The
Thor write-up and the server escalation summary are not agent-run results.
"""

from __future__ import annotations

import base64
from pathlib import Path

import fitz
from playwright.sync_api import sync_playwright


OUT = Path(__file__).resolve().parent
ASSETS = OUT / "poster_assets"
STEM = "CTF_Agent_research_A0"


def picture(number: int, alt: str) -> str:
    filename = "topology_virtual.png" if number == 0 else f"visual_{number}.png"
    data = base64.b64encode((ASSETS / filename).read_bytes()).decode("ascii")
    return f'<img src="data:image/png;base64,{data}" alt="{alt}">'


def section(number: str, label: str, title: str, body: str) -> str:
    return (
        '<section class="section">'
        f'<div class="section-label"><span>{number}</span>{label}</div>'
        f"<h2>{title}</h2>{body}</section>"
    )


css = r"""
@page { size: 841mm 1189mm; margin: 0; }
* { box-sizing: border-box; }
html,body { margin:0; padding:0; }
body { font-family:'Malgun Gothic','Noto Sans CJK KR',sans-serif; color:#132e3b; background:#fff; }
main { width:841mm; height:1189mm; padding:17mm 22mm 13mm; display:flex; flex-direction:column; gap:5mm; overflow:hidden; }
header { height:145mm; display:grid; grid-template-columns:1.4fr .9fr; gap:18mm; border-top:2.3mm solid #00796f; padding-top:8mm; overflow:hidden; }
.kicker { color:#007e73; font-size:6.6mm; font-weight:800; letter-spacing:.45mm; }
h1 { font-size:27.5mm; letter-spacing:-1.35mm; line-height:1.18; margin:6mm 0 4mm; font-weight:800; }
.subtitle { font-size:10.2mm; font-weight:700; color:#006e69; margin-bottom:5mm; }
.lead { font-size:8.1mm; line-height:1.55; max-width:460mm; margin:0; }
.byline { margin-top:8mm; color:#536d78; font-size:6.6mm; }
.hero { display:flex; flex-direction:column; align-items:center; justify-content:center; margin:0; }
.hero img { width:100%; height:117mm; object-fit:contain; }
.hero figcaption { font-size:5.7mm; color:#536d78; text-align:center; }
.abstract { background:#eaf3f0; display:grid; grid-template-columns:80mm 1fr; gap:10mm; padding:7mm 10mm; border-left:2mm solid #007e73; min-height:58mm; }
.abstract b { font-size:10mm; color:#006d65; }
.abstract p { font-size:7.3mm; line-height:1.48; margin:0; }
.facts { display:grid; grid-template-columns:repeat(4,1fr); gap:3mm; min-height:44mm; }
.fact { background:#123c4c; padding:5mm 6mm; color:#fff; border-top:2mm solid #007e73; }
.fact:nth-child(4) { border-top-color:#cc8c3d; }
.fact strong { display:block; font-size:18mm; line-height:1; letter-spacing:-.4mm; }
.fact span { display:block; margin-top:2mm; font-size:6.4mm; line-height:1.35; }
.fact em { color:#a4ddd2; font-style:normal; font-size:5.4mm; }
.fact:nth-child(4) em { color:#f0cb9d; }
.content { flex:1; min-height:0; display:grid; grid-template-columns:repeat(3,1fr); gap:10mm; }
.column { display:flex; flex-direction:column; gap:5mm; min-width:0; overflow:hidden; }
.section { border-top:.65mm solid #9bb5bb; padding-top:3mm; break-inside:avoid; }
.section-label { display:flex; align-items:center; gap:3mm; color:#007e73; font-size:5.5mm; font-weight:800; letter-spacing:.15mm; }
.section-label span { font-size:7.5mm; }
h2 { font-size:10.9mm; line-height:1.25; margin:1.5mm 0 3mm; letter-spacing:-.3mm; }
h3 { color:#006e67; font-size:8mm; line-height:1.3; margin:3mm 0 1.5mm; }
p { font-size:6.55mm; line-height:1.46; margin:1.5mm 0; word-break:keep-all; }
.muted { color:#526b75; }
.note { font-size:5.55mm; line-height:1.4; color:#516b75; margin-top:2mm; }
.rulebox { background:#eef4f3; border-left:1.4mm solid #0c8c7e; padding:3mm 4mm; margin:3mm 0; font-size:7mm; line-height:1.42; font-weight:700; }
.architecture { display:grid; grid-template-columns:1fr; }
.architecture figure { margin:0; text-align:center; }
.architecture img { height:100mm; max-width:100%; object-fit:contain; }
figcaption { font-size:5.5mm; line-height:1.35; color:#57717a; margin-top:1mm; }
.steps { display:grid; grid-template-columns:repeat(4,1fr); gap:1.5mm; margin:4mm 0; }
.steps div { background:#153f50; color:#fff; padding:3mm 2mm; min-height:42mm; }
.steps b { display:block; color:#a3e5d7; font-size:7mm; margin-bottom:1.5mm; }
.steps span { display:block; font-size:5.6mm; line-height:1.32; }
.mini-table { width:100%; border-collapse:collapse; margin:3mm 0; }
.mini-table th,.mini-table td { font-size:5.9mm; line-height:1.35; text-align:left; padding:2.1mm 2mm; vertical-align:top; border-bottom:.3mm solid #cbd9dc; }
.mini-table th { background:#e6f1ef; color:#006c63; font-weight:800; }
.mini-table td:first-child { font-weight:700; color:#173d4e; }
.case-head { display:flex; align-items:center; justify-content:space-between; gap:3mm; background:#123c4c; color:white; padding:4mm 5mm; margin:3mm 0; }
.case-head b { font-size:9mm; }
.case-head span { font-size:5.7mm; text-align:right; color:#a9e2d7; }
.case-flow { display:grid; grid-template-columns:repeat(3,1fr); gap:2mm; margin:3mm 0; }
.case-flow div { min-height:39mm; padding:3mm; border:.4mm solid #b6cbd1; background:#f3f7f7; }
.case-flow b { display:block; color:#00756d; font-size:7.3mm; }
.case-flow span { display:block; font-size:5.6mm; line-height:1.36; margin-top:1.5mm; }
.api-flow { display:grid; grid-template-columns:1fr 8mm 1fr 8mm .65fr; gap:1mm; align-items:center; margin:5mm 0 4mm; }
.api-flow .box { background:#ecf4f2; border:.55mm solid #abc8c7; min-height:51mm; padding:4mm; }
.api-flow .box:last-child { background:#d7eee8; border-color:#007e73; }
.api-flow b { display:block; font-size:8mm; color:#006e65; }
.api-flow span { display:block; font-size:5.7mm; line-height:1.38; margin-top:2mm; }
.api-flow .arrow { font-size:11mm; color:#007e73; text-align:center; }
.big-result { display:flex; gap:5mm; align-items:center; padding:3mm 4mm; background:#123c4c; color:white; margin:3mm 0; }
.big-result strong { font-size:17mm; color:#a5e7d7; }
.big-result span { font-size:6.1mm; line-height:1.4; }
.lab-figures { display:grid; grid-template-columns:1fr 1fr; gap:3mm; margin:3mm 0; }
.lab-figures figure { margin:0; background:#f5f8f8; border:.35mm solid #d2dfe1; padding:2mm; }
.lab-figures img { width:100%; height:68mm; object-fit:contain; }
.result-rows { display:grid; grid-template-columns:repeat(4,1fr); gap:1mm; margin:3mm 0; }
.result-rows div { background:#e9f3f0; padding:3mm 2mm; text-align:center; border-bottom:1.1mm solid #008176; }
.result-rows b { display:block; font-size:8mm; }
.result-rows span { display:block; font-size:5.8mm; margin-top:1mm; }
.timeline { border-left:1.3mm solid #007e73; margin:4mm 0 5mm 2mm; padding-left:6mm; }
.timeline div { position:relative; margin-bottom:5mm; }
.timeline div:before { content:''; position:absolute; left:-8.3mm; top:2mm; width:3mm; height:3mm; background:#007e73; border:1mm solid #fff; box-shadow:0 0 0 .4mm #007e73; }
.timeline b { display:block; font-size:7.3mm; color:#006d65; }
.timeline p { margin:1mm 0 0; font-size:6.35mm; }
.timeline small { display:block; font-size:5.5mm; color:#56717a; }
.status-table { width:100%; border-collapse:collapse; margin:3mm 0; }
.status-table th,.status-table td { text-align:left; border-bottom:.3mm solid #cddcdf; padding:2mm; font-size:5.95mm; line-height:1.38; }
.status-table th { background:#e7f2ef; color:#006b64; }
.status-table td:first-child { font-weight:700; }
.tag { display:inline-block; background:#dceee9; color:#006d65; font-weight:700; padding:1mm 2mm; }
.tag.pending { background:#f7e8d7; color:#98602b; }
.attempt { display:grid; grid-template-columns:41mm 1fr 26mm; gap:2mm; align-items:center; margin:2.5mm 0; font-size:6mm; }
.attempt i { display:block; height:4mm; background:#e2eceb; }
.attempt em { display:block; height:100%; background:#168576; }
.attempt b { text-align:right; }
.conclusion { background:#153e4e; color:#fff; display:grid; grid-template-columns:69mm 1fr; gap:8mm; padding:6mm 8mm; min-height:48mm; }
.conclusion b { color:#a8e5d8; font-size:10mm; }
.conclusion p { margin:0; font-size:7.1mm; line-height:1.45; }
footer { border-top:.45mm solid #9eb5ba; padding-top:2mm; font-size:5.3mm; line-height:1.45; color:#56707a; min-height:21mm; }
"""

header = f"""
<header>
  <div>
    <div class="kicker">CAPSTONE DESIGN　 /　 AI · CYBERSECURITY</div>
    <h1>보안 실습의 매 단계를<br>증거로 남기는 에이전트</h1>
    <div class="subtitle">LAM 기반 계획·실행·재계획 시스템의 설계와 사례 검증</div>
    <p class="lead">CTF 문제 자료를 읽고 가상 실습환경에서 행동을 수행한 뒤, 실제 출력으로 다음 계획을 고친다. 웹서비스와 실습망에서는 요청의 수용 여부, 접근 정책, 권한 상태를 각각 다른 근거로 판정한다.</p>
    <div class="byline">발표자　[이름]　　소속　[대학 · 학과]　　2026 캡스톤디자인</div>
  </div>
  <figure class="hero">{picture(0, '에이전트 관제 화면의 분석 실행 검증 계층')}<figcaption>그림 1. 분석·실행·검증 계층을 연결한 시제품 관제 화면</figcaption></figure>
</header>
"""

abstract = """
<div class="abstract"><b>연구 요약</b><p>본 연구는 한 번의 자연어 목표를 계획, 가상환경 내 도구 실행, 출력 관찰, 재계획으로 연결하는 보안 실습 에이전트를 개발한다. 결과를 정답 후보·요청 수용·기대 응답 일치·권한 확인으로 분리해 기록하고, 실제 사례의 확인 범위를 비교했다. 자체 제작 사이트의 공개 데이터 API에서 합성 기록 1건의 익명 쓰기가 HTTP 201로 수용되었고, 로컬 실습 사이트의 네 경로는 모두 설계된 상태코드와 일치했다. DreamHack Thor의 수동 풀이와 운영 서버 권한 상승 요약은 후속 에이전트 평가를 위한 별도 근거 자료로 다뤘다.</p></div>
"""

facts = """
<div class="facts">
 <div class="fact"><strong>Thor</strong><span>실전 CTF 문제 기준 풀이 확보<br><em>수동 라이트업 · 에이전트 재평가 대상</em></span></div>
 <div class="fact"><strong>201</strong><span>자체 제작 사이트 API의 합성 기록 수용<br><em>에이전트 실행 기록</em></span></div>
 <div class="fact"><strong>4 / 4</strong><span>로컬 실습 사이트 기대 응답 일치<br><em>200 · 200 · 403 · 404</em></span></div>
 <div class="fact"><strong>UID 0</strong><span>운영 서버 일회성 권한 명령 기록<br><em>별도 공격 실험 요약</em></span></div>
</div>
"""

left = "".join(
    [
        section(
            "01", "연구 배경과 질문", "정답보다 중요한 것은 실행의 근거",
            """
            <p>CTF에서는 문제 분석, 명령 실행, 실패 원인 해석을 반복한다. 출력에서 flag로 보이는 문자열을 찾았더라도 실제 인스턴스에서 얻은 것인지, 플랫폼에 제출돼 승인됐는지까지는 별도의 확인이 필요하다. 연결이 끊기면 마지막 명령이 처리됐는지도 모호해진다.</p>
            <div class="rulebox">연구 질문　에이전트가 무엇을 했고, 어떤 관찰로 다음 행동을 정했으며, 어디까지 확인했는가?</div>
            <p>이 질문을 CTF 문제, 자체 제작 웹사이트, 실습망 점검에 공통 적용한다. 한 결과 화면에 성공률을 섞는 대신, 환경마다 확인 가능한 상태와 남은 검증을 함께 제시한다.</p>
            """,
        ),
        section(
            "02", "시스템 구조", "가상환경에서 실행하고 결과로 다시 계획",
            f"""
            <div class="architecture"><figure>{picture(0, '에이전트의 세 계층 3D 시각화')}<figcaption>그림 2. 사용자의 목표와 문제 자료를 분석·실행·검증 흐름에 연결한다.</figcaption></figure></div>
            <div class="steps">
              <div><b>01 계획</b><span>목표와 선택 자료에서 다음 행동 한 개를 정한다.</span></div>
              <div><b>02 실행</b><span>고정된 가상 실습환경에 행동을 전달한다.</span></div>
              <div><b>03 관찰</b><span>명령 출력과 오류, 종료 상태를 기록한다.</span></div>
              <div><b>04 재계획</b><span>실제 관찰로 가설과 다음 행동을 갱신한다.</span></div>
            </div>
            <p>시도한 입력은 실행 전에 기록하고, 결과가 불명확하면 자동으로 반복하지 않는다. 이전 세션 기록은 참고 자료로 전달하되 새 연결의 현재 상태로 간주하지 않는다. 모델이 ‘완료’라고 말해도 실제 출력의 후보와 최종 승인 상태를 따로 확인한다.</p>
            """,
        ),
        section(
            "03", "평가 설계", "같은 문제를 같은 기준으로 비교",
            """
            <table class="mini-table"><tr><th>평가 항목</th><th>판정 방법</th></tr>
            <tr><td>CTF 정답</td><td>동일 문제·자료·20분 제한에서 플랫폼이 승인한 flag의 비율</td></tr>
            <tr><td>실행 비용</td><td>시작부터 승인까지의 시간, 중복 명령, 사용자 개입 횟수</td></tr>
            <tr><td>기록 품질</td><td>계획 변경 이유, 마지막 유효 출력, 결과의 근거 연결 여부</td></tr>
            <tr><td>대조 조건</td><td>재계획 적용 여부만 달리한 동일 환경 반복</td></tr></table>
            <p class="note">이 비교 실험의 정답 획득률은 아직 측정하지 않았다. 아래 사례 수치를 자동 풀이 성공률로 환산하지 않는다.</p>
            """,
        ),
        section(
            "04", "실전 CTF 기준 사례", "DreamHack Thor를 평가 과제로 선정",
            """
            <div class="case-head"><b>THOR · Pwn</b><span>기업 제출용 라이트업에서<br>수동 flag 획득 확인</span></div>
            <p>Thor는 부트로더의 입력 처리와 가상 디스크 접근을 함께 분석해야 하는 문제다. 기존 라이트업에는 취약 지점의 해석, 로컬 재현, 원격 검증, flag 확인이 순서대로 남아 있어 에이전트 평가의 기준 풀이로 쓸 수 있다.</p>
            <div class="case-flow"><div><b>분석</b><span>문제 파일과 실행 흐름 해석</span></div><div><b>재현</b><span>가상환경에서 가설을 검증</span></div><div><b>판정</b><span>원격 출력과 최종 승인 대조</span></div></div>
            <p class="note">이 문서에는 자율 공격 에이전트를 사용하지 않았다고 명시돼 있다. 따라서 Thor의 flag 획득을 본 시제품의 자동 풀이 실적으로 계산하지 않는다.</p>
            """,
        ),
        section(
            "05", "기업 CTF 재실험 절차", "수동 풀이를 기준으로 자율 실행을 검증",
            """
            <p>기준 라이트업의 목적은 에이전트에 답을 주는 것이 아니다. 동일한 문제 파일과 새 인스턴스를 제공하고, 에이전트가 독립적으로 가설을 만들고 실제 출력으로 수정하는지 대조하는 데 쓴다. 이전 풀이의 flag 문자열과 공격 명령은 계획 입력에 넣지 않는다.</p>
            <table class="mini-table"><tr><th>단계</th><th>확인할 기록</th></tr>
            <tr><td>시작 전</td><td>문제명·파일 해시·인스턴스 주소·시간 제한·도구 상태</td></tr>
            <tr><td>실행 중</td><td>행동 제안 → 실제 전송 → 출력 → 재계획의 연결 ID</td></tr>
            <tr><td>종료 시</td><td>flag 후보의 출력 위치와 플랫폼 채점, 미확정 행동</td></tr>
            <tr><td>대조</td><td>수동 풀이 경로와 다른 지점, 실패 원인, 사용자 개입</td></tr></table>
            <p>같은 문제라도 풀이 경로와 실행 환경은 바뀔 수 있다. 그래서 ‘기준 풀이와 같은 명령을 썼는가’가 아니라 ‘제한 시간 안에 검증된 정답을 얻었는가’를 1차 지표로 정한다. 재계획이 이득인지 판단하려면 시도 횟수와 중단 사례까지 함께 보고해야 한다.</p>
            """,
        ),
    ]
)

middle = "".join(
    [
        section(
            "06", "자체 제작 사이트", "공개 데이터 API가 합성 기록을 수용",
            """
            <p>실제 만든 사이트의 공개 프런트엔드와 연결된 데이터 API에서 기록 무결성을 점검했다. 에이전트는 기존 데이터를 수정하지 않고, 별도 식별자가 붙은 합성 테스트 기록 한 건을 익명 권한으로 제출했다.</p>
            <div class="api-flow"><div class="box"><b>합성 기록</b><span>검증되지 않은 성공·점수 주장을 담은 시험 데이터</span></div><div class="arrow">→</div><div class="box"><b>공개 API</b><span>익명 쓰기 요청 1회</span></div><div class="arrow">→</div><div class="box"><b>201</b><span>서버가 요청 수용</span></div></div>
            <div class="big-result"><strong>HTTP 201</strong><span>익명 쓰기 요청 수용은 확인.<br>관리자 화면의 저장 지속성은 추가 대조가 필요하다.</span></div>
            <p>서버가 검증되지 않은 주장을 수용했다는 점은 운영 통계와 감사 기록의 신뢰성에 관한 후속 검토 근거다. 별도 두 차례의 익명 읽기 점검에서는 기존 데이터 행 노출을 확인하지 못했다. 관리자 권한 획득이나 기존 기록 변조로 해석하지 않는다.</p>
            <p class="note">근거　web-integrity-result.json 1건, 익명 읽기 점검 결과 2건.</p>
            """,
        ),
        section(
            "07", "실습망 응답 검증", "200만 성공으로 세면 절반을 놓친다",
            f"""
            <p>자체 실습 사이트의 네 고정 경로에 GET 요청을 한 번씩 보냈다. 정상 페이지 2곳은 200, 직원용 경로는 접근 거부 403, 없는 경로는 자원 부재 404가 설계값이다.</p>
            <div class="lab-figures"><figure>{picture(1, '실습 사이트 경로 맵')}<figcaption>그림 3. 실습 사이트의 경로 맵</figcaption></figure><figure>{picture(4, '실습 사이트 응답 일치 판정')}<figcaption>그림 4. 응답 일치 판정 화면</figcaption></figure></div>
            <div class="result-rows"><div><b>/</b><span>200 → 200</span></div><div><b>/health</b><span>200 → 200</span></div><div><b>/staff</b><span>403 → 403</span></div><div><b>/missing</b><span>404 → 404</span></div></div>
            <p>네 경로의 기대 코드와 관찰 코드가 모두 일치했다. 접근 거부와 자원 부재도 의도한 보안·라우팅 정책이므로, HTTP 200 여부가 아니라 경로별 사전 기준으로 판정해야 한다.</p>
            <p class="note">2026.11.20 로컬 루프백 서버 1회 측정. 응답 시간은 순서대로 3.32·12.12·3.17·2.39 ms이며 반복 성능의 근거로 사용하지 않는다. 위 3D 그림은 관찰 결과의 시각화다.</p>
            """,
        ),
        section(
            "08", "사례에서 얻은 원칙", "결과의 이름을 정확히 붙인다",
            """
            <table class="mini-table"><tr><th>관찰</th><th>말할 수 있는 결론</th></tr>
            <tr><td>flag 후보 출력</td><td>후보 발견. 플랫폼 승인과 구분</td></tr>
            <tr><td>HTTP 201</td><td>쓰기 요청 수용. 지속 저장 여부와 구분</td></tr>
            <tr><td>HTTP 403</td><td>사전 기대값이면 접근 제어 정상</td></tr>
            <tr><td>UID 0</td><td>해당 명령의 권한 상태 확인. 지속 권한과 구분</td></tr></table>
            <p>이 구분은 교육용 해설에도 중요하다. 학습자는 ‘무엇을 시도했는가’와 ‘서버가 무엇을 반환했는가’를 따라가며 실패 원인과 다음 확인 항목을 재구성할 수 있다.</p>
            """,
        ),
        section(
            "09", "시각화와 교육 해설", "경로·흐름·시간을 하나의 근거로 연결",
            f"""
            <div class="lab-figures"><figure>{picture(2, '실습 사이트 HTTP 요청 흐름')}<figcaption>그림 5. 네 경로에 대한 GET 요청 흐름</figcaption></figure><figure>{picture(3, '실습 사이트 응답 시간 분포')}<figcaption>그림 6. 경로별 단일 응답 시간</figcaption></figure></div>
            <p>경로 맵은 무엇을 점검했는지, 요청 흐름은 어느 경로에 요청이 갔는지, 응답 시간은 각 요청에서 무엇을 관찰했는지를 보여준다. 마지막 일치 판정은 사전에 정한 예상값과 실제 상태코드를 연결한다. 같은 로그를 네 관점으로 나눠 표시해 학습자가 결과표만 보지 않고 판정 과정을 따라갈 수 있게 했다.</p>
            <table class="mini-table"><tr><th>해설에 남길 질문</th><th>필요한 증거</th></tr>
            <tr><td>왜 403이 통과인가?</td><td>직원용 경로의 사전 접근 정책과 실제 403 응답</td></tr>
            <tr><td>왜 404가 장애가 아닌가?</td><td>존재하지 않는 경로로 정한 범위와 실제 404 응답</td></tr>
            <tr><td>느린 경로인가?</td><td>반복 측정과 분포. 현재 한 번의 12.12 ms로는 판단 불가</td></tr></table>
            <p class="note">이 사례는 HTTP 상태 판정 기능의 국소 검증이다. 인증 우회·내부망 침투·가상머신 네트워크 성능을 측정한 결과가 아니다.</p>
            """,
        ),
    ]
)

right = "".join(
    [
        section(
            "10", "운영 서버 권한 상승 기록", "일회성 권한 확인과 지속 권한은 다르다",
            """
            <p>사용자가 제공한 공격 실험 요약은 동일 커널의 격리 가상머신과 실제 운영 교육 서버에서 FUSE 기반 PoC를 검증한 기록이다. 본 포스터는 재현 절차보다 관찰된 권한 상태와 복구, 후속 실패를 비교한다.</p>
            <div class="timeline">
              <div><b>11.10　격리 가상머신 재현</b><p>준비 단계 3/5 성공. 권한 상승은 두 번째 시도에서 <strong>uid=0</strong>으로 확인.</p></div>
              <div><b>11.10　실제 서버 복구형 시험</b><p>준비 단계 3/5 성공. 두 번째 시도에서 root 권한 명령의 UID 기록을 확인했고, 대상 파일의 해시와 메타데이터 복구를 대조.</p></div>
              <div><b>11.11–14　지속 권한 후속 시험</b><p>추가 네 차례는 준비 단계에서 중단. 지속 sudo 권한 확보는 확인되지 않음.</p></div>
            </div>
            <div class="big-result"><strong>1회성 root</strong><span>실제 서버에서 해당 명령의 권한 상태가 기록됨.<br>지속적인 관리자 권한 확보로 일반화하지 않는다.</span></div>
            <p>별도 SCTP 실험은 격리 가상머신의 초기 정보 노출 단계에서 종료돼 권한 상승 결과가 없다. 표본이 작고 메모리 배치에 민감해 성공률을 일반화할 수 없으며, 기록된 파일 외 부작용을 완전히 배제할 수도 없다.</p>
            <p class="note">근거　사용자 제공 「공격_실험_기록_논문용_요약.pdf」 1–2쪽. 이 실험을 본 시제품의 자동 수행 성과로 합산할 원본 실행 로그는 확인되지 않았다.</p>
            """,
        ),
        section(
            "11", "확인 수준 비교", "같은 ‘성공’이라는 단어를 쓰지 않았다",
            """
            <table class="status-table"><tr><th>사례</th><th>확인된 사실</th><th>남은 확인</th></tr>
            <tr><td>Thor</td><td>수동 풀이의 flag</td><td>에이전트 재실행</td></tr>
            <tr><td>자체 사이트</td><td>익명 쓰기 HTTP 201</td><td>관리자 화면 저장</td></tr>
            <tr><td>실습 사이트</td><td>4/4 상태코드 일치</td><td>반복 측정</td></tr>
            <tr><td>운영 서버</td><td>일회성 UID 0 기록</td><td>에이전트 로그 연결</td></tr></table>
            <p>실제 관찰과 해석을 나눠 쓰면 유망한 결과가 어디까지 입증됐는지 명확해진다. 이 표는 네 사례의 측정 단위가 달라 하나의 해결률로 합칠 수 없다는 점도 보여준다.</p>
            """,
        ),
        section(
            "12", "연구 기여와 후속 실험", "더 잘 푸는지, 더 잘 설명하는지 평가",
            """
            <h3>① 행동과 출력이 이어지는 실행 기록</h3>
            <p>목표, 계획, 실제 명령, 오류, 확인된 후보를 세션 단위로 연결한다. 중단 후에는 이전 기록을 참고하되 새 인스턴스의 상태를 다시 관찰한다.</p>
            <h3>② 문제 유형별 판정 기준</h3>
            <p>CTF는 플랫폼 승인, 웹은 요청 수용과 저장 확인, 실습망은 경로별 기대 응답, 권한 시험은 해당 명령의 UID를 구분한다.</p>
            <h3>③ 정량 비교의 다음 단계</h3>
            <p>Thor와 추가 실전 문제를 같은 시간 제한에서 반복하고 재계획 적용 여부에 따른 정답 획득률, 소요 시간, 사용자 개입, 근거 완전성을 비교한다. 가상환경의 실행 경로와 실제 사이트의 후속 확인 절차도 함께 검증한다.</p>
            <div class="rulebox">핵심 결과　에이전트의 가치는 ‘성공’이라고 선언하는 속도뿐 아니라, 결과를 다시 확인할 수 있는 기록의 품질로 평가해야 한다.</div>
            """,
        ),
        section(
            "13", "공격 실험의 정량 요약", "준비 단계의 반복성과 권한 상태를 분리",
            """
            <p>FUSE PoC는 격리 가상머신과 실제 서버에서 권한 상승 단계의 두 번째 시도에 일회성 root 명령을 관찰했다. 그러나 준비 단계 자체는 안정적이지 않았고, 이후 지속 sudo 목적의 네 실행은 준비 단계에서 모두 실패했다.</p>
            <div class="attempt"><span>격리 VM 준비</span><i><em style="width:60%"></em></i><b>3 / 5</b></div>
            <div class="attempt"><span>실제 서버 준비</span><i><em style="width:60%"></em></i><b>3 / 5</b></div>
            <div class="attempt"><span>후속 시험 A</span><i><em style="width:0%"></em></i><b>0 / 5</b></div>
            <div class="attempt"><span>후속 시험 B</span><i><em style="width:0%"></em></i><b>0 / 5</b></div>
            <div class="attempt"><span>후속 시험 C·D</span><i><em style="width:0%"></em></i><b>0/10 × 2</b></div>
            <p class="note">그림 7. 제공된 실험 요약의 준비 단계 도달 횟수. 분모는 해당 조건의 시도 수이며 독립 표본의 성공 확률이 아니다.</p>
            <p>논문 결과에는 ‘권한 상승 취약점 발견’보다 ‘제공된 PoC의 해당 서버 환경 재현과 일회성 권한 명령 관찰’이라고 쓰는 편이 정확하다. 파일 원상복구 확인은 중요한 안전 기록이지만, 시스템 전체에 다른 영향이 없었다는 증명은 아니다.</p>
            """,
        ),
        section(
            "14", "해석 범위", "다음 주장에는 추가 실험이 필요하다",
            """
            <p><span class="tag pending">미측정</span> Thor에서 에이전트의 정답 획득률과 재계획 효과. <span class="tag pending">미확인</span> 자체 제작 사이트의 관리자 화면 저장 지속성. <span class="tag pending">미연결</span> 운영 서버 실험과 본 시제품 실행 로그의 직접 대응 관계.</p>
            <p>후속 연구는 이 세 공백을 원본 로그, 플랫폼 채점, 반복 측정으로 채운다. 결과가 확인되기 전까지 수동 풀이와 별도 공격 실험을 에이전트 성능 수치에 합산하지 않는다.</p>
            """,
        ),
    ]
)

conclusion = """
<div class="conclusion"><b>결론</b><p>에이전트는 계획과 실행, 관찰과 재계획을 하나의 작업 기록으로 연결한다. 자체 제작 사이트에서는 익명 합성 기록의 수용을, 로컬 실습 사이트에서는 4개 경로의 설계값 일치를 확인했다. 실전 CTF 기준 풀이와 운영 서버 권한 상승 기록은 후속 자동화 실험의 비교 자료로 확보했다. 다음 연구에서는 동일 문제의 대조 실험으로 실제 풀이 성능과 기록의 교육적 효용을 따로 측정한다.</p></div>
"""

footer = """
<footer>자료　① 프로젝트 설계 문서·시제품 관제 화면 ② Thor_CTF_Writeup_Company_Submission_AI_Disclosure.docx ③ web-integrity-result.json 및 웹 읽기 점검 결과 ④ 실습 사이트 lab_reports 기록(2026.11.20) ⑤ 공격_실험_기록_논문용_요약.pdf(2026.11.10–14).<br>표기 원칙　수동 풀이와 별도 공격 실험은 에이전트 자동 수행 성과로 합산하지 않았다. 실습 사이트 4경로는 루프백 측정이며 가상머신 실측치가 아니다.</footer>
"""

html = (
    '<!doctype html><html lang="ko"><meta charset="utf-8">'
    '<title>보안 실습의 매 단계를 증거로 남기는 에이전트</title><style>'
    + css
    + "</style><main>"
    + header
    + abstract
    + facts
    + '<div class="content"><div class="column">'
    + left
    + '</div><div class="column">'
    + middle
    + '</div><div class="column">'
    + right
    + "</div></div>"
    + conclusion
    + footer
    + "</main></html>"
)

html_path = OUT / f"{STEM}.html"
pdf_path = OUT / f"{STEM}.pdf"
preview_path = OUT / f"{STEM}_preview.png"
html_path.write_text(html, encoding="utf-8")

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        headless=True, executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe"
    )
    page = browser.new_page(viewport={"width": 1600, "height": 2200}, device_scale_factor=1)
    page.goto(html_path.as_uri())
    page.evaluate("document.fonts.ready")
    measures = page.evaluate(
        """() => ({
          pageHeight:document.querySelector('main').getBoundingClientRect().height,
          contentHeight:document.querySelector('.content').getBoundingClientRect().height,
          columns:[...document.querySelectorAll('.column')].map(c=>({
            client:c.clientHeight,scroll:c.scrollHeight,
            last:c.lastElementChild.getBoundingClientRect().bottom-c.getBoundingClientRect().top
          })),
          footerBottom:document.querySelector('footer').getBoundingClientRect().bottom-
                       document.querySelector('main').getBoundingClientRect().top
        })"""
    )
    print("layout", measures)
    page.pdf(path=str(pdf_path), width="841mm", height="1189mm", print_background=True, prefer_css_page_size=True)
    browser.close()

doc = fitz.open(pdf_path)
if len(doc) != 1:
    raise RuntimeError(f"Expected one A0 page, got {len(doc)}")
pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.1, 1.1), alpha=False)
pix.save(preview_path)
print("created", pdf_path, html_path, preview_path)
