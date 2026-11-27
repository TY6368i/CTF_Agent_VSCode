// The topology observes dashboard snapshots. Its controls change the view only.
const nodes = {
  input: ['문제 입력', '선택한 실습의 이름과 자료 범위'],
  plan: ['Codex CLI', '분석과 계획 수립'],
  rag: ['지식 검색', '이전 실습 기록과 공개 자료의 검색 결과'],
  windows: ['Windows', '로컬 자료 읽기와 Windows 작업'],
  kali: ['Kali SSH', '등록된 Kali 환경에서의 실행'],
  evidence: ['결과 수집', '실행기가 반환한 출력과 종료 상태'],
  verdict: ['결과 검증', 'Flag 후보와 채점 근거'],
  report: ['Flag 보고', '실습의 최종 결과'],
};
const statusText = {
  idle: '대기', analysis: '분석', running: '진행 중', ready: '준비',
  success: '완료', failed: '오류 · 차단', replan: '재계획', historical: '마지막 관찰 · 실행 중',
};
const host = document.getElementById('graph');
const detail = document.getElementById('node-detail');
const views = [...document.querySelectorAll('button[data-view]')];
const fullscreenButton = document.getElementById('scene-expand');
const panel = document.getElementById('graph-panel');
const timeFormat = new Intl.DateTimeFormat('ko-KR', {hour12: false, timeStyle: 'medium'});

function element(tag, className, value) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (value != null) el.textContent = value;
  return el;
}

function isExecutor(name) {
  return name === 'windows' || name === 'kali';
}

function destinations(event) {
  if (event.environment === 'knowledge') return ['rag'];
  if (event.environment === 'system' && event.step === '문제 정보 등록') return ['input'];
  if (event.environment === 'system' && event.step === '첨부 파일 관찰') return ['evidence'];
  if (event.environment === 'system' && event.step === '작업 접수') return ['input'];
  if (event.kind === 'verification') return ['verdict'];
  if (event.kind === 'analysis' && /FTS5|지식\s*검색|knowledge search/i.test(event.step)) return ['rag'];
  if (isExecutor(event.environment)) {
    if (event.kind === 'result' || (event.kind === 'command' && event.exit_code != null)) {
      return [event.environment, 'evidence'];
    }
    return [event.environment];
  }
  if (event.environment === 'codex') return ['plan'];
  return ['report'];
}

function statusOf(event, afterFailure) {
  if (event.kind === 'error' || ['failed', 'blocked'].includes(event.status)) return 'failed';
  if (event.status === 'pending') return 'idle';
  if (event.kind === 'decision' && (afterFailure || /재계획|replan/i.test(event.step))) return 'replan';
  if (event.status === 'success') return 'success';
  return event.kind === 'analysis' ? 'analysis' : 'running';
}

function project(run) {
  const statuses = {};
  const records = {};
  for (const id of Object.keys(nodes)) {
    statuses[id] = 'idle';
    records[id] = [];
  }
  if (run) statuses.input = 'ready';
  let afterFailure = false;
  for (const event of run?.events ?? []) {
    const status = statusOf(event, afterFailure);
    for (const id of destinations(event)) {
      statuses[id] = status;
      records[id].push(event);
    }
    if (isExecutor(event.environment)) afterFailure = status === 'failed';
    if (event.kind === 'decision') afterFailure = false;
  }
  const ended = ['error', 'stopped', 'timed_out', 'completed', 'verified'].includes(run?.state)
    || (run?.state === 'blocked' && run.events.at(-1)?.step === '최종 보고');
  if (ended) {
    for (const id of ['windows', 'kali', 'evidence']) {
      if (statuses[id] === 'running') statuses[id] = 'historical';
    }
  }
  if (['candidate','multiple_candidates'].includes(run?.verdict)) statuses.verdict = 'running';
  if (run?.verdict === 'verified') statuses.verdict = 'success';
  if (run?.verdict === 'rejected') statuses.verdict = 'failed';
  return {statuses, records};
}

