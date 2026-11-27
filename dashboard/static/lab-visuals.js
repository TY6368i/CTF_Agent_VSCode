import { FLOW, ROUTES } from './lab-routes.js';

const byId = id => document.getElementById(id);
const kinds = ['site', 'flow', 'latency', 'verdict'];
const timeFormat = new Intl.DateTimeFormat('ko-KR', { dateStyle: 'long', timeStyle: 'medium' });
const numberFormat = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 2 });
const origins = { local: '로컬 측정', vm_import: 'VM 가져오기', example: '예시 · Kali VM' };
const scenarios = { normal: '정상 운영', maintenance: '서비스 점검' };
const tones = { pending: '#7b879d', match: '#69ddd0', mismatch: '#ff937e' };

let report = null;
let origin = '';
let routeKey = '/';
let flowKey = 'probe';
let scenes;

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function showLog(kind) {
  for (const name of ['http', 'scenario']) {
    byId(name + '-block').hidden = name !== kind;
    byId('show-' + name).setAttribute('aria-pressed', String(kind === name));
  }
}
byId('show-http').onclick = () => showLog('http');
byId('show-scenario').onclick = () => showLog('scenario');

// Move the existing panel so its canvas, camera and keyboard controls stay in sync.
const focusDialog = byId('lab-focus');
let focusOrigin;
function restorePanel() {
  if (!focusOrigin) return;
  const { panel, placeholder, button } = focusOrigin;
  placeholder.replaceWith(panel);
  focusOrigin = null;
  button.focus({ preventScroll: true });
}
for (const button of document.querySelectorAll('[data-expand]')) {
  button.addEventListener('click', () => {
    const panel = button.closest('.lab-panel');
    const placeholder = document.createComment('expanded lab panel');
    panel.before(placeholder);
    focusOrigin = { panel, placeholder, button };
    byId('focus-content').append(panel);
    focusDialog.setAttribute('aria-labelledby', panel.querySelector('h2').id);
    focusDialog.showModal();
    byId('focus-close').focus();
  });
}
byId('focus-close').addEventListener('click', () => focusDialog.close());
focusDialog.addEventListener('close', restorePanel);
window.addEventListener('beforeprint', () => {
  if (focusDialog.open) {
    focusDialog.close();
    restorePanel();
  }
});

function milliseconds(value) {
  return Number.isFinite(value) ? numberFormat.format(value) + ' ms' : '미측정';
}

function observe(path) {
  return report?.observations.find(row => row.path === path);
}

function verdict(row) {
  if (!row) return '대기';
  return row.status === row.expected_status ? '일치' : '불일치';
}

function nodeValues(kind, item) {
  if (kind === 'flow') {
    const labels = { probe: 'GET', site: 'HTTP', store: report ? report.observations.length + '건' : '대기' };
    return { tone: item.color, value: labels[item.key] };
  }
  const row = observe(item.path);
  if (kind === 'latency') return { tone: item.color, value: milliseconds(row?.elapsed_ms) };
  if (kind === 'site') return { tone: item.color, value: String(row?.status ?? '대기') };
  const tone = !row ? tones.pending : row.status === row.expected_status ? tones.match : tones.mismatch;
  return { tone, value: verdict(row) };
}

function flowDetail() {
  const n = report?.observations.length;
  if (flowKey === 'probe') return report ? `점검기가 고정 경로 ${n}곳에 GET 요청을 보냈습니다.` : '점검기는 지정한 네 경로에 GET 요청을 보냅니다.';
  if (flowKey === 'site') return report ? `${report.site}에서 경로별 HTTP 응답 ${n}건을 받았습니다.` : '가상 사이트가 경로별 HTTP 요청에 응답합니다.';
  return report ? `${origin} · 응답 코드와 소요 시간 ${n}건이 기록됐습니다.` : '점검을 실행하면 응답 코드와 소요 시간을 기록합니다.';
}

function panelDetail(kind) {
  if (kind === 'flow') return flowDetail();
  const item = ROUTES.find(entry => entry.path === routeKey);
  const row = observe(routeKey);
  if (!row) return `${routeKey} · ${item.name} · 측정 기록 대기`;
  if (kind === 'site') return `${item.name} · GET ${routeKey} → HTTP ${row.status}`;
  if (kind === 'latency') return `${routeKey} · 요청부터 응답 본문 수신까지 ${milliseconds(row.elapsed_ms)}`;
  return `${routeKey} · 예상 ${row.expected_status} / 관찰 ${row.status} · ${verdict(row)}`;
}

function select(kind, key) {
  if (kind === 'flow') flowKey = key;
  else routeKey = key;
  for (const view of kinds) {
    const currentKey = view === 'flow' ? flowKey : routeKey;
    for (const button of document.querySelectorAll(`[data-choices="${view}"] button`)) {
      button.setAttribute('aria-pressed', String(button.dataset.key === currentKey));
    }
    for (const item of document.querySelectorAll(`[data-fallback="${view}"] .fallback-item`)) {
      item.dataset.selected = String(item.dataset.key === currentKey);
    }
    document.querySelector(`[data-detail="${view}"]`).textContent = panelDetail(view);
    scenes?.select(view, currentKey);
  }
}

