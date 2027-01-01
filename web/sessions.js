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
  const mode = pick('Mode', [['', 'Project\'s mode'], ['default', 'Ask me'], ['acceptEdits', 'Accept edits'], ['plan', 'Plan only']]);
  const will = h('p', {class: 'dim'});
  let usual = 'claude';
  const model = pick('Model', [['', 'Default model'], ['fable', 'Fable'], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']]);
  const own = h('input', {type: 'checkbox', checked: true});
  const tasks = h('div', {});
  tasksDraw(p, tasks, sid => { SESS.open = sid; sessionView(p, box) });
  const rows = h('div', {}), catalogue = h('details', {}), agent = pick('Agent', [['', 'Project\'s agent']]);
  // A terminal is a shell in the session's copy: no model, no mode, and the text is only its name.
  const chosen = () => {
    const shell = agent.value == 'terminal';
    model.hidden = shell || (agent.value || usual) != 'claude';
    mode.hidden = shell; text.required = false;
    text.placeholder = shell ? 'Name, if you like' : 'What should the agent do?';
  };
  api('profiles?project=' + encodeURIComponent(p.name)).then(v => {
    if (!v.effective) { will.className = 'warn'; put(will, v.problem); return }
    const e = v.effective, set = e.settings;
    usual = set.agent.value; chosen();
    put(will, `Profile ${e.profile || 'none'} · ${set.agent.value} · ${v.modes[set.mode.value]}`,
      e.machines.length ? ' · SSH: ' + e.machines.map(m => m.id).join(', ') : ' · no machines');
  }).catch(() => {});
  agent.onchange = chosen;
  agentList(catalogue, agent, chosen);
  put(box, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try {
      const r = await api('session/start', {project: p.name, text: text.value, mode: mode.value, agent: agent.value,
        model: model.hidden ? '' : model.value, own_copy: own.checked});
      SESS.open = r.id; sessionView(p, box);
    } catch (err) {}
  }}, text, will, h('div', {class: 'row'}, agent, mode, model, h('label', {}, own, ' Own copy (git worktree)')),
    h('div', {class: 'btns'}, h('button', {type: 'submit', class: 'btn go'}, 'Start session'))), rows, tasks, catalogue);
  try {
    const list = (await api('sessions?project=' + encodeURIComponent(p.name))).sessions;
    put(rows, list.map(s => h('div', {class: 'row'},
      h('button', {class: 'link grow', onclick: () => { SESS.open = s.id; sessionView(p, box) }}, s.title), sessionState(s))));
  } catch (e) {}
}

// Tasks: what the session service does alone, stage by stage.
async function tasksDraw(p, box, open) {
  clearTimeout(box.timer);
  let v;
  try { v = await api('tasks?project=' + encodeURIComponent(p.name)) } catch (e) { return }
  const redraw = () => tasksDraw(p, box, open);
  const act = (path, id) => async () => { try { say((await api(path, {id})).message); redraw() } catch (e) {} };
  put(box, h('h3', {}, 'Tasks'),
    h('p', {class: 'dim'}, `Plan, build, test, review, then: ${v.reaches[v.reach].toLowerCase()}. Set how far under Profile.`),
    v.tasks.map(t => {
      const r = t.run, running = r?.state == 'running';
      return h('div', {class: 'card'},
        h('div', {class: 'row'}, h('b', {class: 'grow'}, t.name), h('small', {class: 'dim'}, t.trigger + (t.at ? ' ' + t.at : '')),
          r ? pill(running ? r.stage : r.state, r.state == 'failed' ? 'warn' : 'ok') : null),
        r?.note ? h('p', {class: r.state == 'failed' ? 'warn' : 'dim'}, r.note) : null,
        h('div', {class: 'btns'},
          r?.session ? btn('Open', () => open(r.session)) : null,
          running ? btn('Stop', act('task/cancel', r.id)) : btn('Run now', act('task/run', t.id)),
          running ? null : btn('Delete', () => confirm(`Delete the task ${t.name}?`) && act('task/delete', t.id)(), 'del')));
    }),
    h('div', {class: 'btns'}, btn('New task', () => taskForm(p, redraw))));
  // Only while one runs, and only while the list is on the screen.
  if (v.tasks.some(t => t.run?.state == 'running')) box.timer = setTimeout(() => box.isConnected && redraw(), 3000);
}

