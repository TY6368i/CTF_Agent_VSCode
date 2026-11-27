const maxFileBytes = 8 * 1024 * 1024;

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.slice(reader.result.indexOf(',') + 1));
    reader.onerror = () => reject(new Error('파일을 읽을 수 없습니다. 파일을 다시 선택해 주세요.'));
    reader.readAsDataURL(file);
  });
}

async function errorMessage(response) {
  if (response.status === 403) return '대시보드를 새로고침한 뒤 다시 시도해 주세요.';
  if (response.status === 404) return 'Windows 작업창을 다시 열어 업데이트를 적용해 주세요.';
  if (response.status === 413) return '첨부할 수 있는 파일 크기는 최대 8 MiB입니다.';
  const body = await response.json().catch(() => ({}));
  if (typeof body.detail === 'string') return body.detail;
  if (response.status === 422) return '문제 이름과 입력 길이, 접속 정보 형식을 확인해 주세요.';
  return '저장 결과를 확인할 수 없습니다. 관찰 세션의 기록을 확인해 주세요.';
}

export function setupDreamhackImport(selectSession) {
  const field = name => document.getElementById('dreamhack-' + name);
  const form = field('form');
  const message = field('message');

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (form.getAttribute('aria-busy') === 'true') return;
    const startAgent = event.submitter?.id === 'dreamhack-start';
    const title = field('title').value.trim();
    if (!title) {
      message.textContent = '문제 이름을 입력해 주세요.';
      field('title').focus();
      return;
    }
    const file = field('file').files[0];
    if (file && file.size > maxFileBytes) {
      message.textContent = '8 MiB 이하의 파일을 선택해 주세요.';
      field('file').focus();
      return;
    }
    const record = {
      title, category: field('category').value,
      description: field('description').value.trim(),
      connection_text: field('connection').value.trim(),
      filename: file?.name || '', data_b64: '',
    };
    form.setAttribute('aria-busy', 'true');
    for (const control of form.elements) control.disabled = true;
    message.textContent = file ? '첨부 파일을 분석하고 있습니다.' : '문제 기록을 저장하고 있습니다.';
    try {
      if (file) record.data_b64 = await readBase64(file);
      const response = await fetch('/api/dreamhack/import', {
        method:'POST', redirect:'error',
        headers:{'Content-Type':'application/json', 'X-CTF-Token':window.CTF_CONTROL_TOKEN},
        body:JSON.stringify(record),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const result = await response.json();
      const dreamhackTarget = /^(?:[a-z0-9-]+\.)+dreamhack\.games:[1-9]\d{0,4}$/i.test(result.target);
      let goalText = '';
      if (dreamhackTarget) {
        const description = record.description.replace(/\s+/g, ' ').trim().slice(0, 1800);
        goalText = `/드림핵 ${result.target} ${title} ${record.category} ${description || 'flag 파일을 찾아줘'}`;
        const goal = document.getElementById('goal-input');
        goal.value = goalText;
        goal.dispatchEvent(new Event('input'));
      }
      if (startAgent) {
        if (!dreamhackTarget) {
          await selectSession(result.id);
          throw new Error('문제 기록은 저장했습니다. 에이전트 시작에는 현재 Dreamhack Host와 외부 Port가 필요합니다.');
        }
        const startResponse = await fetch('/api/control', {
          method:'POST', redirect:'error',
          headers:{'Content-Type':'application/json', 'X-CTF-Token':window.CTF_CONTROL_TOKEN},
          body:JSON.stringify({action:'start_import', import_id:result.id, goal:goalText}),
        });
        if (!startResponse.ok) {
          await selectSession(result.id);
          throw new Error('문제 기록은 저장했습니다. 에이전트 시작 실패: ' + await errorMessage(startResponse));
        }
        await selectSession('');
        message.textContent = '에이전트 시작을 요청했습니다. 새 실행 기록을 자동 추적합니다.';
      } else {
        await selectSession(result.id);
        message.textContent = file
          ? '첨부 분석 기록을 열었습니다. 파일 기록 ' + result.artifacts + '개 · 미검증 후보 ' + result.candidates + '개'
          : '문제 기록을 열었습니다. 첨부 파일이 없습니다.';
        if (result.port_mapping) {
          message.textContent += ' 저장한 주소 ' + result.target + ' (' + result.port_mapping + ').';
        }
        if (dreamhackTarget) message.textContent += ' 아래 메시지를 확인하고 보내기를 누르세요.';
      }
      form.reset();
    } catch (error) {
      message.textContent = error instanceof TypeError
        ? '대시보드 연결을 확인하고, 관찰 세션에 기록이 생겼는지 확인해 주세요.' : error.message;
    } finally {
      for (const control of form.elements) control.disabled = false;
      form.removeAttribute('aria-busy');
    }
  });
}