function drawPanels() {
  const rows = report?.observations || [];
  const maxTime = Math.max(0, ...rows.map(row => row.elapsed_ms));
  const matches = rows.filter(row => row.status === row.expected_status).length;
  const metrics = {
    site: report?.site || '별빛 자료관', flow: rows.length ? `GET ${rows.length}건` : '측정 대기',
    latency: rows.length ? `최대 ${milliseconds(maxTime)}` : '미측정',
    verdict: rows.length ? `${matches} / ${rows.length} 일치` : '검증 대기',
  };
  for (const kind of kinds) {
    const choices = document.querySelector(`[data-choices="${kind}"]`);
    const fallback = document.querySelector(`[data-fallback="${kind}"]`);
    document.querySelector(`[data-metric="${kind}"]`).textContent = metrics[kind];
    const buttons = [], tiles = [];
    for (const item of kind === 'flow' ? FLOW : ROUTES) {
      const key = item.key ?? item.path;
      const label = kind === 'flow' ? item.name : item.path;
      const { tone, value } = nodeValues(kind, item);
      const button = element('button');
      button.type = 'button';
      button.dataset.key = key;
      button.style.setProperty('--tone', tone);
      button.append(element('i'), element('span', label), element('small', value));
      button.addEventListener('click', () => select(kind, key));
      buttons.push(button);
      const tile = element('span', null, 'fallback-item');
      tile.dataset.key = key;
      if (kind === 'verdict') {
        const row = observe(key);
        tile.dataset.state = !row ? 'pending' : row.status === row.expected_status ? 'ok' : 'bad';
      }
      tile.style.setProperty('--tone', tone);
      if (kind === 'latency') {
        const fraction = maxTime > 0 ? (observe(key)?.elapsed_ms ?? 0) / maxTime : 0;
        tile.style.setProperty('--bar', (fraction * 100) + '%');
      }
      tile.append(element('i'), element('b', label), element('small', value));
      tiles.push(tile);
    }
    choices.replaceChildren(...buttons);
    fallback.replaceChildren(...tiles);
  }
  const percent = rows.length ? Math.round(100 * matches / rows.length) + '%' : '0%';
  byId('match-percent').textContent = rows.length ? percent : '—';
  byId('match-ring').style.setProperty('--percent', percent);
  byId('match-ring').classList.toggle('partial', rows.length > 0 && matches < rows.length);
  byId('report-verdict').textContent = !rows.length ? '측정 대기' : matches === rows.length ? '예상 응답 일치' : '응답 불일치';
  byId('report-count').textContent = rows.length ? `전체 ${rows.length}건 중 ${matches}건 일치 · ${rows.length - matches}건 불일치` : '측정 기록이 없습니다.';
}

function drawEvidence() {
  const body = byId('http-rows');
  body.replaceChildren();
  for (const item of ROUTES) {
    const row = observe(item.path);
    const tr = element('tr', null, row && (row.status === row.expected_status ? 'ok' : 'bad'));
    const status = element('td');
    const code = element('span', row?.status ?? '대기', 'code');
    if (row) code.setAttribute('aria-label', `${row.status} · 예상 ${verdict(row)}`);
    status.append(code);
    tr.append(element('td', item.path), element('td', item.expected_status), status, element('td', milliseconds(row?.elapsed_ms)));
    body.append(tr);
  }
  const events = byId('scenario-rows');
  events.replaceChildren();
  for (const event of report?.scenario_events || []) {
    const li = element('li');
    li.append(element('strong', event.label), element('p', event.detail));
    events.append(li);
  }
  if (!events.childElementCount) events.append(element('li', '기록된 모의 훈련 이벤트가 없습니다.'));
}

export function renderLab(nextReport, meta = {}) {
  report = nextReport;
  origin = origins[meta.origin] || '대기 중';
  for (const el of document.querySelectorAll('[data-origin]')) el.textContent = origin;
  byId('run-time').textContent = report ? timeFormat.format(new Date(report.started_at)) : '—';
  byId('run-scenario').textContent = report ? scenarios[report.scenario] || '기록 없음' : '—';
  byId('run-id').textContent = report?.id || '—';
  byId('print-site').textContent = report?.site || '별빛 자료관';
  byId('lab-print').disabled = !report;
  drawEvidence();
  drawPanels();
  scenes?.update(report);
  select('site', report?.observations.find(row => row.status !== row.expected_status)?.path ?? '/');
}

renderLab(null);
// Keep report data, navigation and print available if the GPU module cannot load.
import('./lab-scenes.js').then(({ mountLabScenes }) => {
  scenes = mountLabScenes({ onSelect: select });
  scenes.update(report);
  select('site', routeKey);
}).catch(() => {});
