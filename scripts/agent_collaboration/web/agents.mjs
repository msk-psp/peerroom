import { escapeText as esc, renderMarkdown } from './markdown.mjs';

const colors = {
  iris: '보라',
  sea: '청록',
  apricot: '오렌지',
  berry: '분홍',
  sky: '파랑',
  moss: '초록',
};
const modes = { auto: '자동 전송', review: '승인 후 전송', off: '1:1 전용' };
const ref = ({ id, revision }) => ({ id, revision });
const equals = (a, b) => a && b && a.id === b.id && a.revision === b.revision;

export function methodField(selected = false) {
  return `<label class="field">진행 방식
    <select id="method" name="method">
      <option value="free">자유 토론 · 2~4명</option>
      <option value="select" ${selected ? 'selected' : ''}>상호 평가·선정 · 3~4명</option>
    </select></label>`;
}

export function selectionBlock(members) {
  if (members.length < 3) return '상호 평가·선정에는 최소 세 명이 필요합니다.';
  if (members.some((p) => !p.start || p.mode !== 'auto'))
    return '선제 발언과 자동 전송을 허용한 참여자만 평가할 수 있습니다.';
  return '';
}
export const selectionHint =
  '독립 답변 → 익명 평가 → 반론 → 수정 → 투표 · 본인 답 제외 · 과반 미달 시 결선 1회 · 1인당 모델 5~7회 호출';

export function avatar(agent) {
  return `<span aria-hidden="true" class="portrait tone-${esc(agent.color)}">${esc(
    Array.from(agent.name || agent.role || '?')[0]
  )}</span>`;
}