function taskForm(p, after) {
  const pick = (label, values) => h('select', {'aria-label': label}, values.map(([value, t]) => h('option', {value}, t)));
  const name = h('input', {placeholder: 'Name', 'aria-label': 'Name'});
  const prompt = h('textarea', {rows: 5, placeholder: 'The spec: what to do, and when it is done', 'aria-label': 'Spec'});
  const trigger = pick('When', [['manual', 'When I press Run'], ['once', 'Once, at a time'], ['daily', 'Every day'],
    ['webhook', 'On a webhook'], ['issue', 'On a GitHub issue labelled backroom']]);
  const at = h('input', {'aria-label': 'Time', hidden: true});
  trigger.onchange = () => {
    at.hidden = !['once', 'daily'].includes(trigger.value);
    at.placeholder = trigger.value == 'once' ? '2027-01-31 07:30' : '07:30';
  };
  const model = pick('Model', [['', 'Default model'], ['fable', 'Fable'], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']]);
  const minutes = h('input', {type: 'number', min: 1, max: 720, value: 60, 'aria-label': 'Time limit in minutes'});
  const tell = h('input', {type: 'checkbox', checked: true});
  const d = sheet('New task', h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try {
      const r = await api('task/save', {project: p.name, name: name.value, prompt: prompt.value, trigger: trigger.value,
        at: at.value, model: model.value, minutes: Number(minutes.value), tell: tell.checked});
      d.close(); after(); say(r.message);
      if (r.token) sheet('Webhook of this task', h('div', {}, h('p', {}, 'Shown once. Home network only. What you send is given to the agent as information.'),
        h('pre', {style: 'white-space:pre-wrap;word-break:break-all'},
          `curl -X POST -H "Authorization: Bearer ${r.token}" --data "text" ${location.origin}/api/hook/${r.id}`)));
    } catch (x) {}
  }}, name, prompt, trigger, at, h('p', {class: 'dim'}, 'Without a model, a run nobody pressed uses Haiku.'), model,
    h('label', {}, 'Time limit, minutes ', minutes), h('label', {}, tell, ' Tell my phone when it ends'),
    h('p', {class: 'dim'}, 'It works in the project\'s mode. In Ask me it waits for you to allow each step.'),
    h('div', {class: 'btns'}, h('button', {type: 'submit', class: 'btn go'}, 'Save'))));
}

// The catalogue: which agents are installed and signed in. Fills the start form's choice with the installed ones.
async function agentList(box, choice, chosen) {
  let list;
  try { list = (await api('agents')).agents } catch (e) { return }
  put(choice, h('option', {value: ''}, 'Project\'s agent'), list.filter(a => a.installed).map(a => h('option', {value: a.id}, a.name)),
    h('option', {value: 'terminal'}, 'Terminal (any tool)'));
  chosen();
  const install = a => async () => {
    if (!confirm(`Run this on the server?\n\n${a.install}`)) return;
    say(`Installing ${a.name}. This can take a minute.`);
    try { say((await api('agents/install', {id: a.id})).message); agentList(box, choice, chosen) } catch (e) {}
  };
  put(box, h('summary', {}, 'Agents'), list.map(a => h('div', {class: 'card'},
    h('div', {class: 'row'}, h('b', {class: 'grow'}, a.name), h('span', {class: 'dim'}, a.version),
      a.installed ? pill(a.signed_in ? 'signed in' : a.signed_in === false ? 'not signed in' : 'sign-in unknown', a.signed_in ? 'ok' : 'warn') : pill('not installed', 'warn'),
      btn(a.installed ? 'Update' : 'Install', install(a))),
    a.installed && !a.signed_in ? h('p', {class: 'dim'}, 'To sign in, run this in the Terminal: ', h('code', {}, a.sign_in)) : null)));
}

