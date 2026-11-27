from pathlib import Path
source = Path('output/pdf/build_lam_showcase.py').read_text(encoding='utf8')
exec(source[:source.rindex('exec(src[')])
hero = '<header><div class="headcopy"><div class="eyebrow">캡스톤디자인　 /　 AI · 사이버보안</div><h1>CTF에서 실제 웹과<br>내부망 검증까지</h1><h3>LAM 기반 사이버보안 훈련·점검 시스템</h3><p>CTF에서는 정답의 근거를 추적하고, 실제 웹사이트에서는 신뢰하기 어려운 기록을 받아들이는지 점검한다. 내부망에서는 접근을 허용하거나 거부해야 할 경로가 설계대로 동작하는지 검증한다.</p><small>발표자　[이름]　　 소속　[대학 · 학과]</small></div><figure>'+pic(0)+'<figcaption>시제품 관제 화면　·　분석 / 실행 / 검증</figcaption></figure></header>'
band='<div class="loop">'+''.join('<div><b>'+a+'</b><span>'+b+'</span></div>' for a,b in [('CTF 문제 풀이','출력에서 플래그 후보 확인'),('실제 사이트 점검','익명 요청의 처리 결과 분석'),('내부망 보안 검증','접근 정책과 응답 대조')])+'</div>'
intro=panel('시스템 설계','세 환경에서 다른 질문을 검증한다',p('Windows에서 자료를 선택하고 목표를 입력하면, 에이전트가 계획을 세워 Kali SSH 실행 결과를 읽고 다음 행동을 결정한다. 실행 요청과 관찰 결과를 세션에 연결해 훈련자는 최종 판정의 근거를 되짚을 수 있다. 환경마다 무엇을 성공 또는 문제로 볼지 먼저 정한다.'))
ctf=panel('사례 01　CTF 문제 풀이','MTaquitous에서 플래그 후보를 확인했다',p('후보를 확인한 세션에는 실행 이력 78건이 남았다. 원격 출력에서 플래그 후보가 발견됐으며 최종 획득은 실험자가 별도로 확인했다. 해당 결과 파일에는 플랫폼 승인 여부가 미확인으로 기록됐다.')+bars([('입력 필요·중지·일시정지',15,'15회'),('오류',3,'3회'),('완료 · 후보 확인',1,'1회')],15)+'<small>그림 1. 문제명이 확인된 동일 문제의 19개 실행 세션.</small>'+p('19개 세션의 현재 이력은 총 862건이었다. 가장 긴 세션은 135건에서 추가 입력이 필요해 멈췄다. 실행이 길었다는 사실과 정답 근거를 찾았다는 사실은 별도의 기록으로 확인했다.'))
web=panel('사례 02　실제 사이트 보안 점검','사이트가 제출자의 주장을 그대로 받아들이는가?',sub('검증 항목　기록 무결성 · 익명 데이터 노출')+table([['점검 질문','저장된 관찰 결과'],['익명 사용자가 제출한 검증되지 않은 인증 결과를 수용하는가?','합성 테스트 기록 1건에 HTTP 201 응답. 실행 결과는 수용(accepted)으로 기록.'],['익명 사용자에게 기존 데이터가 노출되는가?','별도 읽기 점검 2회에서 익명 DB 행 노출을 확인하지 못함.']])+p('프로젝트 사이트가 검증되지 않은 reCAPTCHA 성공·점수 주장을 담은 기록을 수용했다. 운영 통계나 사후 감사에 이 값을 사용한다면 기록의 신뢰성이 떨어질 수 있다. 응답으로 확인한 범위는 요청 수용까지이며, 영구 저장 여부는 관리자 화면의 대조가 필요하다.')+'<small>근거　웹 무결성 결과 파일 1건과 웹 읽기 점검 결과 파일 2건.</small>')
internal=R.split('</section>')[0]+'</section>'
internal=internal.replace('04　내부망 실습 사례','사례 03　내부망 보안 검증').replace('403도 훈련의 정답이 될 수 있다','접근 거부가 정상 동작인 경로를 검증한다')
evaluation=L.split('<section>')[-1]
evaluation='<section>'+evaluation.replace('03　검증 계획','후속 평가　CTF 성능 비교')
uses=panel('활용과 한계','훈련 후 강평에 쓸 수 있는 세 가지 근거',p('CTF 해설에는 후보가 나온 출력과 중단 이유를, 웹 점검 보고서에는 실제 응답과 추가 확인 사항을, 내부망 점검표에는 경로별 기대값과 관찰값을 담는다. 학습자는 각 판단이 어떤 증거에서 나왔는지 확인할 수 있다.')+p('관측 범위는 CTF 한 문제의 반복 실행, 프로젝트 웹사이트 한 곳, 내부망의 네 경로다. 교육기관·보안기업과의 개념검증을 거쳐 민간 보안 교육 및 국방 사이버 훈련의 문제 검증·사후 강평에 적용할 가능성을 검토한다.'))
intro += '<div class="proof"><b>실행 결과를 읽는 순서</b><p>① 무엇을 기대했는가<br>② 실제로 어떤 출력이 돌아왔는가<br>③ 그 출력으로 어디까지 확인할 수 있는가</p></div>'
ctf += '<div class="metrics">'+metric('135건','가장 긴 세션 · 입력 필요')+metric('78건','후보 확인 세션 · 완료')+'</div>'
css += '.proof{border-left:2mm solid #168578;background:#edf5f1;padding:4mm 7mm}.proof b{font-size:9mm}.proof p{font-size:8.4mm}.loop div{width:33.33%}.col{gap:4mm}.col h2{font-size:11.8mm}header figure img{height:170mm}'
doc='<!doctype html><html lang="ko"><meta charset="utf-8"><title>CTF에서 실제 웹과 내부망 검증까지</title><style>'+css+'</style><main>'+hero+band+'<div class="cols"><div class="col">'+intro+ctf+web+'</div><div class="col">'+internal+evaluation+uses+'</div></div><div class="end"><b>결론　</b>실습 문제에서는 정답 후보를 확인했고, 실제 사이트에서는 신뢰할 수 없는 기록이 수용되는 지점을 관찰했다. 내부망에서는 오류 코드를 포함한 네 응답이 모두 접근 정책의 기대값과 일치했다. 세 결과는 서로 다른 보안 판단을 실제 출력과 연결해 설명한다.</div><footer>자료　학생 연구계획서 · CTF 세션 및 결과 기록 · 웹 읽기·무결성 점검 기록 · 내부망 로컬 HTTP 점검 (2026.11.20)</footer></main></html>'
exec(src[src.index('with sync_playwright() as pw:'):].replace('CTF_academic_full','LAM_three_domains').replace('range(110,78,-1)','range(121,68,-1)'))
