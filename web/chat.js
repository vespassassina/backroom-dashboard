// The chat panel beside every page: sessions, the message box, the context gauge and permission mode.
let chatBox = null;   // the message box, so Today and search can fill it
let openChat = null;  // reopens a conversation in the panel, so Today can
let followProject = null;  // shows a project's own conversation when its page is opened
// The conversation last shown on each project page: {project: id}.
const projectChats = () => { try { return JSON.parse(localStorage.projectChats || '{}') } catch (e) { return {} } };

Object.assign(PATHS, {lock: 'M6 11h12v10H6zM8.5 11V7.5a3.5 3.5 0 0 1 7 0V11'});

// Puts text in the chat box and opens the panel. Does not send it: you do that.
function askClaude(text) {
  panel(true);
  if (chatBox) { chatBox.value = text; chatBox.focus() }
}

// ?chat=<id> opens one session alone in its own tab; it leaves the panel's own choice as it was.
const solo = new URLSearchParams(location.search).get('chat');

function panel(open) {
  if (solo) open = true; else localStorage.panel = open ? '1' : '0';
  side.hidden = !open; tab.hidden = open;
}
tab.onclick = () => panel(true);

// The handle on the panel's left edge: drag it, or use the arrow keys. Double-click goes back to the default.
function grip() {
  const g = h('div', {class: 'grip', role: 'separator', tabindex: '0', 'aria-orientation': 'vertical', 'aria-label': 'Chat width', title: 'Drag to resize'});
  // The style sheet keeps the width inside the window when the window shrinks later.
  const set = w => { localStorage.chatWidth = Math.round(Math.max(300, Math.min(w, innerWidth * .6))); side.style.setProperty('--chat', localStorage.chatWidth + 'px') };
  g.onpointerdown = e => { e.preventDefault(); g.setPointerCapture(e.pointerId) };
  g.onpointermove = e => { if (g.hasPointerCapture(e.pointerId)) set(side.getBoundingClientRect().right - e.clientX) };
  g.onkeydown = e => { const d = {ArrowLeft: 24, ArrowRight: -24}[e.key]; if (d) { e.preventDefault(); set(side.offsetWidth + d) } };
  g.ondblclick = () => { delete localStorage.chatWidth; side.style.removeProperty('--chat') };
  if (localStorage.chatWidth) side.style.setProperty('--chat', localStorage.chatWidth + 'px');
  return g;
}