async function sessionView(p, box) {
  const sid = SESS.open, log = h('div', {}), held = h('div', {}), asks = h('div', {}), state = h('span', {}), head = h('div', {class: 'row'});
  const text = h('textarea', {rows: 2, placeholder: 'Next message', 'aria-label': 'Next message'});
  const send = h('button', {type: 'submit', class: 'btn go'}, 'Send');
  const stop = btn('Stop', async () => { try { await api('session/stop', {id: sid}); poll() } catch (e) {} });
  const back = () => { clearTimeout(SESS.timer); SESS.open = ''; sessionList(p, box) };
  const runs = h('div', {class: 'btns'});
  api('profiles?project=' + encodeURIComponent(p.name)).then(v => put(runs, Object.keys(v.scripts).map(name =>
    btn('Run ' + name, async () => { try { await api('session/script', {id: sid, name}); poll() } catch (x) {} })))).catch(() => {});
  put(box, head, log, held, asks, runs, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try { await api('session/send', {id: sid, text: text.value}); text.value = ''; poll() } catch (err) {}
  }}, text, h('div', {class: 'btns'}, send, stop)));

  // What one turn changed: read when opened, and undone from there.
  const changes = e => {
    const undone = e.text.endsWith(' undo'), text = h('pre', {style: 'white-space:pre-wrap'}, 'Reading…');
    const el = h('details', {ontoggle: async () => {
      if (!el.open) return;
      try { put(text, (await api(`session/diff?id=${sid}&seq=${e.seq}`)).diff) } catch (x) { put(text, x.message) }
    }}, h('summary', {}, undone ? 'Files put back' : 'Changes in this turn'), text,
      btn(undone ? 'Redo' : 'Undo this turn and later', async () => {
        if (!confirm('Put the files back as they were before this? Changes made after it go too. You can redo.')) return;
        try { say((await api('session/undo', {id: sid, seq: e.seq})).message); poll() } catch (x) {}
      }));
    return el;
  };
  const line = e => e.type == 'checkpoint' ? changes(e)
    : e.type == 'user' ? h('div', {class: 'card'}, h('b', {}, 'You'), h('p', {style: 'white-space:pre-wrap'}, e.text))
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
    if (s.agent == 'terminal') {
      const remove = btn('Remove', async () => {
        if (!confirm('Remove this session? Whatever runs in its terminal is closed.')) return;
        try { say((await api('session/remove', {id: sid})).message); back() } catch (e) {}
      }, 'del');
      put(box, h('div', {class: 'row'}, btn('Back', back), h('b', {class: 'grow'}, s.title), s.branch ? h('span', {class: 'dim'}, s.branch) : null, remove),
        h('p', {class: 'dim'}, 'A shell in ' + s.cwd + ' with the machines and secrets of the profile. Start any tool in it. Home network only.'),
        h('div', {class: 'btns'}, btn('Open terminal', () => openShell('session:' + sid, s.title), 'go')));
      return;
    }
    if (s.title + s.state + r.asks.length != seen) {
      seen = s.title + s.state + r.asks.length;
      put(head, btn('Back', back), h('b', {class: 'grow'}, s.title), s.branch ? h('span', {class: 'dim'}, s.branch) : null,
        sessionState({...s, needs: r.asks.length}),
        s.state == 'working' ? null : btn('Remove', async () => { try { say((await api('session/remove', {id: sid})).message); back() } catch (e) {} }, 'del'));
    }
    const busy = s.state == 'working' || s.state == 'queued';
    send.disabled = busy; stop.hidden = !busy;
    put(held, s.state == 'queued' ? h('div', {class: 'card'}, h('p', {class: 'dim'}, 'Waiting for a free place. It starts by itself.'),
      h('pre', {style: 'white-space:pre-wrap'}, JSON.parse(s.queued || '{}').text || '')) : null);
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