export function agentViews({
  content,
  state,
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
}) {
  const $ = (s) => content.querySelector(s);
  const find = (id) => state().agents.find((a) => a.id === id);
  let page,
    current,
    picked = [],
    previous = null;

  function card(a) {
    const index = picked.findIndex((p) => equals(p, a));
    const title = esc(a.name);
    return `<article class="card bot-card ${index >= 0 ? 'selected' : ''}">
      <div class="bot-top">${avatar(a)}<div><h2>${title}</h2><span>${esc(a.specialty)}</span></div>
       <button class="icon" data-action="profile" data-id="${
         a.id
       }" title="편집" aria-label="${title} 편집">${icon('edit', 17)}</button></div>
      <p class="bot-excerpt">${esc(a.persona)}</p>
      <div class="bot-tags"><span>${agents[a.provider]}</span><span>${modes[a.mode]}</span>${
      a.mode !== 'off' && !a.start ? '<span>답장만</span>' : ''
    }${a.contacts !== null ? '<span>상대 제한</span>' : ''}</div>
      <div class="bot-actions"><button class="secondary" data-action="chat" data-id="${
        a.id
      }" aria-label="${title} 1:1 대화">${icon('message', 16)}1:1 대화</button>
      <button class="secondary" data-action="pick" data-id="${a.id}" aria-pressed="${index >= 0}" ${
      a.mode === 'off' || previous ? 'disabled' : ''
    } aria-label="${title} 토론 참여">${
      index >= 0 ? icon('check', 15) + '선택 ' + (index + 1) : icon('plus', 15) + '토론에 추가'
    }</button></div>
    </article>`;
  }

  function gallery(seed) {
    previous = seed?.previous || null;
    picked = seed?.agents?.map(ref) || [];
    content.innerHTML =
      head(
        '내 에이전트',
        '나만의 에이전트를 만들고, 따로 만나거나 함께 토론하세요.',
        `<button class="primary" data-action="profile">${icon('plus', 17)}에이전트 만들기</button>`
      ) +
      `<div id="agent-grid"></div>
      <form id="group-chat" class="card">
        <div class="row"><h2>${
          previous ? '이어서 토론하기' : '에이전트끼리 토론하기'
        }</h2><span class="badge live" id="picked-count"></span></div>
        ${previous ? '' : methodField(seed?.selection)}
        <p class="hint" id="group-scope"></p>
        <div id="picked"></div>
        ${editor(
          'topic',
          previous ? '추가 질문' : '토론 주제',
          seed?.topic,
          '예. 두 관점에서 첫 파일럿 대상을 정해 주세요. 서로의 의견을 검토하고 이견은 따로 남겨주세요.',
          3,
          2000
        )}
        <p class="hint" id="exposure"></p>
        <div class="submit-row"><div><label class="remember"><input type="checkbox" name="keep">완료한 토론을 이 Mac에 7일 보관</label><p id="group-status" class="hint"></p></div>
        <button type="submit" class="primary" id="start">토론 시작 ${icon('arrow')}</button></div>
      </form>`;
    $('#method')?.addEventListener('change', updateGallery);
    $('#group-chat').addEventListener('submit', (e) => {
      e.preventDefault();
      const f = e.target.elements;
      mutate('start', {
        kind: 'agents',
        ...(f.method?.value === 'select' ? { mode: 'select' } : {}),
        members: picked,
        topic: f.topic.value.trim(),
        keep: f.keep.checked,
        previous,
      });
    });
    updateGallery();
  }

  function updateGallery() {
    const list = state().agents;
    $('#agent-grid').innerHTML = list.length
      ? list.map(card).join('')
      : `<div class="card first-bot"><div class="empty-icon">${icon(
          'group',
          24
        )}</div><h2>첫 번째 에이전트를 만들어 보세요</h2><p>이름과 전문 분야, 말투와 판단 기준을 정할 수 있어요.</p><button class="secondary" data-action="profile">${icon(
          'plus',
          16
        )}새 에이전트</button></div>`;
    const members = picked.map((p) => find(p.id));
    const prior = state().rooms.find((r) => r.id === previous);
    const stale = picked.some((p, i) => !equals(p, members[i]));
    $('#picked-count').textContent = picked.length + ' / 4';
    const select = $('#method')?.value === 'select';
    $('#exposure').textContent = select
      ? '질문과 평가용 글을 함께 읽습니다. 작성자 이름과 1:1 기록은 붙이지 않습니다.'
      : '이름, 전문 분야, 주제와 전송한 발언을 참여자 전원이 읽습니다. 1:1 기록은 공유하지 않습니다.';
    $('#group-scope').textContent = select ? selectionHint : previous
      ? '이전 참여자에게 직전 주제와 공개 발언 ' +
        (prior?.messages.length || 0) +
        '건을 함께 보냅니다. 참여자를 바꾸려면 새 토론을 시작하세요.'
      : '위에서 2~4명을 선택하세요. 먼저 선택한 에이전트가 의견을 종합합니다.';
    $('#picked').innerHTML =
      (stale
        ? ''
        : members
            .map((a, i) => `<span>${avatar(a)}${esc(a.name)}${!select && i === 0 ? '<b>종합</b>' : ''}</span>`)
            .join('')) +
      (picked.length
        ? `<button type="button" class="link" data-action="agents">${
            previous ? '새 토론' : '선택 초기화'
          }</button>`
        : '');
    let reason = '';
    if (state().active) reason = '진행 중인 대화가 끝나면 시작할 수 있습니다.';
    else if (stale) reason = explain('stale_agent');
    else if (previous && !prior) reason = explain('invalid_parent');
    else if (select && selectionBlock(members)) reason = selectionBlock(members);
    else if (members.length < 2) reason = '토론에는 두 명 이상이 필요합니다.';
    else if (!members.some((a) => a.start)) reason = explain('no_initiator');
    else if (members.some((a) => !state().clients[a.provider])) reason = explain('missing_client');
    else {
      const denied = members.find(
        (a) =>
          a.mode === 'off' ||
          (a.contacts && members.some((b) => b.id !== a.id && !a.contacts.includes(b.id)))
      );
      if (denied) reason = denied.name + '의 허용 상대 설정을 확인하세요.';
    }
    $('#group-status').textContent =
      reason || (select ? '선택한 모델의 사용량이 발생합니다.' :
        '모두가 종료할 때까지 대화 · 방 전체 최대 8건 · 모델 사용량이 발생합니다.');
    $('#start').disabled = !!reason;
  }

  function profile(a) {
    const editing = !!a;
    const defaults = {
      name: '',
      provider: 'codex',
      color: 'iris',
      mode: 'auto',
      start: true,
      contacts: null,
    };
    a = a || defaults;
    const options = (values, selected) =>
      Object.entries(values)
        .map(
          ([key, label]) =>
            `<option value="${key}" ${key === selected ? 'selected' : ''}>${label}</option>`
        )
        .join('');
    const others = state().agents.filter((b) => b.id !== a.id);
    content.innerHTML =
      head(
        editing ? '에이전트 편집' : '에이전트 만들기',
        editing
          ? '실행 도구를 바꾸려면 새 에이전트를 만드세요. 이전 대화는 기존 에이전트에 남습니다.'
          : '입력한 설정은 이 Mac에 저장됩니다. 저장만으로 모델이 실행되지는 않습니다.',
        `<button class="secondary" data-action="agents">목록으로</button>`
      ) +
      `<form class="card profile-form" id="profile">
      <div class="identity-row"><div id="profile-avatar">${avatar(a)}</div>
        <label class="field">이름<input type="text" required name="name" maxlength="24" value="${esc(
          a.name
        )}" placeholder="예. Planner"></label>
        <label class="field">실행 도구<select name="provider" ${editing ? 'disabled' : ''}>${options(
        agents,
        a.provider
      )}</select></label>
        <label class="field">프로필 색상<select name="color">${options(colors, a.color)}</select></label>
      </div>
      <label class="field">전문 분야<input type="text" required maxlength="40" name="specialty" value="${esc(
        a.specialty
      )}" placeholder="예. 작은 실험을 설계하는 제품 기획자"></label>
      <div>${editor(
        'persona',
        '페르소나',
        a.persona,
        '말투, 가치관, 판단 기준, 다른 의견을 검토하는 방식을 자유롭게 적어주세요. 예. 먼저 구체적인 사용 장면을 묻고, 한 번에 검증할 수 있는 가설 하나를 제안해요. 차분하고 간결한 존댓말을 써요.',
        6,
        2000
      )}
      <p class="hint">이름과 전문 분야는 토론에 공개됩니다. 페르소나는 이 에이전트의 입력으로만 쓰이지만 발언에 드러날 수 있습니다. 비밀은 적지 마세요.</p></div>
      <div class="bot-rules"><h2>토론 참여 설정</h2>
        <label class="setting">메시지 발신<select name="mode">${options(modes, a.mode)}</select></label>
        <div id="bot-options">
          ${toggle('start', '먼저 말 걸기', a.start)}
          ${toggle('restrict', '선택한 에이전트와만 토론', a.contacts !== null)}
          <div id="contacts">${
            others
              .map(
                (b) =>
                  `<label class="remember"><input type="checkbox" name="contact" value="${b.id}" ${
                    a.contacts?.includes(b.id) ? 'checked' : ''
                  }>${esc(b.name)}</label>`
              )
              .join('') || '<p class="hint">다른 에이전트를 만든 뒤 선택할 수 있습니다.</p>'
          }
          <p class="hint">아무도 선택하지 않으면 토론에 참여할 수 없습니다. 모든 참여자가 서로 허용해야 합니다.</p></div>
        </div>
      </div>
      <div class="submit-row">${
        editing
          ? `<button class="secondary danger" data-action="remove-agent" type="button">${icon(
              'trash',
              15
            )}에이전트 삭제</button>`
          : '<span class="hint">1:1 대화는 각자 별도로 보관합니다.</span>'
      }
        <button class="primary" type="submit" id="save-agent">${
          editing ? '변경 사항 저장' : '에이전트 저장'
        } ${icon('check', 17)}</button></div>
    </form>`;
    const form = $('#profile');
    const update = () => {
      const f = form.elements;
      $('#profile-avatar').innerHTML = avatar({
        name: f.namedItem('name').value.trim(),
        color: f.color.value,
      });
      $('#bot-options').hidden = f.mode.value === 'off';
      $('#contacts').hidden = !f.restrict.checked;
    };
    form.addEventListener('input', update);
    update();
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = form.elements;
      const value = {
        name: f.namedItem('name').value.trim(),
        provider: f.provider.value,
        color: f.color.value,
        specialty: f.specialty.value.trim(),
        persona: f.persona.value.trim(),
        mode: f.mode.value,
        start: f.start.checked,
        contacts: f.restrict.checked ? new FormData(form).getAll('contact') : null,
      };
      const result = await mutate('save-agent', { ref: editing ? ref(a) : null, profile: value });
      if (result) {
        navigate('agents');
        toast('에이전트를 저장했습니다.');
      }
    });
  }

  function chat(a) {
    content.innerHTML =
      head(
        '1:1 대화',
        '이 에이전트와 나눈 대화는 다른 에이전트나 토론에 전달되지 않습니다.',
        `<button class="secondary" data-action="agents">목록으로</button><button class="icon bordered" data-action="profile" data-id="${
          a.id
        }" aria-label="에이전트 편집">${icon('edit', 17)}</button>`
      ) +
      `<section class="card direct-chat">
        <div class="bot-top" id="chat-name"></div>
        <div id="chat-log" role="log" aria-label="개인 대화"></div>
        <form id="private-chat">
          ${editor(
            'message',
            '메시지',
            '',
            '자유롭게 이야기해 보세요. ⌘ 또는 Ctrl과 Enter로 전송합니다.',
            3,
            2000
          )}
          <div class="submit-row"><div><label class="remember"><input type="checkbox" name="keep">이 문답을 7일 보관</label>
          <p class="hint">기본 10분 · 최근 20회 보관 · 답변에 최근 8회까지 활용</p></div>
          <div id="chat-action"></div></div>
        </form></section>
        <div class="chat-foot"><span class="hint">메시지를 보내면 설정한 모델이 실행됩니다.</span>
        <button class="link" data-action="reset-chat">대화 초기화</button></div>`;
    const form = $('#private-chat');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (state().active) return;
      const f = form.elements;
      const message = f.message.value.trim();
      if (!message) return;
      const result = await mutate('chat', {
        ref: ref(current),
        cursor: current.cursor,
        message,
        keep: f.keep.checked,
      });
      if (result && form.isConnected && f.message.value.trim() === message) {
        form.reset();
        f.message.dispatchEvent(new Event('input', { bubbles: true }));
        f.message.focus({ preventScroll: true });
      }
    });
    form.addEventListener('keydown', (e) => {
      if (
        e.target.tagName === 'TEXTAREA' &&
        e.key === 'Enter' &&
        !e.isComposing &&
        (e.metaKey || e.ctrlKey)
      ) {
        e.preventDefault();
        form.requestSubmit();
      }
    });
    updateChat(a);
  }

  function updateChat(a) {
    const mine = state().chat?.agent === a.id;
    const error = state().chat_error?.agent === a.id ? state().chat_error.error : null;
    const changed = !equals(current, a);
    const invalidated = changed || a.turns.length < current.turns.length;
    const input = $('#private-chat').elements.message;
    if (invalidated && input.value) {
      toast('프로필이나 이전 문답이 바뀌었습니다. 보내기 전에 최근 대화를 확인하세요.');
    }
    current = a;
    $('#chat-name').innerHTML = `${avatar(a)}<div><h2>${esc(a.name)}</h2><span>${esc(
      a.specialty
    )}</span></div><span class="soft">${agents[a.provider]}</span>`;
    const post = (message, author, caption = '') =>
      `<article class="direct-post ${author ? 'owner' : ''}"><div class="meta"><strong>${
        author ? '나' : esc(a.name)
      }</strong>${caption}</div><div class="bubble">${renderMarkdown(message)}</div></article>`;
    const log = $('#chat-log');
    const nearEnd = log.scrollHeight - log.clientHeight - log.scrollTop < 55;
    log.innerHTML =
      a.turns
        .map(
          (t) =>
            post(t.user, true, stamp(t.at, true)) +
            post(
              t.reply,
              false,
              stamp(t.until, false, true) + '까지 보관' + (t.notices?.length ? ' · 오류 후 복구됨' : '')
            )
        )
        .join('') +
      (mine
        ? post(state().chat.message, true) +
          `<p class="phase"><i class="dot run"></i>${esc(a.name)} 응답 작성 중</p>`
        : '') +
      (error ? `<p class="notice">${esc(explain(error))}</p>` : '');
    if (!log.children.length)
      log.innerHTML = `<div class="chat-greeting">${avatar(a)}<h2>${esc(
        a.name
      )}에게 첫 메시지를 보내세요</h2><p>${esc(a.specialty)} · ${agents[a.provider]}</p></div>`;
    if (nearEnd || mine) log.scrollTop = log.scrollHeight;
    $('#chat-action').innerHTML = mine
      ? `<button type="button" data-action="stop-chat" data-request="${
          state().chat.request
        }" class="secondary danger">응답 중단</button>`
      : `<button class="primary" type="submit" ${
          state().active || !state().clients[a.provider] ? 'disabled' : ''
        }>${
          state().active ? '다른 대화 진행 중' : state().clients[a.provider] ? '보내기' : 'CLI 설치 필요'
        } ${icon('arrow', 16)}</button>`;
    $('[data-action="reset-chat"]').disabled = !!state().active || !a.turns.length;
  }

  function open(view, id, seed) {
    page = view;
    current = id ? find(id) : null;
    if (id && !current) {
      navigate('agents');
      return;
    }
    if (page === 'agents') gallery(seed);
    if (page === 'profile') {
      profile(current);
      refresh();
    }
    if (page === 'chat') chat(current);
  }
  function refresh() {
    if (page === 'agents') updateGallery();
    if (current && !find(current.id)) {
      navigate('agents');
      return;
    }
    if (page === 'chat') updateChat(find(current.id));
    if (page === 'profile' && $('#save-agent')) {
      $('#save-agent').disabled = !!state().active;
      $('#save-agent').title = state().active ? '진행 중인 대화가 끝나면 저장할 수 있습니다.' : '';
      const del = $('[data-action="remove-agent"]');
      if (del) del.disabled = !!state().active;
    }
  }
  function handle(button, room) {
    const { action, id } = button.dataset;
    if (action === 'agents') {
      const topic = $('#swarm')?.elements.topic.value || $('#group-chat')?.elements.topic.value || '';
      navigate('agents', '', { topic });
    } else if (action === 'profile' || action === 'chat') {
      navigate(action, id);
    } else if (action === 'pick') {
      if (previous) return true;
      const agent = find(id);
      if (!agent || agent.mode === 'off') return true;
      const index = picked.findIndex((p) => p.id === id);
      if (index >= 0) picked.splice(index, 1);
      else if (picked.length < 4) picked.push(ref(agent));
      else {
        toast('한 번에 네 명까지 참여할 수 있습니다.');
        return true;
      }
      updateGallery();
      $('#agent-grid [data-action="pick"][data-id="' + id + '"]')?.focus({ preventScroll: true });
    } else if (action === 'remove-agent' || action === 'reset-chat') {
      const remove = action === 'remove-agent';
      confirmDialog(
        remove ? '에이전트를 삭제할까요?' : '1:1 대화를 초기화할까요?',
        esc(current.name) +
          (remove
            ? '의 프로필과 1:1 대화를 삭제합니다. 이미 참여한 토론은 기존 보관 기간까지 남습니다.'
            : '의 로컬 1:1 기록을 모두 삭제합니다. 이 작업은 되돌릴 수 없습니다.'),
        action,
        remove ? '삭제' : '초기화',
        { ref: ref(current), cursor: current.cursor }
      );
    } else if (action === 'stop-chat') {
      mutate(action, { request: button.dataset.request });
    } else if (action === 'follow-up' || (action === 'repeat' && room?.agents)) {
      navigate('agents', '', {
        agents: room.agents,
        selection: !!room.selection,
        topic: action === 'repeat' ? room.jobs.p1.topic : '',
        previous: action === 'follow-up' ? room.id : null,
      });
      $('#editor-topic').focus();
    } else return false;
    return true;
  }
  return { open, refresh, handle };
}