async function chatPanel() {
  const list = await api('chat/sessions');
  const id = r => r.id.split('/').pop().replace('.jsonl', '');
  // The conversation list: a button naming the open one, and under it the rest, grouped by day.
  const chats = list.map(r => ({id: id(r), title: r.title.split('\n')[0], when: r.when, auto: r.auto}));
  const current = h('button', {class: 'current', 'aria-expanded': 'false'}), listing = h('div', {class: 'chats', hidden: true});
  let automatic = false;
  const day = when => { const d = new Date(when.slice(0, 10) + 'T12:00'), now = new Date(); now.setHours(12, 0, 0, 0);
    const ago = Math.round((now - d) / 864e5);
    return ago <= 0 ? 'Today' : ago == 1 ? 'Yesterday' : ago < 7 ? 'This week' : 'Older' };
  function name() {
    const c = chats.find(x => x.id == chatId);
    put(current, h('b', {}, c ? c.title : chatId ? 'This conversation' : 'New conversation'), h('span', {}, '▾'));
  }
  const add = (id, title) => { if (!chats.some(c => c.id == id)) chats.unshift({id, title, when: new Date().toLocaleDateString('sv') + ' ' + new Date().toTimeString().slice(0, 5)}) };
  const shut = () => { listing.hidden = true; current.setAttribute('aria-expanded', 'false') };
  function browse() {
    const hidden = chats.filter(c => c.auto).length;
    const find = h('input', {placeholder: 'Filter conversations', 'aria-label': 'Filter conversations'});
    const rows = h('div', {});
    const fill = () => {
      const q = find.value.trim().toLowerCase();
      let last = '';
      put(rows, chats.filter(c => (automatic || !c.auto || c.id == chatId) && c.title.toLowerCase().includes(q)).map(c => {
        const group = day(c.when), head = group != last ? h('h3', {}, group) : null;
        last = group;
        const time = group == 'Today' || group == 'Yesterday' ? c.when.slice(11) : c.when.slice(5, 10);
        return [head, h('button', {class: c.id == chatId ? 'on' : '', onclick: () => choose(c.id, c.title)}, h('span', {}, c.title), h('small', {}, time))];
      }));
    };
    find.oninput = fill;
    put(listing, h('button', {class: 'go', onclick: () => choose('', '')}, 'New conversation'), find, rows,
      hidden ? h('button', {class: 'link', onclick: e => { e.stopPropagation(); automatic = !automatic; browse() }},
        automatic ? 'Hide automatic runs' : `Show automatic runs (${hidden})`) : null);
    fill();
    listing.hidden = false; current.setAttribute('aria-expanded', 'true');
  }
  current.onclick = () => listing.hidden ? browse() : shut();
  const modes = [['default', 'Backroom tools and ask rules'], ['acceptEdits', 'Also edit any file'], ['plan', 'Read only']];
  let mode = 'default';
  const lock = h('button', {class: 'lock', title: 'What Claude may do', 'aria-label': 'What Claude may do'}, icon('lock'));
  const log = h('div', {class: 'log'}), box = h('textarea', {rows: 1, placeholder: 'Ask or tell Claude. Enter sends.', 'aria-label': 'Message to Claude'});
  chatBox = box;
  const go = h('button', {class: 'go'}, 'Send'), halt = h('button', {class: 'del', hidden: true}, 'Stop');
  // Claude writes markdown; what the user typed and the notes stay as they are.
  const bubble = (cls, text) => h('div', {class: 'bubble ' + cls + (cls == 'assistant' ? ' md' : '')}, cls == 'assistant' ? markdown(text) : text);
  const model = () => localStorage.model || 'opus', effort = () => localStorage.effort || 'medium';
  let chatId = solo || localStorage.chat || null, seen = '', running = false, ctx = null;
  // Model, effort and context, under the message box.
  const chosen = h('button', {class: 'link', title: 'Choose model and effort'});
  const fill = h('span', {});
  const gauge = h('button', {class: 'gauge', title: 'Context: click for the breakdown'}, h('i', {}, fill));
  const pop = h('div', {class: 'pop', hidden: true});
  const cap = s => s[0].toUpperCase() + s.slice(1);
  const pretty = id => { const m = /claude-([a-z]+)-(\d+)(?:-(\d{1,2})(?!\d))?/.exec(id || ''); return m ? `${cap(m[1])} ${m[2]}${m[3] ? '.' + m[3] : ''}` : id };
  function label() {
    const running = ctx && ctx.model && ctx.model.includes(model()) ? pretty(ctx.model) : cap(model());
    chosen.textContent = `${running} · ${cap(effort())}`;
    fill.style.width = ctx ? Math.min(100, ctx.percent) + '%' : '0';
    fill.className = ctx && ctx.percent > 80 ? 'full' : '';
  }
  let wanted = 0;
  async function measure() {
    const n = ++wanted, id = chatId;
    if (!id) { ctx = null; return label() }
    let got = null;
    try { got = await api('chat/context?' + new URLSearchParams({id, mode, model: model(), effort: effort()})) } catch (e) {}
    if (n != wanted || id != chatId) return;
    ctx = got; label(); if (pop.dataset.kind == 'context' && !pop.hidden) breakdown();
  }
  const openPop = (kind, ...content) => { pop.dataset.kind = kind; put(pop, ...content.flat()); pop.hidden = false };
  function choices() {
    const group = (key, title, values) => [h('b', {}, title), h('div', {class: 'options'}, values.map(v => h('button', {class: (key == 'model' ? model() : effort()) == v ? 'on' : '',
      onclick: e => { e.stopPropagation(); localStorage[key] = v; ctx = key == 'model' ? null : ctx; label(); choices(); if (key == 'model') measure() }}, cap(v))))];
    openPop('model', group('model', 'Model', ['fable', 'opus', 'sonnet', 'haiku']), group('effort', 'Effort', ['low', 'medium', 'high', 'xhigh', 'max']),
      h('small', {class: 'dim'}, 'Used from your next message.'));
  }
  function permit() {
    openPop('mode', h('b', {}, 'What Claude may do'), h('div', {class: 'menu'}, modes.map(([v, t]) => h('button', {class: mode == v ? 'on' : '',
        onclick: e => { e.stopPropagation(); mode = v; lock.classList.toggle('on', v != 'default'); pop.hidden = true; measure() }}, t))),
      h('button', {class: 'link', onclick: () => { if (innerWidth <= 780) panel(false); show('Permissions') }}, 'Customize permissions'));
  }
  function breakdown() {
    if (!ctx) return openPop('context', h('span', {class: 'dim'}, chatId ? 'Not read yet.' : 'Shown after the first reply.'));
    const table = s => h('table', {}, h('tr', {}, s.head.map(c => h('th', {}, c))), s.rows.map(r => h('tr', {}, r.map(c => h('td', {}, c)))));
    openPop('context', h('b', {}, `${pretty(ctx.model)}: ${ctx.used} of ${ctx.max} (${ctx.percent} %)`),
      ctx.sections.map(s => /by category/i.test(s.title) ? usage(s) : h('details', {}, h('summary', {}, `${s.title} (${s.rows.length})`), table(s))));
  }
  // The whole window as one bar. Deferred tools are not loaded, so they take no room in it.
  function usage(s) {
    const colors = ['#4e79a7', '#f28e2b', '#59a14f', '#b07aa1', '#e15759', '#76b7b2', '#edc948', '#9c755f', '#ff9da7'];
    let n = 0;
    const parts = s.rows.map(([name, tokens, share]) => ({name, tokens, share, percent: parseFloat(share) || 0,
      kind: /free space/i.test(name) ? 'free' : /buffer/i.test(name) ? 'buffer' : /deferred/i.test(name) ? 'out' : 'used'}));
    parts.forEach(x => x.color = x.kind == 'used' ? colors[n++ % colors.length] : '');
    const paint = (el, x) => { if (x.color) el.style.background = x.color; return el };
    const segment = x => {
      const el = paint(h('span', {class: x.kind, title: `${x.name}: ${x.tokens} (${x.share})`}), x);
      el.style.flex = `${x.percent} 1 0`;
      return el;
    };
    const line = x => h('tr', {class: x.kind == 'out' ? 'dim' : ''},
      h('td', {}, paint(h('i', {class: 'swatch ' + x.kind}), x), x.name), h('td', {}, x.tokens), h('td', {}, x.share));
    return [h('div', {class: 'stack'}, parts.filter(x => x.kind != 'out' && x.percent > 0).map(segment)),
      h('table', {}, parts.map(line))];
  }
  const toggle = (kind, draw) => e => { e.stopPropagation(); if (!pop.hidden && pop.dataset.kind == kind) pop.hidden = true; else draw() };
  chosen.onclick = toggle('model', choices); gauge.onclick = toggle('context', breakdown); lock.onclick = toggle('mode', permit);
  side.onclick = e => { if (!pop.contains(e.target)) pop.hidden = true };
  // Claude is waiting: show exactly what it wants to run.
  const question = (id, q) => {
    const reply = allow => async e => {
      e.target.parentNode.querySelectorAll('button').forEach(b => b.disabled = true);
      try { await api('chat/answer', {id, ask: q.id, allow}) } finally { seen = ''; refresh() }
    };
    return h('div', {class: 'bubble ask'}, h('b', {}, `Claude wants to use ${q.tool}`), h('pre', {}, q.text),
      h('div', {class: 'options'}, h('button', {class: 'go', onclick: reply(true)}, 'Allow'), h('button', {onclick: reply(false)}, 'Deny')));
  };
  async function refresh() {
    if (!chatId) return;
    const asked = chatId, d = await api('chat/poll?id=' + asked);
    if (asked != chatId) return;
    go.disabled = d.busy; halt.hidden = !d.busy;
    const key = JSON.stringify(d);
    if (key != seen) {
      seen = key;
      const bottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
      put(log, ...d.rows.map(r => bubble(r.role, r.text)), ...(d.asks || []).map(q => question(asked, q)),
        ...(d.busy && !(d.asks || []).length ? [bubble('note', 'Claude is working…')] : []), ...(d.note ? [bubble('note', d.note)] : []),
        ...(d.denied || []).map(x => bubble('note', x.command || x.tool)),
        ...((d.denied || []).length ? [h('button', {onclick: () => { if (innerWidth <= 780) panel(false); show('Permissions') }}, 'Change permissions')] : []));
      if ((d.asks || []).length && side.hidden) panel(true);
      if (bottom || (d.asks || []).length) log.scrollTop = log.scrollHeight;
    }
    // A finished turn may have changed logs or services, which no file time shows.
    if (running && !d.busy) { stale = true; sync(); measure() }
    running = d.busy;
    if (!d.busy) clearInterval(poller);
  }
  const watch = () => { clearInterval(poller); poller = setInterval(refresh, 2000); refresh() };
  const keep = v => { if (!solo) localStorage.chat = v };
  const family = h('div', {class: 'subs', hidden: true});
  let kin = '';
  const choose = (id, title) => { if (id) add(id, title); chatId = id || null; open() };
  openChat = (id, title) => { panel(true); choose(id, title) };
  // Only when the panel is open and nothing is half typed: a draft must not end up in another conversation.
  followProject = async name => {
    if (solo || side.hidden || box.value.trim()) return;
    const list = await api('project/sessions?name=' + encodeURIComponent(name));
    if (PROJ.open != name || box.value.trim()) return;   // moved on, or started typing meanwhile
    const last = projectChats()[name], auto = id => chats.some(c => c.id == id && c.auto);
    const pick = list.find(c => c.id == chatId) || list.find(c => c.id == last) || list.find(c => !auto(c.id));
    if (pick && pick.id != chatId) choose(pick.id, pick.title);
    else if (pick) localStorage.projectChats = JSON.stringify({...projectChats(), [name]: pick.id});
  };
  // Subsessions of this chat, or the way back from one to its parent.
  async function relatives() {
    const asked = chatId;
    const d = asked ? await api('chat/family?id=' + asked) : {parent: '', subs: []};
    const key = asked + JSON.stringify(d);
    if (asked != chatId || key == kin) return;
    kin = key;
    const own = id => h('a', {href: '/?chat=' + id, target: '_blank', title: 'Open in its own tab', 'aria-label': 'Open in its own tab'}, '↗');
    put(family, d.parent ? h('button', {class: 'link', onclick: () => choose(d.parent, 'Parent chat')}, '‹ Parent chat') : null,
      d.subs.map(s => h('div', {class: 'sub' + (s.state == 'needs you' ? ' wants' : '')},
        h('button', {disabled: s.state == 'waiting to start', onclick: () => choose(s.id, 'Sub: ' + s.title)},
          h('b', {}, s.title), h('small', {}, s.state)), own(s.id))),
      asked && !solo ? h('div', {class: 'sub'}, own(asked), h('small', {class: 'dim'}, 'this chat in its own tab')) : null);
    family.hidden = !family.childNodes.length;
  }
  clearInterval(kinTimer); kinTimer = setInterval(() => relatives().catch(() => {}), 3000);
  const open = () => { keep(chatId || '');
    if (!solo && chatId && view == 'Projects' && PROJ.open) localStorage.projectChats = JSON.stringify({...projectChats(), [PROJ.open]: chatId});
    shut(); name(); seen = ''; running = false; go.disabled = false; halt.hidden = true;
    put(log); ctx = null; pop.hidden = true; if (chatId) watch(); else clearInterval(poller); measure(); relatives() };
  async function send() {
    const text = box.value.trim(); if (!text || go.disabled) return;
    go.disabled = true;
    try {
      const d = await api('chat/send', {text, id: chatId, mode, model: model(), effort: effort(),
        looking: view + (view == 'Files' && openPath ? ', file ' + openPath : '')});
      if (!chatId) { add(d.id, text.slice(0, 80)); chatId = d.id; keep(chatId); name() }
      box.value = ''; log.append(bubble('user', text), bubble('note', 'Claude is working…')); log.scrollTop = log.scrollHeight;
      seen = ''; running = true; watch();
    } catch (e) { go.disabled = false }
  }
  go.onclick = send; halt.onclick = () => api('chat/stop', {id: chatId});
  box.onkeydown = e => { if (e.key == 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send() } };
  if (!solo && !chats.some(c => c.id == chatId)) chatId = null;
  put(side, grip(), h('header', {}, h('b', {}, 'Chat'), h('button', {title: 'Hide chat', 'aria-label': 'Hide chat', onclick: () => panel(false)}, '›')),
    current, listing, family, log, h('div', {class: 'composer'}, box, go, halt), h('div', {class: 'meta'}, chosen, lock, gauge), pop);
  open();
}