// What sessions of this project get: the profile (one click to switch), the project's own settings, and the profiles.
function profileTab(p) {
  const box = h('div', {}, h('p', {class: 'dim'}, 'Reading…'));
  profileDraw(p, box);
  return box;
}

async function profileDraw(p, box) {
  let v;
  try { v = await api('profiles?project=' + encodeURIComponent(p.name)) } catch (e) { put(box, h('p', {class: 'warn'}, e.message)); return }
  const names = Object.keys(v.profiles).sort(), own = v.project;
  const redraw = () => profileDraw(p, box);
  const save = async change => {
    try { say((await api('project/profile', {project: p.name, ...own, ...change})).message) } catch (e) {}
    redraw();
  };
  const choose = (key, label, values) => {
    const el = h('select', {'aria-label': label, onchange: () => save({[key]: el.value})},
      values.map(([value, text]) => h('option', {value}, text)));
    el.value = own[key] || '';
    return h('label', {}, label, ' ', el);
  };
  const e = v.effective;
  put(box,
    v.problem ? h('p', {class: 'warn'}, v.problem) : null,
    h('h3', {}, 'Profile'),
    h('div', {class: 'btns'}, ['', ...names].map(n => btn(n || 'None', () => save({profile: n}), (own.profile || '') == n ? 'go' : ''))),
    h('div', {class: 'row'},
      choose('agent', 'Agent', [['', 'Not set'], ['claude', 'Claude Code'], ['codex', 'Codex'], ['pi', 'Pi']]),
      choose('mode', 'Mode', [['', 'Not set'], ...Object.entries(v.modes)]),
      choose('model', 'Model', [['', 'Not set'], ['fable', 'Fable'], ['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']]),
      choose('effort', 'Effort', [['', 'Not set'], ...['low', 'medium', 'high', 'xhigh', 'max'].map(x => [x, x])])),
    e ? [h('h3', {}, 'A new session gets'),
      Object.entries(e.settings).map(([k, s]) => h('div', {class: 'row'}, h('b', {}, label(k)),
        h('span', {class: 'grow'}, k == 'mode' ? v.modes[s.value] : s.value || 'the agent\'s own'), h('small', {class: 'dim'}, 'from ' + s.from))),
      e.machines.length ? e.machines.map(m => h('div', {class: 'row'}, h('b', {}, m.id), h('span', {class: 'grow'}, m.use),
        h('small', {class: 'dim'}, `${m.user}@${m.address}${m.key ? ' · ' + m.key : ''}`)))
        : h('p', {class: 'dim'}, 'No machines.'),
      Object.entries(e.secrets).map(([n, path]) => h('div', {class: 'row'}, h('b', {}, n), h('small', {class: 'dim'}, 'secret from ' + path))),
      e.mcp.length ? h('div', {class: 'row'}, h('b', {}, 'MCP'), h('span', {class: 'grow'}, e.mcp.join(', '))) : null] : null,
    scriptsForm(p, v, redraw),
    h('h3', {}, 'Profiles'), h('p', {class: 'dim'}, 'Shared by all projects, kept in ~/backroom-master/profiles.json.'),
    names.map(n => h('div', {class: 'row'}, h('b', {class: 'grow'}, n),
      h('small', {class: 'dim'}, Object.keys(v.profiles[n].machines || {}).join(', ') || 'no machines'),
      btn('Edit', () => profileForm(v, n, redraw)))),
    h('div', {class: 'btns'}, btn('New profile', () => profileForm(v, '', redraw))));
}

