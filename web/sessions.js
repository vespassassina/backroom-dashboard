// A project's sessions: start one, follow what the agent does, answer its questions, send the next message.
const SESS = {open: '', timer: 0};

function sessionsTab(p) {
  const box = h('div', {});
  clearTimeout(SESS.timer);
  if (SESS.open && SESS.project != p.name) SESS.open = '';
  SESS.project = p.name;
  SESS.open ? sessionView(p, box) : sessionList(p, box);
  return box;
}

const sessionState = s => pill(s.needs ? 'needs you' : s.state, s.needs || s.state == 'failed' ? 'warn' : s.state == 'working' ? 'ok' : '');

async function sessionList(p, box) {
  const text = h('textarea', {rows: 3, placeholder: 'What should the agent do?', 'aria-label': 'First message'});
  const pick = (label, values) => h('select', {'aria-label': label}, values.map(([v, t]) => h('option', {value: v}, t)));
  const mode = pick('Mode', [['default', 'Ask me'], ['acceptEdits', 'Accept edits'], ['plan', 'Plan only']]);
  const model = pick('Model', [['', 'Default model'], ['fable', 'Fable'], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']]);
  const own = h('input', {type: 'checkbox', checked: true});
  const rows = h('div', {});
  put(box, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try {
      const r = await api('session/start', {project: p.name, text: text.value, mode: mode.value, model: model.value, own_copy: own.checked});
      SESS.open = r.id; sessionView(p, box);
    } catch (err) {}
  }}, text, h('div', {class: 'row'}, mode, model, h('label', {}, own, ' Own copy (git worktree)')),
    h('div', {class: 'btns'}, h('button', {type: 'submit', class: 'btn go'}, 'Start session'))), rows);
  try {
    const list = (await api('sessions?project=' + encodeURIComponent(p.name))).sessions;
    put(rows, list.map(s => h('div', {class: 'row'},
      h('button', {class: 'link grow', onclick: () => { SESS.open = s.id; sessionView(p, box) }}, s.title), sessionState(s))));
  } catch (e) {}
}

async function sessionView(p, box) {
  const sid = SESS.open, log = h('div', {}), asks = h('div', {}), state = h('span', {}), head = h('div', {class: 'row'});
  const text = h('textarea', {rows: 2, placeholder: 'Next message', 'aria-label': 'Next message'});
  const send = h('button', {type: 'submit', class: 'btn go'}, 'Send');
  const stop = btn('Stop', async () => { try { await api('session/stop', {id: sid}); poll() } catch (e) {} });
  const back = () => { clearTimeout(SESS.timer); SESS.open = ''; sessionList(p, box) };
  put(box, head, log, asks, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try { await api('session/send', {id: sid, text: text.value}); text.value = ''; poll() } catch (err) {}
  }}, text, h('div', {class: 'btns'}, send, stop)));

  const line = e => e.type == 'user' ? h('div', {class: 'card'}, h('b', {}, 'You'), h('p', {style: 'white-space:pre-wrap'}, e.text))
    : e.type == 'text' ? h('p', {style: 'white-space:pre-wrap'}, e.text)
    : e.type == 'tool' ? h('p', {class: 'dim'}, e.text)
    : e.type == 'output' ? h('details', {}, h('summary', {class: 'dim'}, 'output'), h('pre', {style: 'white-space:pre-wrap'}, e.text))
    : e.type == 'error' ? h('p', {class: 'warn'}, e.text) : null;
  let after = 0, shown = '', seen = '';
  async function poll() {
    clearTimeout(SESS.timer);
    if (!box.isConnected || SESS.open != sid) return;
    let r;
    try { r = await api(`session?id=${sid}&after=${after}`) } catch (e) { return }
    if (SESS.open != sid) return;
    for (const e of r.events) if (e.seq > after) { after = e.seq; const el = line(e); if (el) log.append(el) }
    const s = r.session;
    if (s.title + s.state + r.asks.length != seen) {
      seen = s.title + s.state + r.asks.length;
      put(head, btn('Back', back), h('b', {class: 'grow'}, s.title), s.branch ? h('span', {class: 'dim'}, s.branch) : null,
        sessionState({...s, needs: r.asks.length}),
        s.state == 'working' ? null : btn('Remove', async () => { try { say((await api('session/remove', {id: sid})).message); back() } catch (e) {} }, 'del'));
    }
    send.disabled = s.state == 'working'; stop.hidden = s.state != 'working';
    const now = r.asks.map(q => q.id).join();
    if (now != shown) {
      shown = now;
      const reply = (q, allow) => async () => { try { await api('chat/answer', {id: sid, ask: q.id, allow}); poll() } catch (e) {} };
      put(asks, r.asks.map(q => h('div', {class: 'card'}, h('p', {class: 'warn'}, `The agent asks to use ${q.tool}`),
        h('pre', {style: 'white-space:pre-wrap'}, q.text),
        h('div', {class: 'btns'}, btn('Deny', reply(q, false)), btn('Allow', reply(q, true), 'go')))));
    }
    SESS.timer = setTimeout(poll, r.events.length == 500 ? 0 : s.state == 'working' ? 1000 : 5000);
  }
  poll();
}