function pathFor(event, statuses) {
  const [target] = destinations(event);
  if (isExecutor(target)) {
    if (event.kind === 'command') return ['plan', target];
    if (event.kind === 'result') return [target, 'evidence'];
  }
  if (target === 'rag') return ['plan', 'rag'];
  if (event.kind === 'analysis' && target === 'plan') return ['input', 'plan'];
  if (event.kind === 'decision' && statuses.plan === 'replan') return ['evidence', 'plan'];
  if (target === 'verdict') return ['evidence', 'verdict'];
  return null;
}

let currentRun = null;
let selected = 'plan';
let view = 'iso';
let model = project(null);
let renderer;
let flow = null;
let flowTimer;
let pendingFlows = [];
let detailKey;

function drawScene() {
  renderer?.update({statuses: model.statuses, selected, flow});
}

function detailField(label, value, output = false) {
  if (value === '' || value == null) return [];
  const field = element('div', 'node-event-field');
  field.append(element('small', '', label), element(output ? 'pre' : 'p', '', String(value)));
  return [field];
}

function eventDetails(event, open) {
  const item = element('details', 'node-event');
  item.open = open;
  const line = element('summary', 'node-event-meta');
  const clock = event.at ? timeFormat.format(new Date(event.at * 1000)) : '';
  const states = {running:'실행 중', success:'완료', failed:'실패', blocked:'차단', pending:'대기'};
  line.append(element('strong', '', event.step), element('span', '', [clock, states[event.status]].filter(Boolean).join(' · ')));
  item.append(line,
    ...detailField('판단 근거', event.reason),
    ...detailField('명령', event.command, true),
    ...detailField(currentRun?.source === 'attachment' ? '자료 기록' : '표준 출력', event.output, true),
    ...detailField('표준 오류', event.stderr, true),
    ...detailField('오류 유형', event.error_type),
    ...detailField('종료 코드', event.exit_code),
    ...detailField('소요 시간', event.duration_seconds == null ? null : event.duration_seconds.toFixed(2) + '초'),
    ...detailField('다음 행동', event.next_plan));
  return item;
}

function renderDetails() {
  const rows = model.records[selected];
  const state = model.statuses[selected];
  const key = [currentRun?.id, selected, state, rows.at(-1)?.id, currentRun?.verdict, currentRun?.candidate].join('/');
  if (key === detailKey) return;
  detailKey = key;
  const [name, description] = nodes[selected];
  const title = element('div', 'node-summary');
  const hasCandidate = ['candidate','multiple_candidates'].includes(currentRun?.verdict);
  const stateLabel = selected === 'verdict' && hasCandidate ? '미검증 후보' : statusText[state];
  const badge = element('span', 'node-status', stateLabel);
  badge.dataset.status = state;
  title.append(element('h3', '', name), badge);
  detail.replaceChildren(title, element('p','node-description',description));
  if (selected === 'input' && currentRun) {
    detail.append(...detailField('문제', currentRun.title), ...detailField('범위', currentRun.target));
  }
  if (selected === 'verdict' && currentRun?.candidate) {
    detail.append(...detailField('후보', currentRun.candidate, true),
      ...detailField('검증 출처', currentRun.verification_source),
      ...detailField('검증 근거', currentRun.verification_evidence, true));
  }
  if (rows.length) {
    for (const [i, row] of rows.slice(-8).reverse().entries()) detail.append(eventDetails(row, i === 0));
  } else if (detail.childElementCount === 2) {
    detail.append(element('p','node-empty', currentRun ? '기록된 이벤트가 없습니다.' : '실행 세션을 선택하면 기록이 표시됩니다.'));
  }
}

function selectNode(id) {
  if (!Object.hasOwn(nodes, id)) return;
  selected = id;
  drawScene();
  renderDetails();
}