function scriptsForm(p, v, after) {
  const text = h('textarea', {rows: 3, placeholder: 'One per line: test = python3 -m unittest', 'aria-label': 'Scripts', autocapitalize: 'none'});
  text.value = Object.entries(v.scripts).map(([n, c]) => `${n} = ${c}`).join('\n');
  const parse = () => Object.fromEntries(text.value.split('\n').map(l => l.trim()).filter(Boolean)
    .map(l => { const i = l.indexOf('='); return i < 0 ? [l, ''] : [l.slice(0, i).trim(), l.slice(i + 1).trim()] }));
  const first = h('input', {placeholder: 'Name of the script a new copy runs first (optional)', 'aria-label': 'Setup script', value: v.setup});
  const reach = h('select', {'aria-label': 'How far a task may go'}, [['branch', 'Tasks stop at a committed branch'],
    ['pr', 'Tasks open a pull request'], ['merge', 'Tasks merge (needs a test script)'],
    ['deploy', 'Tasks merge and deploy (needs test and deploy scripts)']].map(([value, t]) => h('option', {value}, t)));
  reach.value = v.reach;
  return h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try { say((await api('project/scripts', {project: p.name, scripts: parse(), setup: first.value.trim(), reach: reach.value})).message); after() } catch (x) {}
  }}, h('h3', {}, 'Scripts'), h('p', {class: 'dim'}, 'Commands for this project, run from a session in its folder. Tasks use test, deploy and rollback.'), text, first, reach,
    h('div', {class: 'btns'}, h('button', {type: 'submit', class: 'btn'}, 'Save scripts')));
}

function profileForm(v, name, after) {
  const was = v.profiles[name] || {machines: {}};
  const called = h('input', {placeholder: 'Name, for example build', 'aria-label': 'Name', value: name, disabled: !!name});
  const mode = h('select', {'aria-label': 'Mode'}, [['', 'Mode not set'], ...Object.entries(v.modes)].map(([value, t]) => h('option', {value}, t)));
  mode.value = was.mode || '';
  const rows = v.machines.map(m => {
    const had = (was.machines || {})[m.id];
    return {id: m.id, name: m.name, on: h('input', {type: 'checkbox', checked: !!had}),
      use: h('input', {placeholder: 'What it is for: GPU, build, deploy, test', 'aria-label': `What ${m.name} is for`, value: had?.use || ''}),
      key: h('input', {placeholder: 'Key file (empty: the usual one)', 'aria-label': `Key for ${m.name}`, value: had?.key || '', autocapitalize: 'none'})};
  });
  const secrets = h('textarea', {rows: 2, placeholder: 'Secrets, one per line: NAME=~/path/to/file', 'aria-label': 'Secrets', autocapitalize: 'none'});
  secrets.value = Object.entries(was.secrets || {}).map(([n, path]) => `${n}=${path}`).join('\n');
  const servers = v.mcp.map(n => ({n, on: h('input', {type: 'checkbox', checked: (was.mcp || []).includes(n)})}));
  const pairs = () => Object.fromEntries(secrets.value.split('\n').map(l => l.trim()).filter(Boolean)
    .map(l => { const i = l.indexOf('='); return i < 0 ? [l, ''] : [l.slice(0, i).trim(), l.slice(i + 1).trim()] }));
  const send = async (path, body) => {
    try { say((await api(path, body)).message); d.close(); after() } catch (e) {}
  };
  const d = sheet(name ? `Profile ${name}` : 'New profile', h('form', {class: 'keyform', onsubmit: e => {
    e.preventDefault();
    send('profile/save', {name: called.value.trim(), mode: mode.value,
      machines: Object.fromEntries(rows.filter(r => r.on.checked).map(r => [r.id, {use: r.use.value, key: r.key.value}])),
      secrets: pairs(), mcp: servers.filter(s => s.on.checked).map(s => s.n)});
  }}, called, mode,
    rows.length ? rows.map(r => h('div', {}, h('label', {}, r.on, ' ' + r.name), r.use, r.key)) : h('p', {class: 'dim'}, 'No SSH machines yet: add them under Lab, Machines.'), secrets,
    servers.length ? servers.map(s => h('label', {}, s.on, ' MCP: ' + s.n)) : h('p', {class: 'dim'}, 'MCP servers for a profile go in ~/backroom-master/mcp.json.'),
    h('div', {class: 'btns'}, name ? btn('Delete', () => confirm(`Delete the profile ${name}?`) && send('profile/delete', {name}), 'del') : null,
      h('button', {type: 'submit', class: 'btn go'}, 'Save'))));
}
