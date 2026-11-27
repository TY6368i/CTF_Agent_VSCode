import {setupDreamhackImport} from './dreamhack.js';

const byId = id => document.getElementById(id);
const timeText = time => new Date(time * 1000).toLocaleTimeString('ko-KR', {hour12:false});
const names = {
  created:'대기', pending:'대기', running:'진행 중', success:'성공', completed:'종료', checked:'점검 완료',
  failed:'실패', error:'오류', timed_out:'시간 초과', stopped:'중지', blocked:'차단',
  verified:'검증 완료', awaiting_verification:'검증 대기'
};
const sources = [['codex','Codex CLI','#66bbff'], ['windows','Windows','#b094f0'], ['kali','Kali SSH','#63d6bd'], ['knowledge','지식 검색','#8bcee8'], ['system','System','#dcb36a']];
const sourceNames = {agent:'에이전트', attachment:'문제 자료', manual:'수동 기록', demo:'데모', unknown:'기존 기록'};
// An empty selection follows the most recent agent run. A specific ID pins history.
let pinned = '';
let lastFollowedId;
let runListKey = null;
let publishedKey = null;
let activeRead = null;
let searchId = 0;

async function api(path, body, signal) {
  const options = body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)};
  const response = await fetch(path, {...options, cache:'no-store', signal});
  if (!response.ok) throw new Error('조회 또는 저장 실패 (HTTP ' + response.status + ')');
  return response.json();
}
function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function updateList(rows) {
  const latest = rows.find(row => row.source === 'agent');
  const key = JSON.stringify([pinned,rows.map(row => [row.id,row.title,row.category,row.source])]);
  if (key !== runListKey) {
    let label = '자동 추적 · 에이전트 실행 대기';
    if (latest) label = '자동 추적 · ' + latest.title;
    else if (rows.length && rows.every(row => !('source' in row))) {
      label = '자동 추적 사용 시 Windows 작업창 재시작 필요';
    }
    const options = [new Option(label, '')];
    for (const row of rows) {
      const source = sourceNames[row.source] || sourceNames.unknown;
      options.push(new Option(source + ' · ' + row.category.toUpperCase() + ' · ' + row.title, row.id));
    }
    // The recent list is bounded. A pinned run can still be read by its ID.
    if (pinned && !rows.some(row => row.id === pinned)) {
      options.push(new Option('선택한 기록 · ' + (window.dashboardRun?.title || pinned), pinned));
    }
    byId('runs').replaceChildren(...options);
    runListKey = key;
  }
  byId('runs').value = pinned;
  return pinned || latest?.id || '';
}
function elapsed(run) {
  if (!run) return '—';
  const closed = ['completed','stopped','error','timed_out','verified'].includes(run.state);
  const end = closed ? (run.events.at(-1)?.at ?? run.started_at) : Date.now()/1000;
  const seconds = Math.max(0,Math.floor(end - run.started_at));
  return [Math.floor(seconds/60), seconds%60].map(n => String(n).padStart(2,'0')).join(':');
}
function renderStats(run, events) {
  byId('state').textContent = run ? names[run.state] || run.state : '대기';
  byId('session-title').textContent = run?.title || (pinned ? '기록 조회 중' : '에이전트 실행 대기');
  byId('event-count').textContent = String(events.length);
  byId('session-meta').textContent = run ? [sourceNames[run.source] || sourceNames.unknown,
    run.category.toUpperCase(),run.target,
    run.time_limit_seconds ? '제한 ' + run.time_limit_seconds + '초' : '시간 제한 없음',run.id].join(' · ') : '';
  const verdicts = {candidate:'미검증 후보', multiple_candidates:'미검증 후보 여러 개 · 결과 검증 노드 참조', verified:'검증 완료', rejected:'후보 거절'};
  byId('verdict').textContent = [verdicts[run?.verdict] || '후보 없음',run?.candidate].filter(Boolean).join(' · ');
  byId('verdict').title = [run?.verification_source,run?.verification_evidence].filter(Boolean).join(' · ');
  const bars = sources.map(([env,label,ink]) => {
    const count = events.filter(e => e.environment === env).length;
    const row = make('div',null,'env-bar');
    const track = make('span',null,'bar-track');
    const fill = make('i');
    fill.style.setProperty('--ink',ink);
    fill.style.width = (events.length ? 100 * count/events.length : 0) + '%';
    track.append(fill); row.append(make('span',label),track,make('b',String(count)));
    return row;
  });
  byId('environment-bars').replaceChildren(...bars);
}
function renderLogs(events) {
  const rows = events.slice().reverse().map(e => {
    const row = make('article', null, 'event-row');
    row.append(make('time',timeText(e.at)),make('small',e.environment.toUpperCase()),make('strong',e.step),make('span',names[e.status] || e.status));
    if (e.reason) row.append(make('p',e.reason));
    if (e.command) row.append(make('pre',e.command));
    if (e.output) row.append(make('pre',e.output));
    if (e.stderr) row.append(make('pre',e.stderr));
    return row;
  });
  byId('events').replaceChildren(...(rows.length ? rows : [make('p','기록된 실행 이벤트가 없습니다.','empty')]));
  const terminal = events.filter(e => ['kali','windows'].includes(e.environment)).slice(-25);
  byId('terminal-log').textContent = terminal.map(e => [
    '[' + timeText(e.at) + ' ' + e.environment + '] ' + (e.command || e.step), e.output, e.stderr
  ].filter(Boolean).join('\n')).join('\n\n') || '출력 대기 중';
}
function publish(run, newlyStarted = false) {
  byId('elapsed').textContent = elapsed(run);
  const events = run?.events || [];
  const key = JSON.stringify([pinned,run?.id, run?.state, run?.verdict,run?.candidate,run?.verification_source,run?.verification_evidence,events.at(-1)?.id,events.length]);
  if (key === publishedKey) return;
  publishedKey = key;
  renderStats(run,events);
  renderLogs(events);
  window.dashboardRun = run;
  const event = new CustomEvent('dashboard:run',{detail:run});
  event.newLiveRun = newlyStarted;
  document.dispatchEvent(event);
}
async function refresh() {
  if (activeRead) return;
  const request = new AbortController();
  activeRead = request;
  try {
    const rows = await api('/api/runs', undefined, request.signal);
    if (request.signal.aborted) return;
    const id = updateList(rows);
    if (window.dashboardRun && window.dashboardRun.id !== id) publish(null);
    const run = id ? await api('/api/runs/' + encodeURIComponent(id), undefined, request.signal) : null;
    if (request.signal.aborted) return;
    // Only animate the first batch when this open page actually saw the handover.
    const age = run ? Date.now()/1000 - run.started_at : Infinity;
    const newLiveRun = !pinned && run?.source === 'agent' && lastFollowedId !== undefined
      && id !== lastFollowedId && age >= -1 && age <= 6;
    publish(run, newLiveRun);
    if (!pinned) lastFollowedId = id;
    byId('connection').textContent = '대시보드 연결됨';
    byId('connection').dataset.state = 'online';
  } catch {
    if (request.signal.aborted) return;
    lastFollowedId = undefined;
    byId('connection').textContent = '연결 끊김';
    byId('connection').dataset.state = 'offline';
  } finally {
    if (activeRead === request) activeRead = null;
  }
}
function selectSession(id) {
  pinned = id;
  lastFollowedId = undefined;
  activeRead?.abort();
  activeRead = null;
  publish(null);
  return refresh();
}
byId('runs').addEventListener('change', e => selectSession(e.target.value));
setupDreamhackImport(selectSession);
document.querySelectorAll('[data-log]').forEach(button => button.onclick = () => {
  document.querySelectorAll('[data-log]').forEach(item => {
    const active = item === button;
    item.setAttribute('aria-pressed',String(active));
    byId(item.dataset.log).hidden = !active;
  });
});
async function knowledge() {
  const revision = ++searchId;
  try {
    const rows = await api('/api/knowledge?q=' + encodeURIComponent(byId('search').value));
    if (revision !== searchId) return;
    const articles = rows.map(row => {
      const article = make('article');
      article.append(make('strong',row.title),make('small',' · ' + row.category.toUpperCase()),make('p',row.content.slice(0,230)));
      return article;
    });
    byId('knowledge').replaceChildren(...(articles.length ? articles : [make('p','검색 결과가 없습니다.')]));
  } catch(e) { if (revision === searchId) byId('knowledge').textContent=e.message; }
}
byId('search').oninput = knowledge;
byId('knowledge-form').onsubmit = async event => {
  event.preventDefault();
  try {
    await api('/api/knowledge',{title:byId('k-title').value,category:byId('k-category').value,tags:byId('k-tags').value,content:byId('k-content').value});
    byId('knowledge-form').reset(); byId('knowledge-message').textContent = '풀이 기록을 저장했습니다.';
    await knowledge();
  } catch(e) { byId('knowledge-message').textContent = e.message; }
};
byId('run-form').onsubmit = async event => {
  event.preventDefault();
  try {
    const run = await api('/api/runs',{title:byId('run-title').value,category:byId('run-category').value,target:'authorized-lab',time_limit_seconds:1200});
    byId('run-form').reset(); byId('session-message').textContent='빈 세션을 생성했습니다.'; await selectSession(run.id);
  } catch(e) { byId('session-message').textContent=e.message; }
};
byId('demo').onclick = async () => {
  try {
    const demo=await api('/api/demo',{});
    byId('session-message').textContent='데모 기록을 생성했습니다.'; await selectSession(demo.run_id);
  } catch(e) { byId('session-message').textContent=e.message; }
};
function markNav() {
  const fragment = location.hash || '#overview';
  document.querySelectorAll('nav a').forEach(a => {
    if (a.hash === fragment) a.setAttribute('aria-current','location');
    else a.removeAttribute('aria-current');
  });
}
markNav(); window.addEventListener('hashchange',markNav);
refresh(); setInterval(refresh,1000); knowledge();
