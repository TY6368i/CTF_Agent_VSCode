import { renderLab } from './lab-visuals.js';

const token = document.querySelector('meta[name="ctf-token"]').content;
const runButton = document.getElementById('lab-run');
const scenario = document.getElementById('lab-scenario');
const importInput = document.getElementById('lab-import');
const history = document.getElementById('lab-history');
const printButton = document.getElementById('lab-print');
const notice = document.getElementById('lab-notice');

let busy = false;
let displayedId = '';

function announce(message, isError = false) {
  notice.textContent = message;
  notice.dataset.state = isError ? 'error' : 'ready';
}

function setBusy(value) {
  busy = value;
  runButton.disabled = value;
  scenario.disabled = value;
  importInput.disabled = value;
  history.disabled = value;
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { 'X-CTF-Token': token, ...(options.headers || {}) },
    cache: 'no-store',
  });
  if (!response.ok) {
    let detail = '';
    try {
      const body = await response.json();
      detail = typeof body.detail === 'string' ? body.detail : '';
    } catch {
      // The status code still explains an unexpected non-JSON response.
    }
    throw new Error(detail || `요청 실패 (${response.status})`);
  }
  return response.json();
}

function reportLabel(entry) {
  const source = entry.origin === 'vm_import' ? 'VM 가져오기' : '로컬 측정';
  const time = new Date(entry.started_at);
  const date = Number.isNaN(time.getTime()) ? entry.started_at : time.toLocaleString('ko-KR');
  return `${source} · ${date} · ${entry.site}`;
}

async function refreshHistory(selectedId) {
  const entries = await request('/api/lab/reports');
  history.replaceChildren();
  for (const entry of entries) {
    history.add(new Option(reportLabel(entry), entry.id));
  }
  history.add(new Option('예시 · Kali VM · 서비스 점검', 'example'));
  const requested = selectedId === 'example' || entries.some(entry => entry.id === selectedId);
  await loadReport(requested ? selectedId : entries[0]?.id || 'example');
}

async function loadReport(id) {
  const saved = await request(id === 'example' ? '/api/lab/example' : `/api/lab/reports/${encodeURIComponent(id)}`);
  renderLab(saved.report, { origin: saved.origin });
  displayedId = history.value = id;
  const link = new URL(location.href);
  link.searchParams.set('report', id);
  window.history.replaceState(null, '', link);
  const messages = {
    example: '이전에 Kali VM에서 측정한 예시입니다.',
    local: '로컬 HTTP 관찰 기록을 표시합니다.',
    vm_import: 'VM에서 가져온 관찰 기록을 표시합니다.',
  };
  announce(messages[saved.origin]);
}

async function runAction(action, workingMessage) {
  if (busy) return;
  setBusy(true);
  announce(workingMessage);
  try {
    await action();
  } catch (error) {
    history.value = displayedId;
    announce(error instanceof Error ? error.message : '기록을 불러오지 못했습니다.', true);
  } finally {
    setBusy(false);
  }
}

runButton.addEventListener('click', () => runAction(async () => {
  const result = await request(`/api/lab/local?scenario=${encodeURIComponent(scenario.value)}`, { method: 'POST' });
  await refreshHistory(result.report.id);
  announce('로컬 HTTP 응답 네 건을 측정하고 기록했습니다.');
}, '로컬 사이트의 HTTP 응답을 측정하는 중입니다.'));

history.addEventListener('change', () => runAction(async () => {
  if (history.value) await loadReport(history.value);
}, '선택한 기록을 불러오는 중입니다.'));

importInput.addEventListener('change', () => runAction(async () => {
  const file = importInput.files?.[0];
  if (!file) return;
  try {
    if (file.size > 32 * 1024) throw new Error('JSON 기록은 32 KiB까지 가져올 수 있습니다.');
    const result = await request('/api/lab/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: await file.text(),
    });
    await refreshHistory(result.report.id);
    announce(result.origin === 'vm_import'
      ? 'VM 기록을 저장하고 표시했습니다.'
      : '이미 저장된 로컬 기록을 표시했습니다.');
  } finally {
    importInput.value = '';
  }
}, 'VM 기록을 확인하는 중입니다.'));

printButton.addEventListener('click', () => {
  if (!printButton.disabled) window.print();
});

runAction(() => refreshHistory(new URLSearchParams(location.search).get('report')),
  '저장된 기록을 확인하는 중입니다.');
