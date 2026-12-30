import { agentViews, avatar, methodField, selectionBlock, selectionHint } from './agents.mjs';
import { requestRegistration, resumeBrowser } from './browser-auth.mjs';
import { escapeText, renderMarkdown } from './markdown.mjs';
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const paths = {
  edit: 'M14 5l5 5M4 20l5-1L21 7a2 2 0 0 0-5-5L4 14z',
  list: 'M8 6h13M8 12h13M8 18h13M3 6h.5M3 12h.5M3 18h.5',
  code: 'M7 6l-5 6 5 6M17 6l5 6-5 6M14 3l-4 18',
  link: 'M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7L12 5M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7L12 19',
  eye: 'M2 12Q12-4 22 12Q12 28 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  group:
    'M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2 M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0 M16 4a3.5 3.5 0 0 1 0 7 M18 14a5 5 0 0 1 4 5v2',
  grid: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  inbox: 'M3 13l3-9h12l3 9v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M3 13h5l2 3h4l2-3h5',
  history: 'M3 10a9 9 0 1 1 2 8 M3 4v6h6 M12 7v5l3 2',
  settings:
    'M3 6h7m4 0h7M3 12h2m4 0h12M3 18h10m4 0h4 M14 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M9 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M17 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  panel: 'M4 3.5h16q1.5 0 1.5 1.5v14q0 1.5-1.5 1.5H4q-1.5 0-1.5-1.5V5Q2.5 3.5 4 3.5z M9 4v16',
  chevron: 'm9 6 6 6-6 6',
  down: 'm6 9 6 6 6-6',
  plus: 'M5 12h14M12 5v14',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9.3 9a2.8 2.8 0 1 1 4 2.5Q12 12.2 12 14 M12 17h.01',
  check: 'm5 12 4.5 4.5L19 7',
  double: 'm2 13 4 4 9-10M11 15l2 2 9-10',
  x: 'M6 6l12 12M18 6 6 18',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  swap: 'M4 8h16l-4-4M20 16H4l4 4',
  clock: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 6v6l4 2',
  message: 'M5 4h14q2 0 2 2v10q0 2-2 2H9l-6 4V6q0-2 2-2z',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3 M5 10h14v11H5z M12 14v3',
  file: 'M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h5',
  copy: 'M9 9h11v12H9z M5 15H4V3h11v2',
  trash: 'M3.5 6h17M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  flask: 'M9 3h6m-5 0v7L4 19q-1 2 1 2h14q2 0 1-2l-6-9V3M8 14h8',
  attach: 'm9 13 6-6a2.2 2.2 0 1 1 3 3l-8 8a4 4 0 1 1-6-6l9-9a5.7 5.7 0 1 1 8 8L10 22',
  alert: 'M12 3 2 21h20z M12 9v5m0 3h.01',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  stop: 'M5 5h14v14H5z',
  power: 'M12 2v10M7 5a9 9 0 1 0 10 0',
};
function icon(name, n = 18) {
  return `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}
function logo(s) {
  const glyph =
    s === 'codex'
      ? '<rect x="2" y="4" width="28" height="24" rx="7" fill="#2463ec"/><path d="m9 11 5 5-5 5m8 0h6" stroke="white" fill="none" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'
      : '<path d="M16 0Q17 14.8 32 16 17 17.2 16 32 14.6 17.2 0 16 14.6 14.8 16 0" fill="url(#star)"/>';
  return `<span class="logo ${s}"><svg viewBox="0 0 32 32" aria-hidden="true">${glyph}</svg></span>`;
}
$$('[data-icon]').forEach((b) => b.insertAdjacentHTML('afterbegin', icon(b.dataset.icon)));
const agents = { codex: 'Codex', gemini: 'Gemini' };
const both = Object.keys(agents);
const other = (s) => (s === 'codex' ? 'gemini' : 'codex');
const each = (f) => both.map(f).join('');
const examples = [
  [
    '센서 데이터 용량 계산',
    '측정값 하나는 3바이트입니다. 헤더와 압축을 제외하고 새 센서의 1분간 최소 저장 용량을 구해주세요. 미확인 조건은 가정하지 마세요.',
    '새 센서는 초당 측정값 125개를 생성합니다. 헤더와 압축을 제외한 초당 전송량과 산출 근거를 데이터시트에 들어갈 두 줄로 정리해주세요.',
  ],
  [
    '샘플 전송 규격 검토',
    '장치는 한 묶음에 최대 240개를 전송하고 남은 샘플도 모두 보냅니다. 장치의 전송 규격을 한 문장으로 요약해주세요.',
    '샘플 1,010개를 전송하는 데 필요한 묶음 수와 마지막 묶음에 들어가는 샘플 수를 계산해주세요.',
  ],
  [
    '서로 다른 두 업무',
    '서랍에 여분의 연필과 지우개가 있어요. 한 줄짜리 서랍 표지를 써주세요.',
    '오늘 오전에 13명, 오후에 17명이 참석했어요. 중복은 없습니다. 하루 총 참석자 수를 정리해주세요.',
  ],
];
const errors = {
  selection_minimum: '상호 평가·선정에는 최소 세 명이 필요합니다.',
  existing_session: '이미 사용 중인 프로필이 있습니다.',
  review_required: '선제 발언과 자동 전송을 허용한 참여자만 평가할 수 있습니다.',
  invalid_review: '다른 답변에 대한 평가를 모두 받지 못했습니다.',
  invalid_vote: '유효하지 않은 표가 있어 투표를 중단했습니다.',
  invalid_revote: '유효하지 않은 표가 있어 결선을 중단했습니다.',
  invalid_agent: '이름, 전문 분야와 페르소나를 확인하세요. 실행 도구 변경은 새 에이전트로 가능합니다.',
  duplicate_agent: '같은 이름의 에이전트가 있습니다.',
  invalid_contacts: '참여자끼리 서로 토론을 허용했는지 확인하세요.',
  stale_agent: '에이전트 설정이 바뀌었습니다. 목록에서 다시 선택하세요.',
  stale_chat: '대화가 바뀌었습니다. 최근 문답을 확인한 뒤 다시 보내세요.',
  invalid_parent: '같은 설정의 참여자와 완료한 토론만 이어갈 수 있습니다. 새 토론을 열어주세요.',
  cancelled: '응답을 중단했습니다. 이번 문답은 저장하지 않았습니다.',
  invalid_members: '주제와 참여자 2~4명을 확인하세요.',
  invalid_roles: '각 참여자의 역할은 서로 다르게 입력하세요.',
  no_initiator: '한 명 이상에게 선제 발언을 허용하세요.',
  invalid_assignment: '업무 이름과 두 에이전트의 업무를 확인하세요.',
  no_shared_brief: '양쪽의 담당 업무를 모두 입력하세요.',
  invalid_text: '입력 길이나 특수 문자를 확인하세요.',
  busy: '현재 협업을 마친 후 시작할 수 있습니다.',
  stale_review: '이미 처리됐거나 만료된 요청입니다.',
  missing_client: 'Codex와 Antigravity CLI의 설치 상태를 확인하세요.',
  authentication: '계정 인증이 필요합니다.',
  'not logged in': '로그인이 필요합니다.',
  quota: '모델 사용 한도를 확인하세요.',
  timeout: '실행 제한 시간 165초를 초과했습니다.',
  'timed out': '클라이언트 응답이 지연됐습니다.',
  permission: '도구 사용 권한을 확인하세요.',
  client_failed_or_denied: '실행에 실패했거나 도구 사용이 거부됐습니다.',
  exchange_failed: '협업 도구 호출이 실패했습니다. 수신 내역을 확인하세요.',
  unknown_event: '알 수 없는 Codex 응답 형식으로 해당 결과를 보류했습니다.',
  codex_error: 'Codex에서 실행 오류를 반환했습니다.',
  codex_todo_list: '허용하지 않은 계획 도구 호출로 해당 결과를 보류했습니다.',
  codex_command_execution: '허용하지 않은 명령 실행을 감지했습니다.',
  codex_web_search: '허용하지 않은 검색을 감지했습니다.',
  codex_file_change: '허용하지 않은 파일 변경을 감지했습니다.',
  no_discussion: '두 명 이상의 의견이 도착하지 않아 토론이 성립하지 않았습니다.',
  no_exchange: '수신 확인이 없었습니다. MCP 연결을 확인하세요.',
  early_exit: '토론이 끝나기 전에 참여자가 대화를 떠났습니다.',
  unexpected_tool: '허용되지 않은 도구 호출 또는 응답 형식입니다.',
  not_found: '기록이 만료되었거나 삭제됐습니다.',
  storage: '로컬 기록에 접근할 수 없습니다.',
  offline: '서버와 연결이 끊겼습니다.',
  forbidden: '이 브라우저에 접근 권한이 없습니다.',
};
const explain = (code) => errors[code] || '실행하지 못했습니다. CLI 로그인과 MCP 설정을 확인하세요.';
const pad = (n) => String(n).padStart(2, '0');
function stamp(t, seconds = false, day = false) {
  const d = new Date(t * 1000);
  return (
    (day ? `${d.getMonth() + 1}월 ${d.getDate()}일 ` : '') +
    `${pad(d.getHours())}:${pad(d.getMinutes())}` +
    (seconds ? ':' + pad(d.getSeconds()) : '')
  );
}
function status(r) {
  if (r.status === 'declined') return ['off', '거절됨'];
  if (r.status === 'interrupted') return ['error', '중단됨'];
  if (r.status === 'repeated' || r.status === 'limit')
    return ['off', r.status === 'limit' ? '한도 도달' : '반복 중지'];
  if (Object.keys(r.pending).length) return ['warn', '승인 대기'];
  if (r.selection?.result) return ['done', r.selection.result.winner ? '선정 완료' : '과반 미달'];
  if (r.finished) return ['done', '완료'];
  return ['live', r.status === 'closed' ? '결과 작성 중' : '진행 중'];
}
function badge(r) {
  const [k, t] = status(r);
  return `<span class="badge ${k}">${
    k === 'done' ? icon('check', 14) : '<i class="dot"></i>'
  }${t}</span>`;
}
let state = { clients: {}, rooms: [], agents: [], active: null },
  view = '',
  showSource = false,
  selected = '',
  tab = 'messages';
let cached = '',
  locked = false,
  pollTimer,
  generation = 0,
  toastTimer,
  stopped = false;
const room = () => state.rooms.find((r) => r.id === selected);
const shell = $('#shell'),
  content = $('#content'),
  dialog = $('#dialog');
const agentUI = agentViews({
  content,
  state: () => state,
  navigate,
  head,
  icon,
  editor,
  toggle,
  mutate,
  confirmDialog,
  toast,
  stamp,
  explain,
  agents,
});
const inAgents = () => ['agents', 'profile', 'chat'].includes(view);
let key = location.hash.slice(1);
let remembered = false;
let registeringUntil = 0;
if (key) {
  history.replaceState(null, '', '/');
} else key = localStorage.getItem('peer-session') || '';
async function api(action, data = {}) {
  const response = await fetch('/api/' + action, {
    method: 'POST',
    mode: 'same-origin',
    redirect: 'error',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + key },
    body: JSON.stringify(data),
    signal: AbortSignal.timeout(6500),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error);
  return value;
}
// Only retry the read. A write may already have reached the previous server.
async function loadState() {
  if (key && Date.now() >= registeringUntil) {
    try {
      return await api('state');
    } catch (e) {
      if (e.message !== 'forbidden') throw e;
      if (localStorage.getItem('peer-session') === key) localStorage.removeItem('peer-session');
      key = '';
      remembered = false;
    }
  }
  const session = await resumeBrowser().catch(() => null);
  if (session) {
    if (localStorage.getItem('peer-session') === key) localStorage.removeItem('peer-session');
    key = session;
    remembered = true;
    registeringUntil = 0;
    if (dialog.querySelector('#browser-request')) dialog.close();
  }
  if (!key) throw new Error('forbidden');
  return api('state');
}
const registerButton = '<button class="secondary" data-action="register-browser">이 브라우저 등록</button>';

async function registerBrowser() {
  if (locked || stopped) return;
  locked = true;
  generation++;
  clearTimeout(pollTimer);
  try {
    const id = await requestRegistration();
    registeringUntil = Date.now() + 120000;
    modal(
      '이 브라우저 등록',
      `<div id="browser-request"><p>이 Mac의 터미널에서 2분 안에 아래 명령을 실행하세요. 승인되면 자동으로 연결됩니다.</p>
      <p><code>agent-peer gui --remember-browser ${escapeText(id)}</code></p>
      <p class="hint">이 프로필은 서버를 다시 시작해도 개인 대화를 열고 협업을 실행할 수 있습니다. 본인만 사용하는 브라우저에서 승인하세요.</p></div>`
    );
  } catch (e) {
    toast(e.message === 'browser_registered'
      ? '다른 등록이 있습니다. 기존 등록을 해제한 뒤 다시 시도하세요.'
      : '등록을 시작하지 못했습니다. 브라우저 저장 권한과 서버 연결을 확인하세요.');
  } finally {
    locked = false;
    await refresh();
  }
}
function toast(msg) {
  const box = $('#toast');
  box.textContent = msg;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.hidden = true), 3400);
}
function connected(value) {
  $('#online').classList.toggle('on', value);
  $('#online').innerHTML = '<i class="dot"></i>' + (value ? '로컬 연결됨' : '연결 끊김');
}
function closeScreen(title, canRegister = false) {
  if (dialog.open && !(Date.now() < registeringUntil && dialog.querySelector('#browser-request')))
    dialog.close();
  state = { clients: {}, rooms: [], agents: [], active: null };
  $('#agent-count').hidden = true;
  cached = '';
  view = '';
  selected = '';
  $('#clients').replaceChildren();
  $('#recent').replaceChildren();
  $('#count').hidden = true;
  content.innerHTML = `<section class="empty"><div class="empty-icon">${icon(
    'lock',
    26
  )}</div><h2>${escapeText(
    title
  )}</h2><p>이 Mac의 터미널에서 <code>agent-peer gui</code>를 실행하면 기본 브라우저에서 열립니다.</p>
  ${canRegister ? '<p>이 브라우저에서 계속 사용하려면 한 번 등록하세요.</p>' + registerButton : ''}</section>`;
  connected(false);
}
async function refresh() {
  clearTimeout(pollTimer);
  if (stopped) return;
  const turn = ++generation;
  try {
    const next = await loadState();
    if (turn !== generation || stopped) return;
    if (!remembered && localStorage.getItem('peer-session') !== key)
      localStorage.setItem('peer-session', key);
    connected(true);
    const fingerprint = JSON.stringify(next);
    if (fingerprint !== cached) {
      state = next;
      cached = fingerprint;
      if (!view && state.chat) navigate('chat', state.chat.agent);
      else if (!view && !state.active && state.agents.length) navigate('agents');
      else if (!view || (view === 'room' && !room())) navigate('home');
      else {
        sidebar();
        render();
      }
    }
  } catch (e) {
    if (turn !== generation) return;
    if (e.message === 'forbidden') {
      closeScreen('이 브라우저를 연결해주세요', true);
      return;
    }
    if (!inAgents() && !['new', 'swarm'].includes(view)) closeScreen('로컬 서버에 연결할 수 없습니다');
    connected(false);
  } finally {
    if (turn === generation && !stopped)
      pollTimer = setTimeout(refresh, state.active || Date.now() < registeringUntil ? 850 : 6000);
  }
}
function sidebar() {
  const pending = state.rooms.reduce((a, r) => a + Object.keys(r.pending).length, 0);
  $('#agent-count').textContent = state.agents.length;
  $('#agent-count').hidden = !state.agents.length;
  $('#count').hidden = !pending;
  $('#count').textContent = pending;
  $$('nav button').forEach((n) =>
    n.classList.toggle(
      'chosen',
      n.dataset.action ===
        (inAgents() ? 'agents' : view === 'room' || view === 'new' || view === 'swarm' ? 'home' : view)
    )
  );
  $('#recent').innerHTML =
    state.rooms
      .slice(0, 7)
      .map(
        (r) =>
          `<button data-action="room" data-id="${r.id}" class="${
            view === 'room' && r.id === selected ? 'picked' : ''
          }">${icon('message', 16)}<span>${escapeText(r.title)}</span>${
            !r.finished ? '<i class="dot run"></i>' : ''
          }</button>`
      )
      .join('') || '<p class="small muted">아직 진행한 협업이 없습니다.</p>';
  $('#clients').innerHTML = each(
    (s) =>
      `<div class="client">${logo(s)}${agents[s]}<span class="cli ${
        state.clients[s] ? 'ready' : ''
      }" title="실행 파일 설치 여부"><i class="dot"></i>${
        state.clients[s] ? '설치됨' : '미설치'
      }</span></div>`
  );
}
function navigate(to, id = '', seed = null) {
  shell.classList.remove('open');
  if (to === 'home' && state.chat) return navigate('chat', state.chat.agent);
  if (to === 'home') {
    id =
      state.active && state.rooms.some((r) => r.id === state.active) ? state.active : state.rooms[0]?.id;
    to = id ? 'room' : 'new';
  }
  view = to;
  selected = id;
  showSource = false;
  tab = 'messages';
  $('#crumb').textContent = {
    agents: '내 에이전트',
    profile: '에이전트 설정',
    chat: '1:1 대화',
    new: '새 협업',
    swarm: 'Swarm 토론',
    inbox: '승인함',
    history: '협업 기록',
    room: '협업 공간',
  }[view];
  sidebar();
  if (inAgents()) agentUI.open(to, id, seed);
  else if (to === 'swarm') composeSwarm(seed);
  else if (to === 'new') compose(seed);
  else render();
  window.scrollTo(0, 0);
}
function head(title, description, actions = '') {
  return `<div class="title"><div><h1>${title}</h1><p class="muted">${description}</p></div><div class="actions">${actions}</div></div>`;
}
function toggle(name, label, on = false) {
  return `<label class="setting"><span>${label}</span><input class="switch" type="checkbox" name="${name}" ${
    on ? 'checked' : ''
  }></label>`;
}
const tools = [
  ['bold', '굵게', '<b>B</b>'],
  ['italic', '기울임', '<i>I</i>'],
  ['list', '목록', icon('list', 16)],
  ['code', '코드', icon('code', 16)],
  ['link', '링크', icon('link', 16)],
];

function editor(name, title, value, placeholder, rows, maxLength, required = true) {
  return `<div class="field md-field">
    <div class="md-label"><label for="editor-${name}">${title}</label>
      <button type="button" data-action="markdown-help" title="Markdown 사용 방법">Markdown ${icon(
        'help',
        14
      )}</button>
    </div>
    <div class="editor">
      <textarea id="editor-${name}" name="${name}" maxlength="${maxLength}" rows="${rows}"
        ${required ? 'required' : ''} placeholder="${placeholder}">${escapeText(value)}</textarea>
      <div class="md-tools" role="group" aria-label="${title} 서식">
        ${tools
          .map(
            ([key, label, glyph]) =>
              `<button type="button" data-action="format" data-format="${key}" title="${label}" aria-label="${label}">${glyph}</button>`
          )
          .join('')}
        <button type="button" data-action="preview" aria-expanded="false" aria-controls="preview-${name}">${icon(
    'eye',
    16
  )}미리보기</button>
      </div>
      <div class="md-preview" hidden id="preview-${name}" role="region" aria-label="${title} 미리보기"></div>
    </div>
  </div>`;
}
function updatePreview(input) {
  const preview = input.closest('.editor').querySelector('.md-preview');
  if (!preview.hidden) {
    preview.innerHTML = input.value.trim()
      ? renderMarkdown(input.value.trim())
      : '<span class="muted">입력한 내용을 여기에 표시합니다.</span>';
  }
}

function applyFormat(input, kind) {
  let start = input.selectionStart;
  const end = input.selectionEnd;
  if (kind === 'list') start = input.value.slice(0, start).lastIndexOf('\n') + 1;
  const text = input.value.slice(start, end);
  const multiline = text.includes('\n');
  const parts = {
    bold: ['**', text || '굵은 글씨', '**'],
    italic: ['*', text || '기울임', '*'],
    list: ['- ', (text || '항목').replaceAll('\n', '\n- '), ''],
    code: multiline ? ['```\n', text, '\n```'] : ['`', text || '코드', '`'],
    link: [`[${text || '링크 이름'}](`, 'https://', ')'],
  };
  const [prefix, body, suffix] = parts[kind];
  const marked = prefix + body + suffix;
  if (input.value.length - text.length + marked.length > input.maxLength) {
    toast(`서식을 포함해 ${input.maxLength}자까지 입력할 수 있습니다.`);
    return;
  }
  input.focus({ preventScroll: true });
  input.setRangeText(marked, start, end);
  input.setSelectionRange(start + prefix.length, start + prefix.length + body.length);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}
content.addEventListener('input', (e) => {
  if (e.target.matches('.editor textarea') && !e.isComposing) updatePreview(e.target);
});
content.addEventListener('compositionend', (e) => {
  if (e.target.matches('.editor textarea')) updatePreview(e.target);
});
content.addEventListener('keydown', (e) => {
  if (
    !e.target.matches('.editor textarea') ||
    e.isComposing ||
    !(e.metaKey || e.ctrlKey) ||
    e.altKey ||
    e.shiftKey
  )
    return;
  const kind = { b: 'bold', i: 'italic', k: 'link' }[e.key.toLowerCase()];
  if (kind) {
    e.preventDefault();
    applyFormat(e.target, kind);
  }
});

function body(value) {
  return renderMarkdown(value, showSource);
}

function agentBox(s, seed) {
  const policy = seed?.policies[s] || { mode: 'auto', start: true };
  return `<section class="card assignment"><div class="agent-top">${logo(s)}<h2>${
    agents[s]
  }</h2><span class="soft">${s === 'codex' ? 'Codex CLI' : 'Antigravity CLI'}</span></div>
    ${editor(
      s + '-brief',
      '담당 업무',
      seed?.jobs[s].brief,
      agents[s] + '가 맡을 업무와 알고 있는 정보를 입력하세요.',
      5,
      2800
    )}
    <details ${seed?.jobs[s]?.facts ? 'open' : ''}><summary>${icon(
    'attach',
    16
  )}참고 자료 및 수신 설정 ${icon('down', 16)}</summary>
    ${editor(
      s + '-facts',
      agents[s] + ' 참고 자료',
      seed?.jobs[s]?.facts,
      '추가로 공유할 수 있는 정보만 입력하세요.',
      3,
      2800,
      false
    )}
    ${toggle(s + '-share', '내 참고 자료 공개', policy.share)} ${toggle(
    s + '-accept',
    '상대 참고 자료 수신',
    policy.accept
  )}
    <p class="hint" id="${s}-scope"></p></details>
    <div class="settings">${toggle(s + '-start', '먼저 대화 시작', policy.start)}
    <label class="setting">메시지 발신<select name="${s}-mode" aria-label="${
    agents[s]
  } 발신 방식"><option value="auto">자동 전송</option><option value="review" ${
    policy.mode === 'review' ? 'selected' : ''
  }>승인 후 전송</option></select></label></div></section>`;
}
function kindTabs(group) {
  return `<div class="modes"><button data-action="new" aria-pressed="${!group}">${icon(
    'swap',
    17
  )}두 업무 협업</button>
  <button data-action="swarm" aria-pressed="${group}">${icon(
    'group',
    18
  )}Swarm 토론</button><button data-action="agents">${icon('group', 17)}내 에이전트</button></div>`;
}
const demoTopic =
  '에이전트 협업 도구의 첫 파일럿에서 어떤 메시지는 자동으로 보내고, 어떤 메시지는 사람의 승인을 받게 할까요?';
function memberField(p, i) {
  const select = each(
    (s) => `<option value="${s}" ${p.provider === s ? 'selected' : ''}>${agents[s]}</option>`
  );
  return `<div class="member">
    <span class="member-number">${i + 1}</span>
    <label class="field">에이전트<select name="provider" aria-label="참여자 ${
      i + 1
    } 실행 도구">${select}</select></label>
    <label class="field">참여 역할<input type="text" maxlength="40" name="role" value="${escapeText(
    p.role
  )}" placeholder="역할 입력" required></label>
    <label class="field">메시지 발신<select name="mode" aria-label="참여자 ${
      i + 1
    } 발신 방식"><option value="auto">자동 전송</option><option value="review" ${
    p.mode === 'review' ? 'selected' : ''
  }>승인 후 전송</option></select></label>
    ${toggle('start', '선제 발언', p.start)}
    <button type="button" class="icon remove-member" data-action="drop" data-index="${i}" aria-label="참여자 ${
    i + 1
  } 제외">${icon('x', 17)}</button>
  </div>`;
}
function editMembers(members) {
  $('#members').innerHTML = members.map(memberField).join('');
  $$('.remove-member').forEach((b) => (b.disabled = members.length <= 2));
  $('#add-member').disabled = members.length >= 4;
  updateSwarm();
}
function memberData() {
  return $$('.member').map((row) => {
    const field = (name) => row.querySelector('[name="' + name + '"]');
    return {
      role: field('role').value.trim(),
      provider: field('provider').value,
      start: field('start').checked,
      mode: field('mode').value,
    };
  });
}
function updateSwarm() {
  const members = memberData();
  const ready = members.every((p) => state.clients[p.provider]);
  $('#audience').textContent = members
    .map((p, i) => (p.role || '역할 ' + (i + 1)) + ' (' + agents[p.provider] + ')')
    .join(' · ');
  const select = $('#method').value === 'select';
  const blocked = select && selectionBlock(members);
  $('#workflow').textContent = select ? selectionHint :
    '자유롭게 의견을 나눈 뒤 첫 참여자가 합의점과 이견을 정리합니다. 방 전체에서 최대 8건까지 발언합니다.';
  $('#start').disabled = !!state.active || !ready || !!blocked;
  if ($('#start').disabled)
    $('#start').textContent = state.active ? '기존 협업 진행 중' : blocked ? '참여자 확인' : 'CLI 설치 필요';
  else $('#start').innerHTML = '토론 시작 ' + icon('arrow');
  $('#member-count').textContent = members.length + ' / 4';
  $('#swarm-cost').textContent =
    blocked || (select ? '기본 10분 보관 · 실제 모델 사용량이 발생합니다.' :
      '새 세션 ' + members.length + '개 · 기본 10분 보관 · 실제 모델 사용량이 발생합니다.');
}
function composeSwarm(seed) {
  content.innerHTML =
    head(
      '새 협업',
      '한 질문에 참여할 역할과 진행 방식을 고르세요.',
      `<button class="secondary" data-action="topic">${icon('flask', 17)}예제 불러오기</button>`
    ) +
    kindTabs(true) +
    `<form id="swarm" autocomplete="off">
      ${methodField(!!seed?.selection)}
      <div class="name">${editor(
        'topic',
        '토론 주제',
        seed?.jobs.p1.topic,
        '함께 검토할 질문과 모두에게 공개할 조건을 적어주세요.',
        4,
        2000
      )}</div>
      <section class="card roster"><div class="roster-head"><h2>토론 참여자 <span id="member-count"></span></h2>
        <button class="secondary small-button" id="add-member" type="button" data-action="add">${icon(
          'plus',
          16
        )}에이전트 추가</button></div>
        <div id="members"></div>
        <p class="hint" id="workflow"></p>
      </section>
      <section class="scope-note">${icon(
        'group',
        18
      )}<div><strong>모두에게 공유</strong><p id="audience"></p><p class="hint">질문과 공개 발언은 참여자 전원이 읽을 수 있습니다. 평가에서는 작성자 이름을 붙이지 않습니다. 최종 결과는 사용자만 봅니다. 개인 정보는 입력하지 마세요.</p></div></section>
      <div class="submit-row"><div><label class="remember"><input type="checkbox" name="keep">완료한 토론을 이 Mac에 7일 보관</label><p id="swarm-cost" class="hint"></p></div>
      <button class="primary" id="start" type="submit">토론 시작 ${icon('arrow')}</button></div>
    </form>`;
  editMembers(
    seed
      ? Object.values(seed.policies)
      : ['제품 기획자', '정보 보호 담당자', '현장 사용자'].map((role, i) => ({
          role,
          provider: both[i % 2],
          mode: 'auto',
          start: true,
        }))
  );
  $('#swarm').addEventListener('input', updateSwarm);
  $('#swarm').addEventListener('submit', (ev) => {
    ev.preventDefault();
    const f = ev.target.elements;
    mutate('start', {
      kind: 'swarm',
      ...(f.method.value === 'select' ? { mode: 'select' } : {}),
      topic: f.topic.value.trim(),
      keep: f.keep.checked,
      members: memberData(),
    });
  });
}
function isGroup(r) {
  return r.kind === 'swarm';
}
const ids = (r) => Object.keys(r.policies);
const eachRole = (r, fn) => ids(r).map(fn).join('');
const engine = (r, s) => r.policies[s].provider || s;
const label = (r, s) => (isGroup(r) ? escapeText(r.policies[s].role) : agents[s]);
function audience(r, s) {
  return ids(r)
    .filter((id) => id !== s)
    .map((id) => label(r, id))
    .join(', ');
}
const roleIcon = (r, s) => (r.agents ? avatar(r.policies[s]) : logo(engine(r, s)));
function groupOverview(r) {
  return `<section class="card group-topic" aria-label="토론 주제">${
    r.previous
      ? `<p class="hint">직전 토론의 주제와 공개 발언을 반영했습니다. ${
          state.rooms.some((x) => x.id === r.previous)
            ? `<button class="link" data-action="room" data-id="${r.previous}">직전 토론 보기</button>`
            : ''
        }</p>`
      : ''
  }
    ${body(r.jobs.p1.topic)}
    <div class="participants">${eachRole(
      r,
      (s) => `<div class="participant">${roleIcon(r, s)}
    <div><strong>${label(r, s)}</strong>${!r.selection && s === 'p1' ? '<span class="lead">종합</span>' : ''}
    <small>${r.agents ? escapeText(r.policies[s].specialty) + ' · ' : ''}${
        agents[engine(r, s)]
      } · ${agentState(r, s)}</small></div></div>`
    )}</div></section>`;
}
function groupLine(r, m) {
  const people = ids(r).filter((k) => k !== m.from);
  const receipts = people.map(
    (k) => label(r, k) + ' ' + (m.receipts[k] ? stamp(m.receipts[k], true) : '대기')
  );
  return `<article class="message group-line">
    ${roleIcon(r, m.from)}<div class="line"><div class="meta">
      <strong>${label(r, m.from)}</strong><span>${agents[engine(r, m.from)]}</span>
      <time>${stamp(m.sent, true)}</time></div>
      <div class="bubble">${body(m.text)}</div>
      <span class="receipt">${m.received ? icon('double', 15) : icon('clock', 13)}수신 · ${receipts.join(
    ' / '
  )}</span>
    </div></article>`;
}
function groupPolicy(r) {
  return `<div class="group-policy"><h2>고정 참여자 ${ids(r).length}명</h2>
    <p class="muted">주제와 역할 및 전송된 발언은 모두에게 공개됩니다. 1:1 기록과 개인 자료는 포함되지 않습니다.</p>
    ${eachRole(
      r,
      (s) => `<div class="group-rule">${roleIcon(r, s)}<strong>${label(r, s)}</strong>
    <span>${r.policies[s].start ? '선제 발언 허용' : '답장만'}</span><span>${
        r.policies[s].mode === 'review' ? '승인 후 전송' : '자동 전송'
      }</span></div>`
    )}
    <p class="hint">새 발언이 오면 모두가 종료 여부를 다시 판단합니다. 참여자를 변경하려면 새 토론을 시작하세요.</p>
  </div>`;
}
function compose(seed) {
  content.innerHTML =
    head(
      '새 협업',
      '각자 맡을 업무를 정하면 필요한 정보를 서로 묻고 답합니다.',
      `<button type="button" class="secondary" data-action="examples">${icon(
        'flask',
        17
      )}예제 불러오기</button>`
    ) +
    kindTabs(false) +
    `<form id="compose" autocomplete="off">
    <label class="field name">협업 이름<input name="title" type="text" maxlength="80" required placeholder="예. 센서 데이터 용량 계산" value="${escapeText(
      seed?.title
    )}"></label>
    <div class="pair">${each((s) => agentBox(s, seed))}<span class="bridge">${icon(
      'swap',
      18
    )}</span></div>
    <div class="privacy">${icon(
      'lock',
      17
    )}<span>담당 업무는 상대에게 공유될 수 있습니다. 개인 정보와 비밀은 입력하지 마세요. 협업 이름은 이 Mac에만 남습니다.</span></div>
    <div class="submit-row"><div><label class="remember"><input type="checkbox" name="keep">완료한 협업을 이 Mac에 7일 보관</label><p class="hint">기본 10분 보관 · 실제 모델 사용량이 발생합니다.</p></div>
    <button id="start" class="primary" type="submit">협업 시작 ${icon('arrow')}</button></div></form>`;
  $('#compose').addEventListener('submit', submit);
  $('#compose').addEventListener('input', updatePolicy);
  updatePolicy();
}
function updatePolicy() {
  const f = $('#compose').elements;
  for (const s of both) {
    const active = f[s + '-share'].checked && f[other(s) + '-accept'].checked;
    $('#' + s + '-scope').textContent = active
      ? '양쪽이 허용했습니다. 이 참고 자료를 업무 입력에 포함합니다.'
      : agents[other(s)] + '의 수신과 내 공개가 모두 켜져야 이 자료를 사용합니다.';
  }
  $('#start').disabled = !!state.active || !both.every((s) => state.clients[s]);
  if ($('#start').disabled)
    $('#start').textContent = state.active ? '기존 협업 진행 중' : 'CLI 설치 필요';
  else $('#start').innerHTML = '협업 시작 ' + icon('arrow');
}
async function submit(ev) {
  ev.preventDefault();
  const f = ev.target.elements;
  const data = { title: f.title.value.trim(), keep: f.keep.checked };
  for (const s of both) {
    const value = (k) => f[s + '-' + k];
    data[s] = { brief: value('brief').value.trim(), mode: value('mode').value };
    for (const k of ['share', 'accept', 'start']) data[s][k] = value(k).checked;
    data[s].facts = data[s].share && f[other(s) + '-accept'].checked ? value('facts').value.trim() : '';
  }
  await mutate('start', data);
}
function agentState(r, s) {
  if (r.errors[s]) return '실행 실패';
  if (r.results[s]) return '작업 완료';
  if (r.finished) return '종료';
  if (r.selection) return r.selection.ready.includes(s) ? '제출 완료 · 대기' : stages[r.selection.phase];
  if (r.pending[s]) return '승인 대기';
  if (r.status === 'closed') return '결과 작성 중';
  if (r.messages.some((m) => m.from === s && !m.received)) return '수신 대기';
  if (r.idle?.[s] && isGroup(r)) return '종료 제안 · 대기';
  return r.checks[s] ? '의견 교환 중' : '답변 생성 중';
}
function approval(r, s, link) {
  const draft = r.pending[s];
  if (!draft) return '';
  return `<article class="review" data-room="${r.id}" data-side="${s}" data-ticket="${draft.id}">
    ${
      link
        ? `<button class="link" data-action="room" data-id="${r.id}">${escapeText(r.title)} ${icon(
            'chevron',
            16
          )}</button>`
        : ''
    }
    <div class="row">${roleIcon(r, s)}<strong>${label(r, s)} → ${audience(
    r,
    s
  )}</strong><span class="badge warn">전송 전</span></div>
    <div class="hint">전송할 원문</div><p class="bodytext">${escapeText(
      draft.text
    )}</p><div class="actions">
    <button class="secondary" data-action="decline">거절하고 종료</button>
    <button class="primary" data-action="approve">${icon(
      'check',
      16
    )}승인 후 보내기</button></div></article>`;
}
function empty(name, title, hint) {
  return `<div class="empty"><div class="empty-icon">${icon(
    name,
    26
  )}</div><h2>${title}</h2><p>${hint}</p></div>`;
}
function dialogue(r) {
  const count = r.messages.filter((m) => m.received).length;
  const log = r.messages
    .map((m) =>
      isGroup(r)
        ? groupLine(r, m)
        : `<article class="message ${m.from}">
    ${logo(m.from)}<div class="line"><div class="meta"><strong>${agents[m.from]}</strong>
    <time>${stamp(m.sent, true)}</time>
    <span class="receipt" title="${
      m.received ? '상대가 ' + stamp(m.received, true) + '에 수신' : '상대가 아직 확인하지 않았습니다'
    }">${m.received ? icon('double', 15) + ' 수신' : icon('clock', 13) + ' 대기'}</span></div>
    <div class="bubble">${body(m.text)}</div></div></article>`
    )
    .join('');
  if (!log && Object.keys(r.pending).length)
    return empty('inbox', '발신 승인 대기 중', '위에서 승인한 문장만 상대에게 전달됩니다.');
  if (!log && !r.finished)
    return empty(
      'message',
      '에이전트가 업무를 확인하고 있습니다',
      '서로에게 필요한 정보가 있을 때 대화가 시작됩니다.'
    );
  if (!log)
    return empty(
      'message',
      '주고받은 메시지가 없습니다',
      r.status === 'closed' ? '각자 업무를 마쳤습니다.' : '중단되기 전에 전달된 메시지가 없습니다.'
    );
  return `<div class="conversation">${log}
    <div class="end">${
      r.finished
        ? r.status === 'closed'
          ? icon('check', 15) + ' 대화 완료'
          : '대화 종료'
        : '업무 진행 중'
    } · ${count}건 수신</div></div>`;
}
function outputs(r) {
  return eachRole(
    r,
    (s) => `<article class="result">
    <div class="row">${roleIcon(r, s)}<h2>${s === 'p1' ? '토론 종합 · ' : ''}${label(r, s)}</h2>${
      r.results[s]
        ? `<button class="secondary small-button" data-action="copy" data-side="${s}">${icon(
            'copy',
            15
          )}Markdown 복사</button>`
        : ''
    }</div>
    ${
      r.results[s]
        ? body(r.results[s])
        : `<p class="muted">${
            r.errors[s]
              ? explain(r.errors[s])
              : r.finished
              ? '결과 없이 종료되었습니다.'
              : '결과를 작성하고 있습니다.'
          }</p>`
    }</article>`
  );
}
function policy(r) {
  if (isGroup(r)) return groupPolicy(r);
  return `<div class="policy">${each((s) => {
    const p = r.policies[s];
    return `<section><div class="row">${logo(s)}<h2>${agents[s]}</h2></div>
      <dl><dt>먼저 대화 시작</dt><dd>${p.start ? '허용' : '답장만'}</dd>
      <dt>메시지 발신</dt><dd>${p.mode === 'auto' ? '자동 전송' : '승인 후 전송'}</dd>
      <dt>참고 자료 공개</dt><dd>${p.share ? '허용' : '꺼짐'}</dd>
      <dt>상대 자료 수신</dt><dd>${p.accept ? '허용' : '꺼짐'}</dd>
      <dt>실제 참고 자료</dt><dd>${r.jobs[s].facts ? '입력에 포함' : '없음'}</dd></dl>
      ${r.jobs[s].facts ? body(r.jobs[s].facts) : ''}</section>`;
  })}</div><p class="footnote">${icon(
    'lock',
    16
  )}업무 문장은 공유할 수 있습니다. 범위를 변경하려면 협업을 중단하고 새로 시작하세요.</p>`;
}
const stages = {
  start: '참여자 확인 중', draft: '독립 답변 생성 중', review: '다른 답변 평가 중',
  debate: '반론 작성 중', revise: '답변 수정 중', vote: '투표 중',
  runoff: '결선 토론 중', revote: '결선 투표 중',
};
function selectionDetail(r) {
  const { result, phase, ready } = r.selection;
  if (!result) {
    if (r.finished) return '';
    return `<section class="card" role="status"><h2><i class="dot run"></i>
      ${stages[phase]} · ${ready.length}/${ids(r).length}명 제출</h2><p>${selectionHint}</p></section>`;
  }
  const { winner, answers, rounds } = result;
  const tally = rounds.map((round, i) =>
    `<section class="card"><h3>${i ? '결선' : '1차'} 투표 · ${Object.entries(round.counts)
      .map(([k, n]) => escapeText(k) + ' ' + n + '표').join(' · ')}</h3>
      ${round.reasons.map(({ answer, text }) =>
        `<p><strong>${answer === '-' ? '기권' : escapeText(answer)}</strong> · ${escapeText(text)}</p>`
      ).join('')}</section>`
  ).join('');
  return `<section class="card"><h2>${winner
    ? '선정 답변 ' + escapeText(winner) + ' · ' + rounds.at(-1).counts[winner] + '/' + ids(r).length + '표'
    : '과반 미달 · 선정된 답변이 없습니다'}</h2>${winner ? body(answers[winner]) : ''}</section>`
    + tally + (result.runoff?.length
      ? '<details class="card"><summary>결선 토론</summary>' + result.runoff.map(body).join('') + '</details>'
      : '') + Object.entries(answers).map(([k, value]) =>
      `<article class="card">${winner === k ? '' : '<h3>답변 ' + escapeText(k) + '</h3>' + body(value)}
      <details><summary>답변 ${escapeText(k)} 평가와 반론</summary>
      ${result.feedback[k].map(body).join('')}<h4>반론</h4>${body(result.debate[k])}</details></article>`
    ).join('');
}

function detail(r) {
  const done = !!r.finished,
    received = r.messages.filter((m) => m.received).length;
  const save = r.retain_until > r.until && (!done || r.status === 'closed');
  const retention = done
    ? stamp(save ? r.retain_until : r.until, false, true) + '까지 보관'
    : save
    ? '완료 시 7일 보관'
    : '10분 보관';
  const subtitle = `${stamp(r.created, false, true)} 시작 · ${
    done ? Math.max(0, r.finished - r.created) + '초 소요' : '<span id="remaining">최대 165초</span>'
  } · ${retention}`;
  const display = `<button class="secondary" data-action="source" aria-pressed="${showSource}">${
    showSource ? icon('eye', 16) + ' Markdown 보기' : icon('code', 16) + ' 원문 보기'
  }</button>`;
  const follow =
    r.agents && !r.selection && done && r.status === 'closed'
      ? `<button class="primary" data-action="follow-up">${icon('message', 16)}이어서 질문</button>`
      : '';
  const actions = done
    ? `<button class="secondary" data-action="repeat">${icon('copy', 16)}설정 복사</button>
    <button class="icon bordered" data-action="remove" aria-label="기록 삭제" title="기록 삭제">${icon(
      'trash',
      17
    )}</button>`
    : `<button class="secondary danger" data-action="remove">${icon('stop', 15)}협업 중단</button>`;
  const recovered = Object.keys(r.recovered || {});
  const notice = recovered.length
    ? `<p class="footnote recovered">${icon('check', 16)}${recovered
        .map((s) => label(r, s))
        .join(', ')} · 실행 중 오류 이벤트가 있었고 이후 최종 응답과 작업 완료를 확인했습니다.</p>`
    : '';
  const issues = Object.entries(r.errors)
    .map(([s, e]) => `<p class="notice">${icon('alert', 16)}${label(r, s)} · ${explain(e)}</p>`)
    .join('');
  if (r.selection) {
    return head('상호 평가·선정' + badge(r), subtitle, display + actions)
      + issues + groupOverview(r) + selectionDetail(r);
  }
  const labels = {
    messages: ['message', isGroup(r) ? '토론' : '대화', r.messages.length],
    results: ['file', isGroup(r) ? '종합·의견' : '작업 결과', Object.keys(r.results).length],
    policy: ['lock', '공유 설정', null],
  };
  return (
    head(
      (isGroup(r) ? 'Swarm 토론' : escapeText(r.title)) + badge(r),
      subtitle,
      display + actions + follow
    ) +
    issues +
    notice +
    (isGroup(r)
      ? groupOverview(r)
      : `<div class="pair overview">${each(
          (s) => `<article class="card summary">
    <div class="agent-top">${logo(s)}<h2>${agents[s]}</h2><span class="phase ${
            r.results[s] ? 'ok' : ''
          }">${r.results[s] ? icon('check', 14) : '<i class="dot"></i>'}${agentState(r, s)}</span></div>
    ${body(r.jobs[s].brief)}</article>`
        )}
    <span class="bridge">${icon('swap', 18)}</span></div>`) +
    `${eachRole(r, (s) => approval(r, s, false))}
    <section class="card feed"><div class="feed-head"><div class="tabs">
      ${Object.entries(labels)
        .map(
          ([id, [key, t, n]]) =>
            `<button data-action="tab" data-tab="${id}" aria-pressed="${tab === id}">${icon(
              key,
              17
            )}${t}${n === null ? '' : `<span>${n}</span>`}</button>`
        )
        .join('')}
    </div><span class="ratio">${
      !done
        ? '<i class="dot run"></i>실시간'
        : tab === 'messages'
        ? icon('double', 16) + ' ' + received + '/' + r.messages.length + ' 수신'
        : ''
    }</span></div>
    ${tab === 'messages' ? dialogue(r) : tab === 'results' ? outputs(r) : policy(r)}</section>`
  );
}
function historyList(query) {
  const rows = state.rooms.filter((r) => r.title.toLowerCase().includes(query.trim().toLowerCase()));
  $('#records').innerHTML =
    rows
      .map(
        (r) => `<button class="record" data-action="room" data-id="${r.id}">
    <div class="duo">${eachRole(r, (s) => roleIcon(r, s))}</div><span class="entry"><strong>${
          isGroup(r) ? 'Swarm · ' : ''
        }${escapeText(r.title)}</strong>
    <small>${stamp(r.created, false, true)} · 대화 ${r.messages.length}건 · 결과 ${
          Object.keys(r.results).length
        }건</small></span>${badge(r)}${icon('chevron', 16)}</button>`
      )
      .join('') ||
    empty(
      'history',
      '기록이 없습니다',
      query ? '다른 이름으로 검색해 보세요.' : '이 화면에서 시작한 협업이 표시됩니다.'
    );
}
function render() {
  if (inAgents()) return agentUI.refresh();
  const focus = document.activeElement,
    search = $('#search')?.value || '';
  const before = window.scrollY;
  if (view === 'new') {
    updatePolicy();
    return;
  }
  if (view === 'swarm') {
    updateSwarm();
    return;
  }
  if (view === 'history') {
    content.innerHTML =
      head('협업 기록', '이 Mac에서 시작한 협업의 대화와 결과를 확인합니다.') +
      `<label class="search">${icon(
        'search'
      )}<input id="search" type="search" placeholder="협업 이름 검색" aria-label="협업 이름 검색"></label><section id="records" class="card"></section>`;
    $('#search').value = search;
    historyList(search);
    if (focus?.id === 'search') $('#search').focus({ preventScroll: true });
    $('#search').addEventListener('input', (e) => historyList(e.target.value));
  } else if (view === 'inbox') {
    const items = state.rooms.map((r) => eachRole(r, (s) => approval(r, s, true))).join('');
    content.innerHTML =
      head('승인함', '아직 전달되지 않은 문장을 확인하고 전송 여부를 결정하세요.') +
      (items ||
        empty(
          'inbox',
          '대기 중인 요청이 없습니다',
          '승인 후 전송을 선택한 에이전트의 초안이 여기에 표시됩니다.'
        ));
  } else if (room()) content.innerHTML = detail(room());
  countdown();
  window.scrollTo(0, before);
}
function modal(title, html) {
  dialog.innerHTML = `<div class="dialog-title"><h2 id="dialog-heading">${title}</h2><button class="icon" data-action="close" aria-label="닫기">${icon(
    'x'
  )}</button></div>${html}`;
  if (!dialog.open) dialog.showModal();
}
function confirmDialog(title, question, action, label, payload) {
  modal(
    title,
    `<p>${question}</p><div class="actions"><button class="secondary" data-action="close">취소</button><button class="primary destructive" data-action="confirm">${label}</button></div>`
  );
  dialog.querySelector('[data-action="confirm"]').onclick = () => {
    dialog.close();
    mutate(action, payload);
  };
}
async function mutate(action, payload) {
  if (locked || stopped) return;
  locked = true;
  generation++;
  clearTimeout(pollTimer);
  try {
    const result = await api(action, payload);
    if (action === 'stop') {
      stopped = !remembered;
      localStorage.removeItem('peer-session');
      key = '';
      closeScreen('로컬 서버를 종료했습니다');
      if (remembered) pollTimer = setTimeout(refresh, 6000);
      return;
    }
    await refresh();
    if (action === 'start' && state.rooms.some((r) => r.id === result.room))
      navigate('room', result.room);
    if (action === 'remove') toast('실행과 로컬 기록을 정리했습니다.');
    if (action === 'approve') toast('원문을 승인했습니다.');
    if (action === 'decline') toast('발신을 거절하고 협업을 종료했습니다.');
    if (action === 'reset-chat') toast('1:1 대화를 초기화했습니다.');
    if (action === 'remove-agent') toast('에이전트를 삭제했습니다.');
    return result;
  } catch (e) {
    toast(explain(e.message));
    await refresh();
  } finally {
    locked = false;
  }
}
document.addEventListener('click', async (e) => {
  const button = e.target.closest('[data-action]');
  if (!button || locked) return;
  const action = button.dataset.action;
  if (action === 'register-browser') return registerBrowser();
  if (action === 'menu') {
    shell.classList.toggle(matchMedia('(max-width: 840px)').matches ? 'open' : 'collapsed');
    return;
  }
  if (action === 'close') {
    dialog.close();
    return;
  }
  if (action === 'format') {
    applyFormat(button.closest('.editor').querySelector('textarea'), button.dataset.format);
    return;
  }
  if (action === 'preview') {
    const field = button.closest('.editor');
    const preview = field.querySelector('.md-preview');
    preview.hidden = !preview.hidden;
    button.setAttribute('aria-expanded', String(!preview.hidden));
    if (preview.hidden) preview.replaceChildren();
    else updatePreview(field.querySelector('textarea'));
    return;
  }
  if (action === 'source') {
    showSource = !showSource;
    render();
    $('[data-action="source"]').focus({ preventScroll: true });
    return;
  }
  if (action === 'markdown-help') {
    const example =
      '## 배포 계획\n\n**목표**와 *근거*를 정리합니다.\n\n- [x] 범위 확인\n- [ ] 결과 검토\n\n> 검토 후 공유합니다.\n\n| 항목 | 담당 |\n| --- | --- |\n| 검토 | Gemini |\n\n```python\nprint("hello")\n```';
    modal(
      'Markdown 사용 방법',
      `<p>아래 예시처럼 입력하세요. 미리보기를 켜면 작성 중인 내용이 입력창 아래에 표시됩니다.</p>
      <pre class="markdown-source">${escapeText(example)}</pre>
      <p>문자를 선택하고 도구 모음을 사용하거나 ⌘ 또는 Ctrl과 함께 B(굵게), I(기울임), K(링크)를 누르세요.</p>
      <p class="hint">미리보기는 브라우저 안에서 처리합니다. HTML과 이미지는 실행하거나 불러오지 않으며 웹 링크는 클릭하면 새 탭에서 열립니다. 전송과 복사에는 Markdown 원문을 사용합니다.</p>`
    );
    return;
  }
  if (action === 'guide') {
    modal(
      'Peer 사용 방법',
      `<h3>내 에이전트</h3><p>이름과 성격을 정해 저장하고 1:1로 이야기하세요. 카드에서 2~4명을 토론에 추가하면 같은 주제를 검토합니다. 이어서 질문하면 같은 명단에 직전 공개 발언을 공유합니다.</p><h3>01 · 각자 업무 맡기기</h3><p>두 업무 협업은 각자 맡은 일을 주고, Swarm 토론은 한 주제와 참여자 2~4명의 역할을 정합니다. 예제를 불러오면 합성 업무로 시험할 수 있습니다.</p>
    <h3>02 · 전달 범위 정하기</h3><p>담당 업무는 대화에 활용됩니다. 추가 자료는 발신 측의 공개와 상대의 수신을 모두 켜야 포함됩니다. 민감한 정보는 입력하지 마세요.</p>
    <h3>03 · 대화와 결과 확인하기</h3><p>새 Codex와 Gemini 세션이 필요한 경우에만 서로 질문합니다. 승인 후 전송을 선택했다면 승인함에서 초안을 확인하세요. 결과는 에이전트별로 표시됩니다.</p>
    <p class="hint">최대 165초 · 한 방 합계 8개 메시지 · 각 20회 도구 호출. 창을 닫아도 시작한 작업은 계속됩니다.</p>`
    );
    return;
  }
  if (action === 'help') {
    modal(
      '연결 및 설정',
      `<p>이 Mac의 로그인과 설치된 CLI를 사용해 참여자별 새 작업 세션을 시작합니다. 기존 채팅은 읽지 않습니다.</p>
      ${each(
        (s) =>
          `<div class="client">${logo(s)}${agents[s]}<span class="cli">${
            state.clients[s] ? 'CLI 설치됨' : '연결 확인 필요'
          }</span></div>`
      )}
      <p class="hint">설치 여부만 표시합니다. 로그인과 실제 응답은 실행할 때 확인합니다. 승인 방식과 공개 범위는 협업마다 설정합니다.</p>
      <h3>브라우저 연결</h3>
      ${remembered
        ? '<p>등록된 브라우저입니다. 서버를 재시작해도 자동으로 연결됩니다.</p>'
        : '<p>이 Mac에서 한 브라우저만 자동으로 다시 연결할 수 있습니다.</p>' + registerButton}
      <p class="hint">등록 해제 명령은 <code>agent-peer gui --forget-browser</code>입니다.</p>
      <h3>로컬 서버</h3><p>${escapeText(
        location.origin
      )}<br>다시 열려면 터미널에서 <code>agent-peer gui</code>를 실행하세요.</p>
      <button class="secondary danger" data-action="shutdown">${icon(
        'power',
        16
      )}로컬 서버 종료</button>`
    );
    return;
  }
  if (!view || stopped) {
    toast('터미널에서 agent-peer gui를 실행하세요.');
    return;
  }
  if (agentUI.handle(button, room())) return;
  if (['new', 'swarm', 'home', 'history', 'inbox', 'room'].includes(action))
    navigate(action, button.dataset.id);
  if (action === 'tab') {
    tab = button.dataset.tab;
    render();
    $('.tabs [aria-pressed="true"]').focus({ preventScroll: true });
  }
  if (action === 'repeat') navigate(isGroup(room()) ? 'swarm' : 'new', '', room());
  if (action === 'topic') {
    $('#swarm').elements.topic.value = demoTopic;
    updatePreview($('#swarm').elements.topic);
    updateSwarm();
  }
  if (action === 'add' || action === 'drop') {
    const items = memberData();
    if (action === 'add' && items.length < 4)
      items.push({ role: '', provider: both[items.length % 2], mode: 'auto', start: true });
    if (action === 'drop' && items.length > 2) items.splice(Number(button.dataset.index), 1);
    editMembers(items);
    if (action === 'add') $('#members .member:last-child [name="role"]').focus();
  }
  if (action === 'examples')
    modal(
      '예제 불러오기',
      `<p>협업 이름과 두 업무를 예제로 바꿉니다. 실제 실행은 협업 시작을 누를 때 이뤄집니다.</p>${examples
        .map(
          (x, i) =>
            `<button class="example" data-action="sample" data-index="${i}"><span><strong>${
              x[0]
            }</strong><small>${
              [
                '서로에게 필요한 조건이 하나씩 있는 업무',
                '기기 명세를 확인한 뒤 계산하는 업무',
                '연락할 필요가 없는 독립 업무',
              ][i]
            }</small></span>${icon('chevron')}</button>`
        )
        .join('')}`
    );
  if (action === 'sample') {
    const [title, codex, gemini] = examples[Number(button.dataset.index)];
    const f = $('#compose').elements;
    f.title.value = title;
    f['codex-brief'].value = codex;
    f['gemini-brief'].value = gemini;
    for (const s of both) f[s + '-facts'].value = '';
    $$('#compose textarea').forEach(updatePreview);
    dialog.close();
    updatePolicy();
  }
  if (action === 'copy' || action === 'copy-code') {
    const code = action === 'copy-code';
    const text = code
      ? button.closest('.code-block').querySelector('code').textContent
      : room().results[button.dataset.side];
    try {
      await navigator.clipboard.writeText(text);
      toast(code ? '코드를 복사했습니다.' : 'Markdown 원문을 복사했습니다.');
    } catch {
      toast('클립보드 접근을 허용해주세요.');
    }
  }
  if (action === 'approve' || action === 'decline') {
    const { room: rid, side, ticket } = button.closest('[data-ticket]').dataset;
    if (action === 'approve') await mutate(action, { room: rid, side, ticket });
    else
      confirmDialog(
        '발신을 거절할까요?',
        '이 문장을 전송하지 않고 모든 참여자의 실행을 종료합니다.',
        'decline',
        '거절하고 종료',
        { room: rid, side, ticket }
      );
  }
  if (action === 'remove') {
    const done = !!room().finished;
    confirmDialog(
      done ? '이 기록을 삭제할까요?' : '진행 중인 협업을 중단할까요?',
      (done ? '' : '모든 참여자의 실행을 중단합니다. ') +
        '대화와 결과를 로컬에서 삭제합니다. 이미 모델에 전달한 내용은 회수되지 않습니다.',
      'remove',
      done ? '기록 삭제' : '중단 및 삭제',
      { room: selected }
    );
  }
  if (action === 'shutdown')
    confirmDialog(
      '로컬 서버를 종료할까요?',
      '진행 중인 협업은 중단하고 해당 기록을 삭제합니다. 완료된 기록은 보관 기간 동안 유지됩니다.',
      'stop',
      '서버 종료',
      {}
    );
});
window.addEventListener('storage', (event) => {
  if (!remembered && event.key === 'peer-session' && event.newValue && event.newValue !== key) {
    key = event.newValue;
    stopped = false;
    refresh();
  }
});
function countdown() {
  const timer = $('#remaining'),
    r = room();
  if (!timer || !r) return;
  const elapsed = Math.max(0, Math.floor(Date.now() / 1000 - r.created));
  if (r.selection) {
    timer.textContent = Math.floor(elapsed / 60) + '분 ' + pad(elapsed % 60) + '초 경과';
    return;
  }
  const left = Math.max(0, 165 - elapsed);
  timer.textContent = '제한 시간까지 ' + pad(Math.floor(left / 60)) + ':' + pad(left % 60);
}
setInterval(countdown, 1000);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') shell.classList.remove('open');
});
refresh();