function playNextFlow() {
  flow = pendingFlows.shift() ?? null;
  drawScene();
  if (flow) flowTimer = setTimeout(playNextFlow, 1800);
}

function receive(run, newLiveRun = false) {
  const last = run?.events?.at(-1);
  const changedRun = currentRun?.id !== run?.id;
  const oldId = changedRun ? 0 : currentRun?.events?.at(-1)?.id ?? 0;
  model = project(run);
  if (changedRun) {
    if (run?.source === 'attachment') {
      selected = model.records.verdict.length ? 'verdict' : model.records.evidence.length ? 'evidence' : 'input';
    }
    clearTimeout(flowTimer);
    pendingFlows = [];
    flow = null;
  }
  if ((!changedRun || newLiveRun) && last && last.id > oldId) {
    // A fast command and its response often arrive in the same poll.
    for (const event of run.events.filter(row => row.id > oldId)) {
      const age = Date.now() / 1000 - event.at;
      if (age < -1 || age > 6 || event.status === 'pending') continue;
      const path = pathFor(event, model.statuses);
      if (path) pendingFlows.push({from: path[0], to: path[1], key: run.id + '/' + event.id});
    }
    pendingFlows = pendingFlows.slice(-3);
    if (!flow && pendingFlows.length) playNextFlow();
  }
  currentRun = run;
  drawScene();
  renderDetails();
}

function showFallback() {
  renderer?.destroy?.();
  const fallback = element('div', 'graph-fallback');
  const buttons = {};
  for (const [layer, ids] of [
    ['분석', ['input','plan','rag']], ['실행', ['windows','kali']], ['검증', ['evidence','verdict','report']],
  ]) {
    const band = element('section','fallback-band');
    band.append(element('h4','',layer));
    for (const id of ids) {
      const button = element('button', 'fallback-node', nodes[id][0]);
      button.type = 'button';
      button.dataset.node = id;
      button.addEventListener('click', () => selectNode(id));
      buttons[id] = button;
      band.append(button);
    }
    fallback.append(band);
  }
  host.replaceChildren(fallback);
  for (const button of views) button.disabled = true;
  const indicator = document.getElementById('graph-mode');
  if (indicator) indicator.textContent = '2D 보기';
  renderer = {
    update({statuses, selected}) {
      for (const [id, button] of Object.entries(buttons)) {
        button.dataset.status = statuses[id];
        button.setAttribute('aria-label', nodes[id][0] + ' · ' + statusText[statuses[id]]);
        button.setAttribute('aria-pressed', String(id === selected));
      }
    },
  };
  drawScene();
}

for (const button of views) {
  button.addEventListener('click', () => {
    view = button.dataset.view;
    for (const item of views) item.setAttribute('aria-pressed', String(item === button));
    renderer?.setView?.(view);
  });
}

if (fullscreenButton && panel && document.fullscreenEnabled) {
  fullscreenButton.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement === panel) await document.exitFullscreen();
      else await panel.requestFullscreen();
    } catch {
      fullscreenButton.hidden = true;
    }
  });
  document.addEventListener('fullscreenchange', () => {
    const expanded = document.fullscreenElement === panel;
    fullscreenButton.setAttribute('aria-pressed', String(expanded));
    fullscreenButton.setAttribute('aria-label', expanded ? '전체 화면 닫기' : '전체 화면');
    fullscreenButton.title = expanded ? '전체 화면 닫기 (Esc)' : '전체 화면';
  });
} else if (fullscreenButton) {
  fullscreenButton.hidden = true;
}

document.addEventListener('dashboard:run', event => receive(event.detail, event.newLiveRun));
receive(window.dashboardRun ?? null);
try {
  const {mountScene} = await import('./topology-scene.js');
  renderer = mountScene(host, {onSelect: selectNode});
  renderer.setView(view);
  drawScene();
  host.addEventListener('webglcontextlost', showFallback, {once:true, capture:true});
} catch {
  showFallback();
}
