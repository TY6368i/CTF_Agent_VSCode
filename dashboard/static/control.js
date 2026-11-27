(() => {
  const folderButton = document.getElementById('choose-folder');
  const fileButton = document.getElementById('choose-file');
  const imageButton = document.getElementById('choose-image');
  const referenceButton = document.getElementById('choose-reference');
  const goalInput = document.getElementById('goal-input');
  const message = document.getElementById('control-message');
  const workerStatus = document.getElementById('worker-status');
  const form = document.getElementById('chat-form');
  const startButton = document.getElementById('start-goal');
  const history = document.getElementById('chat-history');
  const panel = document.getElementById('dialog-panel');
  const mode = document.getElementById('dialog-mode');
  const minutes = document.getElementById('dialog-minutes');
  const dialogStart = document.getElementById('dialog-start');
  const pause = document.getElementById('dialog-pause');
  const resume = document.getElementById('dialog-resume');
  const end = document.getElementById('dialog-end');
  const tokenHeader = {'X-CTF-Token': window.CTF_CONTROL_TOKEN};
  let shown = [];
  let posting = false;
  let workerBusy = false;
  let dialog = null;
  let controllerConnected = false;

  function controls() {
    const status = dialog?.status;
    const idle = status === 'idle';
    const expired = status === 'expired';
    const locked = posting || workerBusy || !controllerConnected;
    startButton.disabled = locked || expired;
    panel.hidden = !dialog;
    panel.disabled = !controllerConnected || !dialog;
    document.getElementById('dialog-mode-label').hidden = !idle;
    mode.disabled = locked;
    const hasMinutes = (idle && mode.value === 'timed') || expired;
    document.getElementById('dialog-duration').hidden = !hasMinutes;
    minutes.disabled = locked || !hasMinutes;
    dialogStart.hidden = !idle;
    dialogStart.disabled = locked;
    pause.hidden = status !== 'active';
    pause.disabled = posting || !controllerConnected;
    resume.hidden = !['active','paused','expired'].includes(status);
    resume.disabled = locked;
    resume.textContent = expired ? '시간 연장' : '이어서 대화';
    end.hidden = idle;
    end.disabled = locked;
    end.textContent = status === 'completed' ? '닫기' : '목표 종료';
  }

  function renderDialog(next) {
    if (next && next.status !== 'idle' && next.mode === 'timed'
        && (next.goal !== dialog?.goal || next.seconds !== dialog?.seconds)) {
      minutes.value = String(Math.max(1, Math.ceil(next.seconds / 60)));
    }
    dialog = next;
    const description = document.getElementById('dialog-description');
    const status = document.getElementById('dialog-status');
    description.textContent = next?.goal || '';
    description.hidden = !description.textContent;
    const labels = {active:workerBusy ? '답변 작성 중' : '대화 중', paused:'일시정지', expired:'시간 종료', completed:'목표 달성'};
    const parts = [];
    if (next && labels[next.status]) {
      parts.push(labels[next.status]);
      if (next.mode === 'timed' && ['active','paused'].includes(next.status)) {
        const seconds = Math.max(0, Math.ceil(next.remaining_seconds));
        parts.push('남은 시간 ' + Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0'));
      }
      if (next.pending_message && !workerBusy) parts.push('중단된 메시지 있음');
    }
    status.textContent = parts.join(' · ');
    status.hidden = !status.textContent;
    controls();
  }

  function fieldHint(control, hintId, text) {
    document.getElementById(hintId).textContent = text;
    if (text) control.setAttribute('aria-invalid', 'true');
    else control.removeAttribute('aria-invalid');
  }

  function renderHistory(turns) {
    const appendOnly = shown.length <= turns.length && shown.every((turn, i) =>
      turn.role === turns[i].role && turn.text === turns[i].text);
    if (appendOnly && shown.length === turns.length) return;
    const atEnd = history.scrollHeight - history.scrollTop - history.clientHeight < 24;
    if (!appendOnly) history.replaceChildren();
    for (const turn of turns.slice(appendOnly ? shown.length : 0)) {
      const row = document.createElement('article');
      const author = document.createElement('strong');
      const body = document.createElement('p');
      if (turn.role === 'user') row.className = 'chat-user';
      author.textContent = turn.role === 'user' ? '나' : '에이전트';
      body.textContent = turn.text;
      row.append(author, body);
      history.append(row);
    }
    history.hidden = !turns.length;
    if (atEnd) history.scrollTop = history.scrollHeight;
    shown = turns;
  }

  async function send(action, goal='', options={}) {
    try {
      const r = await fetch('/api/control', {method:'POST',
        headers:{'Content-Type':'application/json', ...tokenHeader},
        body:JSON.stringify({action,goal,...options})});
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        const guidance = {403:'대시보드를 새로고침한 뒤 다시 시도해 주세요.',
          503:'Windows 작업창에서 대시보드를 열어 주세요.',
          422:'입력한 값을 확인해 주세요.'};
        message.textContent = ([409, 422].includes(r.status) && typeof body.detail === 'string')
          ? body.detail || guidance[422]
          : guidance[r.status] || '요청을 처리하지 못했습니다 (HTTP ' + r.status + ').';
        return;
      }
      message.textContent = action === 'select_folder' ? 'Windows 폴더 선택 창에서 자료 폴더를 골라 주세요.'
        : action === 'select_file' ? 'Windows 파일 선택 창에서 문제 파일을 골라 주세요.'
        : action === 'select_image' ? 'Windows 사진 선택 창에서 이미지를 골라 주세요.'
        : action === 'select_reference' ? 'Windows 파일 선택 창에서 참고 문서를 골라 주세요.' : '요청을 전달했습니다.';
      return true;
    } catch { message.textContent = '대시보드에 연결할 수 없습니다. Windows 작업창을 확인해 주세요.'; }
  }
  goalInput.oninput = () => {
    if (goalInput.value.trim()) fieldHint(goalInput, 'goal-hint', '');
  };
  folderButton.onclick=()=>send('select_folder');
  fileButton.onclick=()=>send('select_file');
  imageButton.onclick=()=>send('select_image');
  referenceButton.onclick=()=>send('select_reference');
  async function submitAction(action) {
    if (posting || !controllerConnected || (workerBusy && action !== 'dialog_pause')) return;
    const usesDraft = ['start','dialog_start','dialog_resume'].includes(action);
    const draft = usesDraft ? goalInput.value : '';
    if ((action === 'start' || action === 'dialog_start') && !draft.trim()) {
      fieldHint(goalInput, 'goal-hint', '메시지를 입력해 주세요.');
      goalInput.focus();
      return;
    }
    const options = {};
    if (action === 'dialog_start') options.mode = mode.value;
    if (options.mode === 'timed' || (action === 'dialog_resume' && dialog?.status === 'expired')) {
      if (!minutes.value || !minutes.reportValidity()) {
        message.textContent = '대화 시간을 1~20분으로 입력하세요.';
        minutes.focus();
        return;
      }
      options.minutes = minutes.valueAsNumber;
    }
    posting = true;
    controls();
    try {
      if (await send(action, draft, options) && usesDraft && goalInput.value === draft) goalInput.value = '';
    } finally {
      posting = false;
      controls();
      if (usesDraft) goalInput.focus();
    }
  }
  mode.onchange = controls;
  dialogStart.onclick = () => submitAction('dialog_start');
  pause.onclick = () => submitAction('dialog_pause');
  resume.onclick = () => submitAction('dialog_resume');
  end.onclick = () => submitAction('dialog_end');
  form.onsubmit = event => {
    event.preventDefault();
    if (workerBusy || posting || dialog?.status === 'expired') return;
    if (['active','paused'].includes(dialog?.status) && !goalInput.value.trim()) {
      fieldHint(goalInput, 'goal-hint', '메시지를 입력하거나 이어서 대화를 선택하세요.');
      goalInput.focus();
      return;
    }
    submitAction(['active','paused'].includes(dialog?.status) ? 'dialog_resume' : 'start');
  };
  goalInput.onkeydown = event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!event.repeat) form.requestSubmit();
    }
  };
  document.getElementById('stop-goal').onclick=()=>send('stop');
  async function update(){
    try {
      const response = await fetch('/api/control/state', {cache:'no-store', headers:tokenHeader});
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (state.controller_connected === true) {
        workerStatus.textContent = state.busy ? 'Windows 실행기 · 작업 중' : 'Windows 실행기 · 대기 중';
      } else if (state.controller_connected === false) {
        workerStatus.textContent = '기록 조회 모드 · 연결된 Windows 실행기 없음';
      } else {
        workerStatus.textContent = '실행기 상태를 보려면 Windows 작업창을 다시 열어 주세요.';
      }
      const selectedFolder = state.selected_folder;
      const selectedTarget = state.ctf_target;
      document.getElementById('chosen-folder').textContent=selectedFolder
        ? ('선택한 ' + (state.selected_kind === 'file' ? '파일' : '폴더') + ' · ' + selectedFolder)
        : '선택된 자료 없음';
      document.getElementById('chosen-images').textContent=(state.image_names || []).length
        ? '첨부한 사진 · ' + state.image_names.join(', ') : '첨부한 사진 없음';
      document.getElementById('chosen-references').textContent=(state.reference_names || []).length
        ? '첨부한 참고 문서 · ' + state.reference_names.join(', ') : '첨부한 참고 문서 없음';
      document.getElementById('chosen-target').textContent=selectedTarget
        ? '현재 실습 대상 · ' + selectedTarget : '현재 실습 대상 없음';
      renderHistory(state.chat_messages || []);
      workerBusy = state.busy === true;
      controllerConnected = state.controller_connected === true;
      renderDialog(state.goal_dialog || null);
    } catch {
      controllerConnected = false;
      renderHistory([]);
      renderDialog(null);
      workerStatus.textContent = 'Windows 실행기 연결 상태를 확인할 수 없습니다.';
    }
  }
  async function poll() {
    await update();
    setTimeout(poll, 1000);
  }
  poll();
})();
