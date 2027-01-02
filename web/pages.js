// The Lab, Automations and Settings pages. Each view returns the nodes shown under the page title.

// Slow parts of a page fill in after it is up. draw gets the data and a function that redraws.
function later(path, draw) {
  const box = h('div', {}, h('span', {class: 'dim'}, 'Checking…'));
  const load = async () => {
    try { put(box, ...[draw(await api(path), load)].flat()) }
    catch (e) { put(box, h('span', {class: 'bad'}, 'Could not be read.')) }
  };
  load(); return box;
}
const meterBar = p => h('div', {class: 'meter'}, h('span', {class: p > 85 ? 'full' : '', style: {width: p + '%'}}));
const card = (t, v, ...more) => h('div', {class: 'card'}, h('small', {}, t), h('div', {}, v), ...more);

// What a service is for, shown before it is stopped.
const EFFECT = {'claude-remote': 'Claude sessions from your phone and other devices stop, maybe the one you are using.',
  cron: 'No scheduled job runs while it is stopped.', ssh: 'Nobody can sign in to this box over SSH.'};

views['Box services'] = async () => {
  const d = await api('overview');
  const control = async (u, action, e) => {
    if ((action == 'stop' || action == 'disable') && !confirm(`${action == 'stop' ? 'Stop' : 'Turn off autostart for'} ${u.name}?\n\n${EFFECT[u.name] || ''}${action == 'disable' ? ' This applies from the next restart of the box.' : ''}`)) return;
    e.target.disabled = true;
    try { await api('service', {name: u.name, action}); say({start: 'Started', stop: 'Stopped', enable: 'Autostart on', disable: 'Autostart off'}[action] + ': ' + u.name) } catch (x) {}
    if (view == 'Box services') show('Box services');
  };
  const seg = u => u.fixed ? h('span', {class: 'dim'}, u.autostart ? 'On' : 'Off') :
    h('div', {class: 'seg'}, [[true, 'On'], [false, 'Off']].map(([v, t]) =>
      h('button', {type: 'button', class: u.autostart == v ? 'on' : '', onclick: e => { if (u.autostart != v) control(u, v ? 'enable' : 'disable', e) }}, t)));
  const rows = d.units.map(u => {
    const on = u.state == 'active';
    return h('tr', {}, h('td', {}, h('b', {}, u.name), h('small', {}, u.about)),
      h('td', {class: on ? 'ok' : u.state == 'failed' ? 'bad' : 'dim'}, on ? 'running' : u.state == 'inactive' ? 'stopped' : u.state),
      h('td', {}, seg(u)),
      h('td', {}, h('div', {class: 'acts'}, u.fixed ? h('span', {class: 'dim'}, u.fixed) :
        h('button', {type: 'button', class: on ? 'del' : '', onclick: e => control(u, on ? 'stop' : 'start', e)}, on ? 'Stop' : 'Start'))));
  });
  const disk = d.disk_percent > 85 ? h('p', {class: 'bad'}, `Disk is ${d.disk_percent} % full`) : null;
  return [h('div', {class: 'cards'}, card('Disk', d.disk, meterBar(d.disk_percent), disk), card('Memory', d.memory), card('Uptime', d.uptime_h + ' h')),
    h('h3', {}, 'Services'),
    h('div', {class: 'scroll'}, h('table', {class: 'mid'}, h('tr', {}, ['Service', 'State', 'Autostart', ''].map(t => h('th', {}, t))), rows))];
};

views.Storage = async () => {
  const worktrees = later('worktrees', list => list.length ? h('table', {}, h('tr', {},
      ['Repository', 'Branch', 'Folder', 'Changes', 'Last commit'].map(t => h('th', {}, t))),
    list.map(w => h('tr', {}, h('td', {}, w.repo), h('td', {}, w.branch), h('td', {}, w.path.replace(/^\/home\/[^/]+/, '~')),
      h('td', {class: w.changes === 0 ? 'ok' : 'bad'}, w.changes === null ? 'folder missing' : w.changes ? `${w.changes} uncommitted` : 'clean'),
      h('td', {}, w.last))))
    : h('p', {class: 'empty'}, 'No worktrees.'));
  const storage = later('storage', (list, load) => {
    const chosen = () => list.filter(x => x.bytes && cleaning.has(x.id));
    const go = h('button', {class: 'del', type: 'button'});
    const mark = () => { const c = chosen(); go.disabled = !c.length; go.textContent = c.length ? `Delete ${gb(c.reduce((a, x) => a + x.bytes, 0))}` : 'Delete selected' };
    go.onclick = async () => {
      const c = chosen();
      if (!confirm(`Delete for good?\n\n${c.map(x => `${x.label}: ${gb(x.bytes)}. ${x.cost}`).join('\n')}`)) return;
      go.disabled = true; go.textContent = 'Deleting…';
      try { const r = await api('storage/clean', {ids: c.map(x => x.id)}); cleaning.clear(); say(`${gb(r.freed)} freed.`) }
      finally { load() }
    };
    mark();
    return [h('table', {}, list.map(x => h('tr', {}, h('td', {}, h('label', {class: 'tick'}, h('input', {type: 'checkbox', disabled: !x.bytes, checked: x.bytes > 0 && cleaning.has(x.id),
        onchange: e => { e.target.checked ? cleaning.add(x.id) : cleaning.delete(x.id); mark() }}), ' ', x.label)),
      h('td', {class: x.bytes ? '' : 'dim'}, x.bytes ? gb(x.bytes) : 'empty'), h('td', {class: 'dim'}, x.cost)))), h('div', {class: 'foot pad'}, go)];
  });
  return [h('h3', {}, 'Worktrees'), worktrees, h('h3', {}, 'Free up space'), storage];
};

let machineTimer;
views.Machines = async () => {
  const root = h('div', {class: 'machines'});
  const gb = b => (b / 2 ** 30).toFixed(b > 100 * 2 ** 30 ? 0 : 1);
  const bar = (label, pct, text) => h('div', {class: 'meter'}, h('span', {style: {width: Math.min(100, pct) + '%'}}), h('em', {}, `${label} ${text}`));
  const size = (label, x) => x && x.total ? bar(label, x.used / x.total * 100, `${gb(x.used)} of ${gb(x.total)} GB`) : null;
  const up = s => s >= 86400 ? `${Math.floor(s / 86400)} d` : s >= 3600 ? `${Math.floor(s / 3600)} h` : `${Math.floor(s / 60)} min`;
  let shells = new Set();
  const card = (m, actions) => h('section', {class: 'node'},
    h('div', {class: 'nh'}, dot(m.state), h('b', {}, m.name), h('small', {}, `${m.note} · ${m.ip}`)),
    h('p', {class: m.state == 'bad' ? 'bad' : 'dim'}, m.error || (m.state == 'off' ? 'Off' : m.port ? `Answers on port ${m.port}` : `Up ${up(m.uptime_s)}` + (m.temp ? `, CPU ${m.temp} °C` : ''))),
    m.hw?.length ? h('dl', {class: 'hw'}, m.hw.map(x => [h('dt', {}, x.label), h('dd', {}, x.value)])) : null,
    m.cpu_pct == null ? null : bar('CPU', m.cpu_pct, `${m.cpu_pct} %`), size('Memory', m.mem), m.mem_pct == null ? null : bar('Memory', m.mem_pct, `${m.mem_pct} %`),
    m.gpu ? [bar('GPU', m.gpu.pct, `${m.gpu.pct} %, ${m.gpu.temp} °C`), size('GPU memory', m.gpu)] : null,
    (m.disks || []).map(d => size(`Disk ${d.name}`, d)),
    m.models ? h('p', {}, m.models.length ? 'Models loaded: ' + m.models.join(', ') : 'No model loaded.') : null,
    m.top?.length ? h('details', {}, h('summary', {}, 'Largest processes'), m.top.map(p => h('div', {class: 'dim'}, `${p.name}: ${gb(p.mem)} GB`))) : null,
    actions.length || shells.has(m.id) ? h('div', {class: 'ops'}, shells.has(m.id) ? btn('Shell', () => openShell(m.id)) : null,
      actions.length ? btn('Operations', () => operations(m.name, actions)) : null) : null);
  // The menu closes on a pick, so the action's own popup is the only one open.
  const operations = (name, actions) => {
    const d = sheet(`${name} operations`, h('div', {class: 'keys opsmenu'}, actions.map(a => { const b = keyBtn(a); b.addEventListener('click', () => d.close()); return b })));
  };
  async function draw() {
    const [d, cat, ids] = await Promise.all([api('machines'), api('actions'), shellIds()]);
    shells = ids;
    const open = new Set([...root.querySelectorAll('details[open]')].map(x => x.dataset.id));
    put(root, d.machines.map(m => {
      const c = card(m, cat.actions.filter(a => a.machine == m.id)), det = c.querySelector('details');
      if (det) { det.dataset.id = m.id; det.open = open.has(m.id) }
      return c;
    }));
  }
  const own = () => { if (view != 'Machines') return clearInterval(machineTimer); if (!document.querySelector('dialog[open]')) draw().catch(() => {}) };
  clearInterval(machineTimer); machineTimer = setInterval(own, 30000);
  await draw();
  return [root];
};


views['Scheduled jobs'] = async () => {
  const d = await api('jobs');
  const root = h('div', {}), short = p => p.replace(d.home, '~'), label = (t, ...k) => h('label', {}, t, ...k);
  const names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];   // cron: Monday 1, Sunday 0
  const again = () => { dirty = false; return show('Scheduled jobs') };
  const act = async (path, line) => { try { await api(path, {line, version: d.version}) } finally { await again() } };

  const view = layoutSwitch('jobs.layout', () => list());
  const what = j => j.kind == 'claude' ? `Claude (${j.model}): ${j.prompt}` : h('code', {}, short(j.command));
  const next = j => j.enabled ? j.next[0] || 'at start' : h('span', {class: 'dim'}, 'paused');
  const last = j => [j.last || h('span', {class: 'dim'}, 'not in 8 days'), j.output == 'log' && j.log.endsWith('.log') ? h('small', {}, h('button', {class: 'link', onclick: () => {
    logSource = j.log.replace(d.home + '/', '').replace('~/', ''); show('Logs') }}, 'Open log')) : null];
  const acts = j => h('div', {class: 'acts'},
    h('button', {onclick: () => act('jobs/toggle', j.line)}, j.enabled ? 'Pause' : 'Resume'),
    h('button', {disabled: j.locked, title: j.locked ? 'Holds a secret: edit it in a terminal' : '', onclick: () => wizard(j)}, 'Edit'),
    h('button', {class: 'del', onclick: () => { if (confirm(`Delete the job "${j.name}"?\n\nThe script and its log stay. The old crontab is kept in ~/.config/backroom/backups.`)) act('jobs/delete', j.line) }}, 'Delete'));
  const card = j => h('section', {class: 'acard' + (j.enabled ? '' : ' off')}, h('b', {}, j.name), h('small', {class: 'what'}, what(j)),
    h('dl', {}, h('dt', {}, 'When'), h('dd', {}, j.when), h('dt', {}, 'Next'), h('dd', {}, next(j)), h('dt', {}, 'Last'), h('dd', {}, last(j))), acts(j));
  const table = () => h('div', {class: 'scroll'}, h('table', {class: 'mid'}, h('tr', {}, ['Job', 'When', 'Next run', 'Last start', ''].map(t => h('th', {}, t))),
    d.jobs.map(j => h('tr', {}, h('td', {}, h('b', {}, j.name), h('small', {}, what(j))), h('td', {}, j.when, h('small', {}, j.expr)),
      h('td', {}, next(j)), h('td', {}, last(j)), h('td', {}, acts(j))))));

  function list() {
    put(root, h('div', {class: 'row'}, h('span', {class: 'grow dim'}, 'Runs as the Backroom user, times are local.'), view.box, h('button', {class: 'go', onclick: () => wizard()}, 'New job')),
      !d.jobs.length ? h('div', {class: 'card'}, 'No jobs yet.') : view.cards() ? h('div', {class: 'agrid'}, d.jobs.map(card)) : table());
  }

  // The simple schedules the wizard has fields for; anything else is edited as a cron line.
  function simple(expr) {
    const p = expr.split(' '), two = n => String(n).padStart(2, '0'), w = {how: 'daily', every: 10, minute: 0, time: '08:00', days: ['1'], day: 1, expr};
    if (expr == '@reboot') return {...w, how: 'start'};
    const num = s => /^\d+$/.test(s), t = num(p[0]) && num(p[1] || '') ? `${two(p[1])}:${two(p[0])}` : null;
    if (p.length == 5 && p[3] == '*') {
      const m = /^\*\/(\d+)$/.exec(p[0]);
      if (m && [5, 10, 15, 20, 30].includes(+m[1]) && p[1] == '*' && p[2] == '*' && p[4] == '*') return {...w, how: 'minutes', every: +m[1]};
      if (num(p[0]) && p[1] == '*' && p[2] == '*' && p[4] == '*') return {...w, how: 'hourly', minute: +p[0]};
      if (t && p[2] == '*' && p[4] == '*') return {...w, time: t};
      if (t && p[2] == '*' && p[4] == '1-5') return {...w, how: 'weekly', time: t, days: ['1', '2', '3', '4', '5']};
      if (t && p[2] == '*' && /^[0-6](,[0-6])*$/.test(p[4])) return {...w, how: 'weekly', time: t, days: p[4].split(',')};
      if (t && num(p[2]) && p[4] == '*') return {...w, how: 'monthly', time: t, day: +p[2]};
    }
    return {...w, how: 'custom'};
  }
  function cron(w) {
    const [hh, mm] = (w.time || '0:0').split(':').map(Number);
    return {minutes: `*/${w.every} * * * *`, hourly: `${w.minute} * * * *`, daily: `${mm} ${hh} * * *`, weekly: `${mm} ${hh} * * ${[...w.days].sort().join(',')}`,
      monthly: `${mm} ${hh} ${w.day} * *`, start: '@reboot', custom: w.expr}[w.how];
  }

  // old is the job being edited; prefill starts a new job from somewhere else (an action's "Run on a schedule").
  function wizard(old, prefill) {
    dirty = true;   // holds page refreshes until saved or cancelled
    const defaults = {name: '', kind: 'command', command: '', prompt: '', model: 'haiku', folder: d.home, output: 'log', log: '', enabled: true};
    const j = old ? {...old} : {...defaults, ...(prefill || {})};
    if (!j.folder) j.folder = d.home;
    const w = old ? simple(old.expr) : simple('0 8 * * *');
    let step = 0, preview = {};
    const steps = ['What to run', 'When', 'Name and output', 'Check'];
    const input = (o, k, props) => h('input', {value: o[k], oninput: e => { o[k] = e.target.value }, ...props});
    const select = (o, k, opts, then) => { const s = h('select', {}, opts.map(([v, t]) => h('option', {value: v}, t))); s.value = o[k]; s.onchange = () => { o[k] = s.value; then && then() }; return s };
    const seg = (o, k, opts) => h('div', {class: 'seg'}, opts.map(([v, t]) => h('button', {type: 'button', class: o[k] == v ? 'on' : '', onclick: () => { o[k] = v; draw() }}, t)));
    const check = async () => { preview = w.how == 'weekly' && !w.days.length ? {problem: 'Choose at least one day.'} : await api('jobs/preview?expr=' + encodeURIComponent(cron(w))) };

    const what = () => {
      const kind = seg(j, 'kind', [['command', 'Script or command'], ['claude', 'Claude prompt']]);
      if (j.kind == 'claude') return [kind,
        label('What should Claude do?', h('textarea', {rows: 5, value: j.prompt, oninput: e => { j.prompt = e.target.value }})),
        label('Work in folder', select(j, 'folder', [...new Set([...d.folders, j.folder])].map(f => [f, short(f)]))),
        label('Model', select(j, 'model', [['haiku', 'Haiku (cheapest, for unattended runs)'], ['sonnet', 'Sonnet'], ['opus', 'Opus']])),
        h('small', {class: 'dim'}, 'Nobody is there to answer, so anything your Permissions page does not allow is refused. Line breaks become spaces.')];
      const cmd = input(j, 'command', {placeholder: 'Command on one line'});
      const s = h('select', {}, h('option', {value: ''}, 'Choose a script, or type a command below'), d.scripts.map(x => h('option', {value: x.command}, x.name)));
      s.value = d.scripts.some(x => x.command == j.command) ? j.command : ''; s.onchange = () => { if (s.value) j.command = cmd.value = s.value };
      return [kind, label(`Script in ~/${d.notes}`, s), label('Command', cmd)];
    };

    const whenStep = () => {
      const out = h('div', {class: 'dim'}), tell = async () => {
        await check();
        out.className = preview.problem ? 'bad' : 'dim';
        out.textContent = preview.problem || (preview.next.length ? `${preview.when}. Next: ${preview.next.join(', ')}` : preview.when);
      };
      const live = (k, props) => input(w, k, {...props, oninput: e => { w[k] = e.target.value; tell().catch(() => {}) }});
      const time = () => label('At', live('time', {type: 'time'}));
      const more = {
        minutes: () => [label('Every', select(w, 'every', [5, 10, 15, 20, 30].map(n => [n, n + ' minutes']), tell))],
        hourly: () => [label('At minute', live('minute', {type: 'number', min: 0, max: 59}))],
        daily: () => [time()],
        weekly: () => [h('div', {class: 'options'}, names.map((n, i) => { const v = String((i + 1) % 7); return h('label', {class: 'day'},
          h('input', {type: 'checkbox', checked: w.days.includes(v), onchange: e => { w.days = e.target.checked ? [...w.days, v] : w.days.filter(x => x != v); tell() }}), n) })), time()],
        monthly: () => [label('Day of the month', live('day', {type: 'number', min: 1, max: 31})), time(), h('small', {class: 'dim'}, 'Months without that day are skipped.')],
        start: () => [],
        custom: () => [label('Cron line: minute hour day month weekday', live('expr', {placeholder: '0 7,12 * * *', spellcheck: false}))],
      }[w.how]();
      tell().catch(() => {});
      return [label('Repeat', select(w, 'how', [['minutes', 'Every few minutes'], ['hourly', 'Every hour'], ['daily', 'Every day'], ['weekly', 'On chosen days of the week'],
        ['monthly', 'Every month'], ['start', 'When this box starts'], ['custom', 'Custom']], () => { if (w.how == 'custom' && !w.expr) w.expr = '0 8 * * *'; draw() })), ...more, out];
    };

    const name = () => [label('Name', input(j, 'name', {maxLength: 80, placeholder: 'For example: Morning backup check'})),
      label('Output', select(j, 'output', [['log', 'Write it to a log file'], ['discard', 'Throw it away'], ['none', 'Leave it to cron (the command handles it)']], draw)),
      ...(j.output == 'log' ? [label(`Log file (empty: ~/${d.notes}/<name>.log)`, input(j, 'log', {placeholder: `~/${d.notes}/my-job.log`, spellcheck: false}))] : [])];

    const review = () => { const row = (t, v) => [h('dt', {}, t), h('dd', {}, v)];
      return [h('dl', {}, row('Name', j.name), row(j.kind == 'claude' ? `Claude, ${j.model}` : 'Runs', j.kind == 'claude' ? j.prompt : h('code', {}, j.command)),
        j.kind == 'claude' ? row('Folder', short(j.folder)) : [], row('When', preview.when), row('Next runs', preview.next.join(', ') || 'at the next start'),
        row('Output', j.output == 'log' ? j.log || `~/${d.notes}/<name>.log` : j.output == 'discard' ? 'thrown away' : 'left to cron'), j.enabled ? [] : row('State', 'paused'))]; };

    // Each step says what is missing before it lets go.
    const missing = async () => {
      if (step == 0) return j.kind == 'claude' ? (j.prompt.trim() ? '' : 'Write what Claude should do.') : j.command.trim() ? '' : 'Choose a script or type a command.';
      if (step == 1) { await check(); return preview.problem || '' }
      return step == 2 && !j.name.trim() ? 'Give the job a name.' : '';
    };
    const next = async () => { const m = await missing(); if (m) return say(m); step++; draw() };
    const save = async e => {
      e.target.disabled = true;
      try { await api('jobs/save', {job: {...j, expr: cron(w)}, line: old ? old.line : null, version: d.version}) }
      catch (x) { e.target.disabled = false; return }
      say(old ? 'Job changed.' : 'Job added.'); again();
    };
    function draw() {
      put(root, h('section', {class: 'card wiz'}, h('b', {}, old ? `Edit ${old.name}` : 'New job'),
        h('div', {class: 'steps'}, steps.map((s, i) => h('span', {class: i <= step ? 'on' : ''}, `${i + 1}. ${s}`))),
        ...[what, whenStep, name, review][step](),
        h('div', {class: 'acts'}, h('button', {onclick: again}, 'Cancel'), step ? h('button', {onclick: () => { step--; draw() }}, 'Back') : null,
          step < 3 ? h('button', {class: 'go', onclick: next}, 'Next') : h('button', {class: 'go', onclick: save}, old ? 'Save changes' : 'Add job'))));
    }
    draw();
  }

  // A job handed over from an action's sheet opens straight in the wizard.
  const handed = pendingJob; pendingJob = null;
  if (handed) wizard(null, handed); else list();
  return [root];
};

views.Keys = async () => {
  const keys = await api('keys');
  const short = (t, n = 30) => t.length > n ? t.slice(0, n - 1).trimEnd() + '…' : t;
  const size = b => b < 1000 ? `${b} B` : `${(b / 1000).toFixed(1)} kB`;
  // Add and edit share one popup, so the page stays where it is.
  const edit = k => {
    if (document.querySelector('dialog.keyedit')) return;
    const name = h('input', {value: k.name, placeholder: '.service_token', 'aria-label': 'File name', readOnly: k.known, required: true, autocapitalize: 'none'}),
      note = h('input', {value: k.note, placeholder: 'What it is for', 'aria-label': 'What it is for'}),
      val = h('textarea', {rows: 4, 'aria-label': 'Value', autocomplete: 'off', spellcheck: false,
        placeholder: k.known ? 'New value (never shown). Leave empty to change only the description.' : 'Value (never shown again)'});
    const d = sheet(k.known ? 'Edit ~/' + k.name : 'Add a key', h('form', {class: 'keyform', onsubmit: async ev => {
      ev.preventDefault();
      await api('keys/save', {name: name.value.trim(), note: note.value, value: val.value}); say('Saved'); d.close(); show('Keys');
    }}, name, note, val, h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {type: 'submit', class: 'btn go'}, 'Save'))));
    d.classList.add('keyedit');
    (k.known ? val : name).focus();
  };
  editKey = n => { const k = keys.find(k => k.name == n); edit(k ? {...k, known: true} : {name: n, note: ''}) };
  return [cardHead('Keys', btn('Add a key', () => edit({name: '', note: ''}), 'go')),
    h('div', {class: 'scroll'}, h('table', {class: 'mid rows'}, h('tr', {}, ['File', 'Used for', 'Status', 'Changed', ''].map(t => h('th', {}, t))),
      keys.map(k => h('tr', {}, h('td', {class: 'when'}, '~/' + k.name), h('td', {}, k.note),
        h('td', {class: k.set ? (k.mode == '600' ? 'ok' : 'bad') : 'dim', title: k.set ? `${k.size} bytes, mode ${k.mode}` : ''},
          k.set ? `${size(k.size)} · ${k.mode}` : 'not set'), h('td', {}, (k.changed || '').slice(0, 10)),
        h('td', {}, h('div', {class: 'acts'}, btn('Edit', () => edit({...k, known: true})), btn('Delete', async () => {
          if (!confirm(`Delete ~/${k.name}? Scripts that read it will fail. A copy stays in ~/.config/backroom/trash.`)) return;
          await api('keys/delete', {name: k.name}); show('Keys');
        }, 'del')))))))];
};

views.Files = async () => {
  const files = await api('files');
  const list = h('div', {class: 'list'}), pane = h('div', {}, h('p', {class: 'dim'}, 'Pick a file.'));
  let group;
  for (const f of files) {
    if (f.group != group) list.append(h('h4', {}, group = f.group));
    list.append(h('div', {onclick: () => { if (leave()) open(f.path) }}, f.path));
  }
  async function open(path) {
    const d = await api('file?path=' + encodeURIComponent(path));
    openPath = sessionStorage.path = path; touched = false;
    list.querySelectorAll('div').forEach(x => x.classList.toggle('on', x.textContent == path));
    const t = h('textarea', {value: d.text, spellcheck: false, oninput: () => dirty = true, class: 'editor'});
    const save = async () => { const r = await api('file/save', {path, text: t.value, version: d.version}); d.version = r.version; dirty = false; say('Saved. The old version is in backups.') };
    t.onkeydown = e => { if ((e.ctrlKey || e.metaKey) && e.key == 's') { e.preventDefault(); save() } };
    put(pane, h('div', {class: 'row'}, h('b', {class: 'grow'}, path), h('button', {class: 'go', onclick: save}, 'Save'),
      d.deletable ? h('button', {class: 'del', onclick: async () => { if (confirm('Delete ' + path + '?')) { await api('file/delete', {path}); dirty = false; show('Files') } }}, 'Delete') : null), t);
  }
  if (files.some(f => f.path == openPath)) setTimeout(() => open(openPath));
  if (!files.length) list.append(h('p', {class: 'empty'}, 'No files yet.'));
  const create = () => {
    if (!leave()) return;
    const np = h('input', {required: true, placeholder: '.claude/projects/-home-you-project/memory/my-note.md'});
    const d = sheet('New memory or skill', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      try { await api('file/new', {path: np.value.trim()}) } catch (x) { return }
      d.close(); show('Files');
    }}, h('label', {}, 'Path below the home folder', np),
      h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {class: 'go'}, 'Create'))));
    np.focus();
  };
  return [cardHead('Memory and skills', btn('New file', create, 'go')), h('div', {class: 'split'}, list, pane)];
};

views.Logs = async () => {
  const sources = await api('logs');
  const sel = h('select', {}, sources.map(s => h('option', {}, s))), q = h('input', {class: 'grow', placeholder: 'Filter'}), out = h('pre', {});
  const load = async () => { const d = await api(`log?source=${encodeURIComponent(sel.value)}&q=${encodeURIComponent(q.value)}`); out.textContent = d.text || '(empty)'; out.scrollTop = out.scrollHeight };
  const clean = h('button', {class: 'btn del', onclick: async () => {
    const s = sel.value;
    if (!confirm(`Empty ${s}?\n\nNew lines keep coming in. A copy goes to ~/.config/backroom/trash.`)) return;
    await api('log/clean', {source: s}); say(s + ' is empty now.'); load();
  }}, 'Clean');
  // Service journals belong to the system, and the audit log is the record of what was done here.
  const pick = () => { logSource = sel.value; const own = !sel.value.startsWith('unit:') && sel.value != 'backroom-audit'; clean.disabled = !own;
    clean.title = own ? 'Empty this log file' : 'Only log files can be cleaned, not service journals or the audit log'; load() };
  if (sources.includes(logSource)) sel.value = logSource;
  sel.onchange = pick; q.onkeydown = e => { if (e.key == 'Enter') load() }; setTimeout(pick);
  return [cardHead('Logs', btn('Refresh', load, 'go'), clean), h('div', {class: 'row'}, sel, q), out];
};

views.History = async () => {
  const rows = await api('history');
  const pane = h('pre', {}, 'Pick a session.'), q = h('input', {class: 'grow', placeholder: 'Filter sessions'}), list = h('div', {class: 'list'});
  const draw = () => put(list, ...rows.filter(r => (r.title + r.project + r.when).toLowerCase().includes(q.value.toLowerCase())).map(r =>
    h('div', {onclick: async () => {
      const m = await api('transcript?id=' + encodeURIComponent(r.id));
      pane.textContent = m.map(x => `── ${x.role === 'user' ? 'you' : 'claude'}  ${x.time}\n${x.text}`).join('\n\n') || '(empty)';
      pane.scrollTop = pane.scrollHeight;
    }}, `${r.when} · ${r.title.replace(/\*\*|`|^#+ /g, '')}`)));
  q.oninput = draw; draw();
  const age = h('select', {'aria-label': 'Age'}, [7, 14, 30, 90].map(n => h('option', {value: n}, `${n} days`))); age.value = '30';
  const old = h('button', {class: 'del', onclick: async () => {
    const days = +age.value, o = await api('history/old?days=' + days);
    if (!o.count) return say(`No sessions older than ${days} days.`);
    if (!confirm(`Delete ${o.count} session${o.count > 1 ? 's' : ''} older than ${days} days (${(o.bytes / 1e6).toFixed(1)} MB) for good?\n\nThey cannot be read or resumed any more, and their cost leaves the totals in Projects.`)) return;
    const r = await api('history/delete', {days, count: o.count}); say(`${r.deleted} deleted.`); show('History');
  }}, 'Delete older');
  return [h('div', {class: 'row'}, q, h('span', {class: 'dim'}, 'Older than'), age, old), h('div', {class: 'split'}, list, pane)];
};

views.Permissions = async () => {
  const d = await api('permissions');
  let rules = {...d.rules}, mode = d.mode;
  const root = h('div', {class: 'perms'});
  const changed = () => { const keys = new Set([...Object.keys(rules), ...Object.keys(d.rules)]); return [...keys].filter(k => rules[k] != d.rules[k]).length + (mode != d.mode ? 1 : 0) };
  const set = (rule, v) => { if (v) rules[rule] = v; else delete rules[rule]; dirty = changed() > 0; touched = false; draw() };
  // A narrow rule, such as Bash(ls:*) or mcp__server__tool, belongs to the tool or server it narrows.
  const parent = rule => /^(mcp__.+?)__/.exec(rule)?.[1] || /^([^(]+)\(/.exec(rule)?.[1] || '';
  // With the whole tool allowed, a narrow rule that is not set is allowed anyway: show that on its Allow.
  const covered = rule => !rules[rule] && rules[parent(rule)] == 'allow';
  const seg = rule => h('div', {class: 'seg'}, [['', 'Not set'], ['allow', 'Allow'], ['ask', 'Ask'], ['deny', 'Deny']].map(([v, t]) =>
    h('button', {type: 'button', class: (rules[rule] || '') == v ? 'on ' + v : v == 'allow' && covered(rule) ? 'covered' : '',
      title: v == 'allow' && covered(rule) ? `Allowed already, because ${parent(rule)} is allowed` : null, onclick: () => set(rule, v)}, t)));
  const row = (rule, name, note) => h('div', {class: 'prow'}, h('div', {}, h('b', {}, name), note ? h('small', {class: 'dim'}, note) : null), seg(rule));
  const card = (title, ...content) => h('section', {class: 'card'}, h('h3', {}, title), ...content);
  const tools = [['Bash', 'Run shell commands', 'Any command. If this user has passwordless sudo, allowing all of it is root.'], ['Read', 'Read files'], ['Edit', 'Change files'], ['Write', 'Create files'],
    ['Glob', 'Find files by name'], ['Grep', 'Search in files'], ['WebFetch', 'Fetch web pages'], ['WebSearch', 'Search the web'], ['Agent', 'Start subagents'], ['Skill', 'Use skills'], ['NotebookEdit', 'Edit notebooks']];
  const common = ['ls', 'cat', 'grep', 'head', 'tail', 'df', 'free', 'uptime', 'ps', 'ping', 'curl', 'ssh', 'python3', 'sudo', 'rm', 'git status', 'git log', 'git diff', 'git commit', 'git push', 'systemctl status', 'systemctl restart', 'journalctl', 'zpool status', 'docker ps', 'docker logs', 'git show', 'systemctl list-units', 'systemctl list-unit-files', 'systemctl is-active', 'docker stats', 'docker inspect', 'docker images', 'docker compose ps', 'docker compose logs', 'git add', 'docker restart', 'apt install', 'reboot'];
  const reads = ['ls', 'df', 'free', 'uptime', 'ps', 'git status', 'git log', 'git diff', 'systemctl status', 'journalctl', 'zpool status', 'docker ps', 'docker logs'];
  const cmd = c => `Bash(${c}:*)`;
  const known = new Set([...tools.map(t => t[0]), ...common.map(cmd), ...d.servers.map(s => 'mcp__' + s)]);
  const cap1 = v => v[0].toUpperCase() + v.slice(1);
  const cmds = (...l) => l.map(cmd), gitReads = cmds('git status', 'git log', 'git diff', 'git show');
  const presets = [
    ['Safe everyday', {allow: [...reads.map(cmd), 'Read', 'Glob', 'Grep', 'WebSearch', 'WebFetch']}],
    ['Read-only checks', {allow: [...reads.map(cmd), 'Read', 'Glob', 'Grep']}],
    ['Browse files', {allow: [...cmds('ls', 'cat', 'grep', 'head', 'tail'), 'Read', 'Glob', 'Grep']}],
    ['Git', {allow: [...gitReads, ...cmds('git add', 'git commit')], ask: cmds('git push')}],
    ['Docker', {allow: cmds('docker ps', 'docker logs', 'docker stats', 'docker inspect', 'docker images', 'docker compose ps', 'docker compose logs'), ask: cmds('docker restart')}],
    ['Services and logs', {allow: cmds('systemctl status', 'systemctl list-units', 'systemctl list-unit-files', 'systemctl is-active', 'journalctl'), ask: cmds('systemctl restart')}],
    ['System health', {allow: cmds('df', 'free', 'uptime', 'ps', 'ping', 'zpool status')}],
    ['Web', {allow: ['WebSearch', 'WebFetch']}],
    ['Ask before changes', {ask: ['Edit', 'Write', ...cmds('git push', 'systemctl restart', 'docker restart', 'rm', 'sudo', 'ssh', 'apt install', 'reboot')]}],
    ['Deny secret files', {deny: d.secrets.map(s => `Read(${s})`)}]];
  const nice = r => { const m = /^Bash\((.*?)(:\*)?\)$/.exec(r); return m ? [m[1], m[2] ? 'with any arguments' : 'exactly this'] : [r, ''] };
  // Kept across redraws, so a half-typed command is not lost.
  const text = h('input', {placeholder: 'Command, for example: docker compose logs'});
  const how = h('select', {}, h('option', {value: ':*'}, 'with any arguments'), h('option', {value: ''}, 'exactly this'));
  const what = h('select', {}, ['allow', 'ask', 'deny'].map(v => h('option', {value: v}, v[0].toUpperCase() + v.slice(1))));
  const add = h('form', {class: 'addrule', onsubmit: e => { e.preventDefault(); const c = text.value.trim(); if (!c) return; text.value = ''; set(`Bash(${c}${how.value})`, what.value) }}, text, how, what, h('button', {}, 'Add'));
  const opened = new Set();   // stays open across redraws
  // What the narrow rules do depends on the setting of the whole tool, so say it for the one chosen now.
  const explain = tool => {
    const bash = tool == 'Bash', one = bash ? 'command' : tool.startsWith('mcp__') ? 'one of its tools' : 'matching use';
    return {allow: `${tool} is set to Allow, so everything already runs without asking. An Allow here adds nothing. Ask or Deny here still stops that ${one}.`,
      ask: `${tool} is set to Ask, and Ask beats Allow: everything asks you first, even what is allowed here. Only Deny here changes something. To use Allow here, set ${tool} to Not set.`,
      deny: `${tool} is set to Deny, which beats everything here: nothing runs.`,
      '': `${tool} is Not set, so these rules decide. Allow runs without asking, Ask asks you first, Deny refuses. Anything without a rule follows the default mode${bash ? ', which normally asks, except for a few read-only commands Claude Code always runs' : ''}.`}[rules[tool] || ''];
  };
  const group = (tool, list, ...more) => {
    const set_ = list.map(r => rules[r]).filter(Boolean), count = v => set_.filter(x => x == v).length;
    const sum = ['allow', 'ask', 'deny'].filter(count).map(v => `${count(v)} ${v}`).join(', ') || 'none set';
    return h('details', {class: 'narrow', open: opened.has(tool), ontoggle: e => opened[e.target.open ? 'add' : 'delete'](tool)},
      h('summary', {}, tool == 'Bash' ? 'Rules for single commands' : `Narrower ${tool} rules`, h('span', {class: 'dim'}, ' · ' + sum)),
      h('p', {class: 'dim'}, explain(tool)),
      tool == 'Bash' ? h('p', {class: 'dim'}, 'Each rule is a part of Bash: Bash(docker ps:*) means commands that start with "docker ps". In a chain such as "cd x && rm y", every command needs to pass.') : null,
      list.map(r => { const [a, b] = nice(r); return tool == 'Bash' ? row(r, a, b) : row(r, r.startsWith(tool + '__') ? r.slice(tool.length + 2) : r.slice(tool.length + 1, -1), '') }), ...more);
  };
  function draw() {
    const all = [...new Set([...Object.keys(d.rules), ...Object.keys(rules)])];
    const whole = [...tools.map(t => t[0]), ...d.servers.map(s => 'mcp__' + s)];
    const under = tool => all.filter(r => parent(r) == tool);
    const extra = all.filter(r => !whole.includes(r) && !whole.includes(parent(r)));
    const commands = [...new Set([...common.map(cmd), ...under('Bash')])];
    const withGroup = (name, line, list) => list.length ? [line, group(name, list)] : line;
    const n = changed();
    put(root, 
      h('p', {class: 'dim'}, 'Deny wins over Ask, and Ask wins over Allow. In the chat here, Ask shows Allow and Deny buttons. Applies to every Claude Code session of the Backroom user.'),
      (d.granted || []).length ? h('section', {class: 'card'}, h('h3', {}, 'Always allowed from a question'),
        h('p', {class: 'dim'}, 'You picked "always" on these. Backroom answers yes for you; Claude in a terminal does not see this.'),
        d.granted.map(tool => h('div', {class: 'btns'}, h('code', {}, tool), btn('Remove', async () => {
          await api('permissions/revoke', {tool}); d.granted = d.granted.filter(t => t != tool); draw();
        }, 'del')))) : null,
      // A rule on all of Bash beats every command rule below it, which is easy to miss.
      rules.Bash == 'deny' || rules.Bash == 'ask' && Object.keys(rules).some(r => r.startsWith('Bash(') && rules[r] == 'allow') ?
        h('section', {class: 'card warn'}, h('h3', {}, rules.Bash == 'ask' ? 'Bash is set to Ask: every command asks you first' : 'Bash is set to Deny: no command can run'),
          h('p', {}, 'It wins over the commands you allow. Set it to Not set to run those without a question, then save.'),
          h('div', {class: 'options'}, h('button', {type: 'button', onclick: () => set('Bash', '')}, 'Set Bash to Not set'))) : '',
      d.refused.length ? card('Recently refused in chat', d.refused.map(x => h('div', {class: 'refused'}, h('code', {}, x.command || x.tool),
        h('div', {class: 'options'}, x.rules.map(r => { const [a, b] = nice(r); return h('button', {type: 'button', class: rules[r] == 'allow' ? 'on' : '', title: r,
          onclick: () => set(r, rules[r] == 'allow' ? '' : 'allow')}, `Allow ${a.length > 40 ? a.slice(0, 40) + '…' : a}${b ? ' (' + b + ')' : ''}`) }))))) : '',
      card('Presets', h('div', {class: 'options'}, presets.map(([label, sets]) => h('button', {type: 'button',
          title: Object.entries(sets).map(([v, list]) => `${cap1(v)}: ${list.map(r => nice(r)[0]).join(', ')}`).join('\n'),
          onclick: () => { Object.entries(sets).forEach(([v, list]) => list.forEach(r => { if (rules[r] != 'deny') rules[r] = v })); dirty = changed() > 0; touched = false; draw() }}, label)),
        h('button', {type: 'button', title: 'Every tool and connected server allowed, every Ask removed. Deny rules stay.', onclick: () => {
          if (!confirm('Allow everything? Once saved, every Claude session of the Backroom user runs any command and changes any file without asking, including sudo if that user has it. Ask rules are removed, Deny rules stay. Single Allow rules are dropped too: the tool-wide ones cover them.')) return;
          rules = Object.fromEntries(Object.entries(rules).filter(([, v]) => v == 'deny'));
          for (const r of [...tools.map(t => t[0]), ...d.servers.map(s => 'mcp__' + s)]) if (!rules[r]) rules[r] = 'allow';
          dirty = changed() > 0; touched = false; draw() }}, 'Allow all'),
        h('button', {type: 'button', onclick: () => { rules = {}; dirty = changed() > 0; touched = false; draw() }}, 'Clear all')),
        h('small', {class: 'dim'}, 'A preset only fills in choices and keeps your Deny rules; nothing changes until you save. Point at one to see what it sets. cat can read any file of this user, secrets too, and denying Read does not stop it.')),
      card('Tools', h('p', {class: 'dim'}, 'The setting on a tool covers everything it does. Narrower rules, folded under it, pick out single commands, files or sites. When both apply, Deny wins over Ask and Ask wins over Allow, however narrow the rule is.'),
        tools.map(([r, note, warn]) => r == 'Bash' ? [row(r, r, warn || note), group(r, commands, h('p', {class: 'dim'}, 'Add a command:'), add)] : withGroup(r, row(r, r, warn || note), under(r)))),
      d.servers.length ? card('Connected servers', d.servers.map(s => withGroup('mcp__' + s, row('mcp__' + s, s, 'all of its tools'), under('mcp__' + s)))) : '',
      extra.length ? card('Other rules', extra.map(r => row(r, ...nice(r)))) : '',
      card('Default mode', (() => { const s = h('select', {}, [['', 'Not set'], ['default', 'Ask for what is not allowed'], ['acceptEdits', 'Also edit files without asking'], ['plan', 'Read only, plan first']].map(([v, t]) => h('option', {value: v}, t)));
        if (![...s.options].some(o => o.value == mode)) s.append(h('option', {value: mode}, mode));
        s.value = mode; s.onchange = () => { mode = s.value; dirty = changed() > 0; draw() }; return s })()),
      h('div', {class: 'savebar'}, h('span', {class: 'dim'}, n ? `${n} unsaved change${n > 1 ? 's' : ''}` : 'No changes'),
        h('button', {type: 'button', disabled: !n, onclick: () => { rules = {...d.rules}; mode = d.mode; dirty = touched = false; draw() }}, 'Discard'),
        h('button', {class: 'go', disabled: !n, onclick: async () => {
          const r = await api('permissions/save', {rules, mode, version: d.version});
          d.version = r.version; d.rules = {...rules}; d.mode = mode; dirty = touched = false; say('Permissions saved.'); draw();
        }}, 'Save')));
  }
  draw();
  return [cardHead('Permissions'), root];
};

// A colour from hue (0-360), saturation and value (0-1), and back.
const hsvHex = (hue, s, v) => '#' + [5, 3, 1].map(n => {
  const k = (n + hue / 60) % 6;
  return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1)))).toString(16).padStart(2, '0');
}).join('');
function hexHsv(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255), v = Math.max(r, g, b), d = v - Math.min(r, g, b);
  const hue = !d ? 0 : v == r ? (g - b) / d + 6 : v == g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [hue * 60 % 360, v ? d / v : 0, v];
}

// Colour wheel, brightness, hex and swatches. `pick` runs on every change; `auto` hands the colour back to the theme.
function colourSheet({what, value, swatches, pick, auto, closed}) {
  let [hue, sat, val] = hexHsv(value);
  const size = 220, mid = size / 2;
  const wheel = h('canvas', {width: size, height: size, class: 'wheel', 'aria-label': `${what}: colour wheel`});
  const bright = h('input', {type: 'range', min: 0, max: 100, 'aria-label': 'Brightness'});
  const hex = h('input', {maxLength: 7, spellcheck: false, 'aria-label': 'Hex code'});
  const chip = h('i', {class: 'chip-colour'});
  const paint = () => {
    const ctx = wheel.getContext('2d'), img = ctx.createImageData(size, size);
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
      const dx = x - mid, dy = y - mid, far = Math.hypot(dx, dy) / mid;
      if (far > 1) continue;
      const c = hsvHex((Math.atan2(dy, dx) * 180 / Math.PI + 360) % 360, far, val), at = (y * size + x) * 4;
      img.data.set([1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16)).concat(255), at);
    }
    ctx.putImageData(img, 0, 0);
    const a = hue * Math.PI / 180;
    ctx.beginPath(); ctx.arc(mid + Math.cos(a) * sat * (mid - 1), mid + Math.sin(a) * sat * (mid - 1), 7, 0, 7);
    ctx.lineWidth = 3; ctx.strokeStyle = '#fff'; ctx.stroke(); ctx.lineWidth = 1; ctx.strokeStyle = '#000'; ctx.stroke();
  };
  const show = (keepText) => {
    const c = hsvHex(hue, sat, val);
    bright.value = Math.round(val * 100); chip.style.background = c;
    if (!keepText) hex.value = c;
    paint();
  };
  const set = (keepText) => { show(keepText); pick(hsvHex(hue, sat, val)) };
  const point = e => {
    const box = wheel.getBoundingClientRect(), dx = e.clientX - box.left - box.width / 2, dy = e.clientY - box.top - box.height / 2;
    hue = (Math.atan2(dy, dx) * 180 / Math.PI + 360) % 360;
    sat = Math.min(1, Math.hypot(dx, dy) / (box.width / 2));
    if (val < .15) val = 1;   // on black the wheel would change nothing
    set();
  };
  wheel.onpointerdown = e => { wheel.setPointerCapture(e.pointerId); point(e) };
  wheel.onpointermove = e => { if (wheel.hasPointerCapture(e.pointerId)) point(e) };
  bright.oninput = () => { val = bright.value / 100; set() };
  hex.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(hex.value)) { [hue, sat, val] = hexHsv(hex.value.toLowerCase()); set(true) } };
  const sheet = h('dialog', {class: 'sheet picker', 'aria-label': what}, h('h3', {}, what), wheel, bright,
    h('div', {class: 'row'}, chip, hex),
    h('div', {class: 'dots', role: 'group', 'aria-label': 'Swatches'}, swatches.map(c => h('button', {type: 'button', title: c, 'aria-label': c,
      style: {background: c}, onclick: () => { [hue, sat, val] = hexHsv(c); set() }}))),
    h('div', {class: 'btns'}, btn('Done', () => sheet.close(), 'go'), auto ? btn('Automatic', () => { auto(); sheet.close() }) : null));
  sheet.onclose = () => { sheet.remove(); closed() };
  document.body.append(sheet); show(); sheet.showModal();
}

// A made-up theme: one hue for the surfaces and accent, another for the second accent.
function randomTheme() {
  const roll = (from, to) => from + Math.random() * (to - from);
  const hsl = (hue, s, l) => {
    const v = l + s * Math.min(l, 1 - l);
    return hsvHex(hue % 360, v ? 2 * (1 - l / v) : 0, v);
  };
  const a = roll(0, 360), b = a + roll(60, 300), strong = roll(.5, .75);
  return {light: [hsl(a, .42, .925), hsl(a, .42, .985), hsl(a, .3, .12), hsl(a, strong, .28), hsl(b, strong, .32)],
    dark: [hsl(a, .33, .085), hsl(a, .28, .13), hsl(a, .25, .93), hsl(a, .55, .64), hsl(b, .6, .66)]};
}

views.Appearance = async () => {
  const saved = await api('look');
  const now = structuredClone(saved);   // what the form holds; `draft` is an edited, unsaved set of colours
  const name = h('input', {value: saved.title, maxLength: 40, placeholder: byName(), 'aria-label': 'Header title'});
  const own = h('input', {maxLength: 30, placeholder: 'My theme', 'aria-label': 'Theme name',
    value: saved.custom[saved.scheme] ? saved.scheme : ''});
  const icons = h('div', {class: 'icongrid', role: 'group', 'aria-label': 'Icon'});
  const iconPaint = h('div', {class: 'iconpaint'});
  const row = h('div', {class: 'swatches', role: 'group', 'aria-label': 'Theme'});
  const pickers = h('div', {class: 'pickers'});
  const extra = h('div', {class: 'btns'});
  const preview = () => applyLook({...now, title: name.value.trim()});
  const back = h('div', {class: 'swatch-row'});
  // Any picture, scaled to fit a square and sent as a PNG, so nothing but pixels reaches the server.
  const file = h('input', {type: 'file', accept: 'image/png,image/jpeg,image/gif,image/webp', hidden: true, onchange: async () => {
    const picked = file.files[0];
    if (!picked) return;
    try {
      const img = await createImageBitmap(picked);
      const c = h('canvas', {width: 256, height: 256}), w = img.width, hi = img.height, f = 256 / Math.max(w, hi);
      c.getContext('2d').drawImage(img, (256 - w * f) / 2, (256 - hi * f) / 2, w * f, hi * f);
      const done = await api('look/icon', {data: c.toDataURL('image/png').split(',')[1]});
      now.own = done.own; now.icon = 'own'; change();
    } catch (x) { if (x.name == 'InvalidStateError') say('That file is not a picture the browser can read (PNG, JPEG, GIF or WebP).') }
    file.value = '';
  }});
  const change = () => { dirty = true; preview(); draw() };
  // Choosing a theme brings its card colours with it; the icon's stay.
  const useCards = cards => { now.paint = {...(now.paint?.icon ? {icon: now.paint.icon} : {}), ...structuredClone(cards || {})} };
  const swatch = key => {
    const t = now.custom[key] || PRESETS[key], on = !now.draft && key == now.scheme;
    const half = at => `light-dark(${t.light[at] || t.light[3]}, ${t.dark[at] || t.dark[3]})`;
    return h('button', {type: 'button', class: on ? 'on' : '', 'aria-pressed': String(on),
      onclick: () => { now.scheme = key; delete now.draft; useCards(t.cards); own.value = now.custom[key] ? key : ''; change() }},
      h('i', {style: {background: `linear-gradient(90deg, ${half(3)} 50%, ${half(4)} 50%)`, borderColor: `light-dark(${t.light[0]}, ${t.dark[0]})`}}),
      now.custom[key] ? key : label(key));
  };
  // A button showing a colour; it opens the wheel. `key` names a role for the swatches.
  const well = (what, value, swatches, pick, auto) => h('button', {type: 'button', class: 'well', 'aria-label': what, title: what,
    style: {background: value}, onclick: e => {
      const self = e.currentTarget;
      colourSheet({what, value, swatches: [...new Set(swatches)],
        pick: c => { self.style.background = c; pick(c); dirty = true; preview(); marks() },
        auto: auto && (() => { auto(); change() }), closed: draw});
    }});
  const showSide = m => { document.documentElement.dataset.theme = localStorage.theme = m };   // show the side being edited
  const roleSwatches = (m, at) => Object.values(PRESETS).map(t => t[m][at]);
  const themeWell = (m, at, what) => well(`${what}, ${m}`, colours(now)[m][at] || colours(now)[m][3], roleSwatches(m, at), c => {
    now.draft = structuredClone(colours(now)); delete now.draft.cards;
    if (now.draft[m].length < 5) now.draft[m].push(now.draft[m][3]);
    now.draft[m][at] = c; showSide(m);
  });
  const cardWell = (m, key, what) => {
    const t = colours(now)[m], bg = now.paint?.[m]?.cards || t[1];
    const usual = {cards: t[1], edge: t[3], ink: onColour(bg)}[key];
    return well(`${what}, ${m}`, now.paint?.[m]?.[key] || usual, key == 'cards' ? TINTS[m] : roleSwatches(m, key == 'ink' ? 2 : 3),
      c => { now.paint = {...now.paint, [m]: {...now.paint?.[m], [key]: c}}; showSide(m) },
      now.paint?.[m]?.[key] && (() => { delete now.paint[m][key] }));
  };
  const iconWell = (key, what) => well(what, iconColours(now.icon, now)[key], roleSwatches('light', key == 'bg' ? 3 : key == 'fill' ? 0 : 2),
    c => { now.paint = {...now.paint, icon: {...now.paint?.icon, [key]: c}} },
    now.paint?.icon?.[key] && (() => { delete now.paint.icon[key] }));
  // What changes while a picker is open; the wells themselves are redrawn when it closes.
  const marks = () => {
    put(icons, [...ICONS, ...(now.own ? ['own'] : [])].map(k => h('button', {type: 'button', class: k == now.icon ? 'on' : '', 'aria-pressed': String(k == now.icon),
      'aria-label': k == 'own' ? 'Your picture' : k, title: k == 'own' ? 'Your picture' : k,
      onclick: () => { now.icon = k; change() }}, h('img', {src: iconUrl(k, now), alt: ''}))));
    put(back,
      btn(now.own ? 'Replace your picture' : 'Upload your own', () => file.click(), 'quiet'), file);
    put(row, [...Object.keys(PRESETS), ...Object.keys(now.custom)].map(swatch));
    put(extra, btn('Save as theme', saveTheme),
      !now.draft && now.custom[now.scheme] ? btn(`Delete theme "${now.scheme}"`, () => { delete now.custom[now.scheme]; now.scheme = 'forest'; own.value = ''; change() }, 'quiet del') : null);
  };
  const draw = () => {
    marks();
    put(iconPaint, [['bg', 'Background'], ['fill', 'Fill'], ['line', 'Outline']].map(([key, what]) =>
      h('span', {}, iconWell(key, `Icon ${what.toLowerCase()}`), what)),
      now.paint?.icon && Object.keys(now.paint.icon).length ? btn('Reset colours', () => { delete now.paint.icon; change() }, 'quiet') : null);
    const both = (what, make) => [h('span', {}, what), make('light'), make('dark')];
    put(pickers, h('span'), h('b', {}, 'Light'), h('b', {}, 'Dark'),
      ['Background', 'Panels', 'Text', 'Accent', 'Accent 2 (buttons)'].map((what, at) => both(what, m => themeWell(m, at, what))),
      h('b', {class: 'span'}, 'Cards'),
      [['cards', 'Card background'], ['edge', 'Card border'], ['ink', 'Card text']].map(([key, what]) => both(what, m => cardWell(m, key, what))));
  };
  const save = async out => {
    let done;
    try { done = await api('look/save', {title: name.value, scheme: out.scheme, icon: out.icon, custom: out.custom, paint: out.paint}) } catch (x) { return }
    applyLook(done); dirty = touched = false; say('Saved.'); show('Appearance');
  };
  // The colours on screen, under a name of their own; `fallback` is used when the name field is empty.
  const named = fallback => {
    const out = structuredClone(now), key = own.value.trim() || fallback;
    if (!key) return say('Give the theme a name first.'), own.focus();
    if (PRESETS[key.toLowerCase()]) return say('That name is a preset. Pick another one.');
    const {light, dark} = colours(out), {icon, ...cards} = out.paint || {};
    out.custom[key] = {light, dark, ...(Object.keys(cards).length ? {cards} : {})}; out.scheme = key; delete out.draft;
    return out;
  };
  const saveTheme = () => { const out = named(''); if (out) save(out) };
  name.oninput = () => { dirty = true; preview() };
  draw();
  const section = (title, ...body) => h('section', {class: 'card'}, h('h3', {}, title), ...body);
  return [cardHead('Appearance'), h('form', {class: 'sections', onsubmit: e => {
    e.preventDefault();
    const out = now.draft ? named('My theme') : now;
    if (out) save(out);
  }}, section('Header', h('label', {}, 'Title (empty uses the address name)', name)),
    section('Icon', h('small', {class: 'dim'}, 'Shown in the header and the browser tab. One version for light and dark.'), icons, iconPaint,
      h('div', {class: 'btns'}, back)),
    section('Theme', row, h('div', {class: 'btns'}, btn('Random', () => {
      // The icon keeps the colours it has now. The door and your own picture do not follow the theme anyway.
      const follows = now.icon != 'door' && now.icon != 'own';
      useCards();
      if (follows) now.paint.icon = iconColours(now.icon, now);
      now.draft = randomTheme(); own.value = ''; change();
    }))),
    section('Your colours', h('small', {class: 'dim'}, 'Change any, or press Random. To keep the result as your own theme, name it and press Save as theme.'),
      pickers, h('label', {}, 'Theme name', own), extra),
    h('div', {class: 'foot'}, h('button', {class: 'go'}, 'Save')))];
};

views.Account = async () => {
  const me = await api('me');
  const field = (text, props) => { const i = h('input', props); return [h('label', {}, text, i), i] };
  const [a, user] = field('Username', {value: me.user, autocomplete: 'username', required: true});
  const [b, current] = field('Current password', {type: 'password', autocomplete: 'current-password', required: true});
  const [c, next] = field('New password (empty keeps the current one)', {type: 'password', autocomplete: 'new-password', minLength: 8});
  const [d2, again2] = field('New password again', {type: 'password', autocomplete: 'new-password'});
  return [cardHead('Account'), h('form', {class: 'card form', onsubmit: async e => {
    e.preventDefault();
    if (next.value != again2.value) return say('The two new passwords differ.');
    await api('account', {user: user.value, current: current.value, new: next.value}); say('Saved. Other sign-ins were ended.'); current.value = next.value = again2.value = '';
  }}, a, b, c, d2, h('div', {class: 'foot'}, h('button', {class: 'go'}, 'Save'))),
    h('div', {class: 'btns'}, btn('Sign out', async () => { await api('logout', {}); login() }, 'quiet'))];
};

// Settings: Backroom itself, then what it can reach. The note to Claude is under Assistant.
function agentGuide(text) {
  const copy = code => btn('Copy', async () => { await navigator.clipboard.writeText(code); say('Copied.') }, 'quiet');
  const body = markdown(text.replace(/^# .*\n/, '')).map(x => x.tagName == 'PRE' ? [x, h('div', {class: 'btns'}, copy(x.textContent))] : x);
  sheet('Connect an agent', body).classList.add('wide');
}
function updateCard(u, card) {
  const said = {behind: 'A newer version is in the public repository.', current: 'This copy is up to date.',
    own: 'This copy is not a clone of the public repository, so there is nothing to compare it with.',
    unknown: 'GitHub did not answer, so it is not known whether there is a newer version.'}[u.state];
  return card('Updates', said, [
    u.state == 'behind' ? btn('Update with Claude', () => askClaude(`Update Backroom: follow ${u.folder}/docs/UPDATE.md.`), 'go', 'assist') : null,
    btn('Check now', async () => { await api('updates/check', {}); await show('System') })],
    [['Public repository', h('a', {href: u.link, target: '_blank', rel: 'noopener noreferrer'}, u.state == 'behind' ? 'See what changed' : u.repo)],
      ...(u.latest ? [['Latest version', u.latest]] : [])]);
}
views.System = async () => {
  const [s, d, u] = await Promise.all([api('system'), api('jobs'), api('updates')]);
  const card = (title, about, buttons, rows) => h('div', {class: 'card'}, cardHead(title, buttons), h('p', {class: 'blurb'}, about),
    rows.length ? h('div', {class: 'scroll'}, h('table', {class: 'facts'}, rows.map(([k, v]) => h('tr', {}, h('th', {}, k), h('td', {}, v)))))
      : h('p', {class: 'dim'}, 'None.'));
  const to = (page, cls) => btn(page, () => show(page), cls);
  const own = d.jobs.filter(j => /\/(backroom|actions|todo|projects|notify)\.py\b/.test(j.command));
  return [
    updateCard(u, card),
    card('Agents (MCP)', 'AI agents, such as Claude Code, can connect to Backroom over MCP. They can then read your projects, to-dos and lab state, and act on them.', [btn('How to connect an agent', () => agentGuide(s.guide), 'go'), to('MCP servers')],
      [['Address', s.lan + '/mcp'], ['Token file', s.folder + '/mcp-token (never shown here)'], ['Reach', 'Home network only']]),
    card('Access', 'Where these pages can be opened from and how the connection is secured. Sign-in is set under Account, what Claude may do under Permissions.', [to('Account', 'go'), to('Permissions')], [['At home', s.lan], ['Outside', s.public ? s.public + ' (Cloudflare Access)' : 'not set up'],
      ['Certificate names', s.names || 'unknown'], ['Certificate expires', s.expires || 'unknown']]),
    card('Nightly jobs', 'Backroom\'s own scheduled tasks, such as syncing projects and tidying data. They run by themselves; change them under Scheduled jobs.', [to('Scheduled jobs', 'go')],
      own.map(j => [j.when, j.command.match(/\/(\w+\.py(?: [a-z]+)?)/)?.[1] || j.command])),
    card('Data', 'Everything Backroom keeps is in one folder on this machine. Back it up to keep your settings, projects and history.', [to('Files', 'go'), to('Logs')],
      [['Folder', s.folder], ['Holds', 'projects database, settings, sign-in and MCP token, backups, trash']]),
  ];
};
// Three steps: gh on the machine, a sign-in, and whose repositories become projects.
let githubTimer;
views.GitHub = async () => {
  const d = await api('github');
  clearTimeout(githubTimer);
  const again = () => { touched = dirty = false; return show('GitHub') };
  const step = (n, title, done, buttons, ...body) => h('div', {class: 'card'}, cardHead(`${done ? '✓' : n + '.'} ${title}`, buttons), ...body);
  const link = (url, text) => h('a', {href: url, target: '_blank', rel: 'noopener noreferrer'}, text);
  const intro = [cardHead('GitHub'), h('p', {class: 'dim'}, 'Connect GitHub and every repository becomes a project card, with its plan, map and releases.')];
  if (!d.installed) return [intro, step(1, 'Install the GitHub tool', false, null,
    h('p', {}, 'Run this on the machine Backroom runs on, then reload this page.'), h('pre', {}, 'sudo apt install gh'),
    h('p', {}, link('https://github.com/cli/cli#installation', 'Other systems')))];
  if (!d.user) {
    if (d.pending) {
      // Ask until the code has been entered, only while this page is open.
      githubTimer = setTimeout(() => { if (view == 'GitHub' && !document.querySelector('dialog[open]')) show('GitHub') }, 4000);
      return [intro, step(1, 'Enter this code on GitHub', false, null, h('p', {class: 'code'}, d.pending.code),
        h('p', {}, 'Open ', link(d.pending.url, 'github.com/login/device'), ', paste the code and allow access. This page moves on by itself.'),
        h('div', {class: 'btns'}, btn('Copy code', async () => { await navigator.clipboard.writeText(d.pending.code); say('Copied.') }),
          btn('Cancel', async () => { await api('github/cancel', {}); again() }, 'quiet')))];
    }
    const token = h('input', {type: 'password', autocomplete: 'off', placeholder: 'github_pat_…', 'aria-label': 'GitHub token'});
    return [intro, d.error ? h('p', {class: 'bad'}, d.error) : null,
      step(1, 'Sign in', false, btn('Get a code', async () => { await api('github/login', {}); again() }, 'go'),
        h('p', {}, 'The quick way: get a one-time code and confirm it on GitHub. This gives read and write access to your repositories, as the gh tool normally has.'),
        h('details', {}, h('summary', {}, 'Or paste a token (can be read-only)'),
          h('p', {class: 'dim'}, 'Create a ', link('https://github.com/settings/personal-access-tokens/new', 'fine-grained token'),
            ' with read access to Contents, Metadata, Issues and Pull requests of the repositories you want to see.'),
          h('form', {class: 'row', onsubmit: async e => {
            e.preventDefault();
            try { await api('github/token', {token: token.value}) } catch (x) { return }
            token.value = ''; say('Signed in.'); again();
          }}, token, h('button', {class: 'go'}, 'Use token'))))];
  }
  const picked = new Set(d.chosen.length ? d.chosen : [d.user]);
  return [intro, d.error ? h('p', {class: 'bad'}, d.error) : null,
    step(1, `Signed in as ${d.user}`, true, btn('Sign out', async () => {
      if (!confirm('Sign out of GitHub? git and Claude on this machine lose this sign-in too.')) return;
      await api('github/logout', {}); again();
    }, 'del')),
    step(2, 'Choose what to show', false, btn('Save and sync', async () => {
        await api('github/accounts', {owners: d.accounts.filter(a => picked.has(a))});
        touched = dirty = false; say('Syncing. The cards fill in over the next few minutes.'); show('Projects');
      }, 'go'), h('p', {}, 'Repositories of these accounts become projects:'),
      d.accounts.map(a => h('label', {class: 'pick'}, h('input', {type: 'checkbox', checked: picked.has(a),
        onchange: e => { e.target.checked ? picked.add(a) : picked.delete(a) }}), ' ', a)))];
};
views['Recent actions'] = async () => {
  const d = await api('overview');
  const rows = d.recent.map(line => [line.slice(0, 16).replace('T', ' '), line.slice(20)]);
  return [cardHead('Recent actions'), rows.length ? h('div', {class: 'scroll'}, h('table', {}, h('tr', {}, h('th', {}, 'When'), h('th', {}, 'What')),
    rows.map(([when, what]) => h('tr', {}, h('td', {class: 'when'}, when), h('td', {}, what))))) : h('p', {class: 'empty'}, 'Nothing yet.')];
};
views['Note to Claude'] = async () => {
  const note = h('input', {class: 'grow', placeholder: 'A rule or preference for Claude, e.g. "Always answer in Italian on weekends"'});
  return [h('form', {class: 'row', onsubmit: async e => { e.preventDefault(); await api('note', {text: note.value}); note.value = ''; say('Added to ~/.claude/CLAUDE.md. New sessions read it.') }},
    note, h('button', {class: 'go'}, 'Add')),
    h('p', {class: 'empty'}, 'A note is added to ~/.claude/CLAUDE.md. New sessions read it.')];
};
views['MCP servers'] = async () => {
  const d = await api('overview');
  const add = () => {
    const input = (label, props) => { const i = h('input', props); return [h('label', {}, label, i), i] };
    const [a, name] = input('Name', {placeholder: 'e.g. sentry', required: true, maxLength: 40, autocapitalize: 'none'});
    const [b, url] = input('Address', {type: 'url', placeholder: 'https://example.com/mcp', required: true});
    const [c, key] = input('Key (leave empty if it has none)', {type: 'password', placeholder: 'Key or token', autocomplete: 'off'});
    const [e2, header] = input('Header for the key (empty sends a Bearer token)', {placeholder: 'e.g. X-API-Key'});
    const d = sheet('Add a server', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      try { await api('mcpserver/add', {name: name.value, url: url.value, key: key.value, header: header.value}) } catch (x) { return }
      d.close(); touched = dirty = false; say('Added. New Claude sessions see it.'); show('MCP servers');
    }}, a, b, c, e2, h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {class: 'go'}, 'Add server'))));
    fields(); name.focus();
  };
  const remove = m => btn('Remove', async () => {
    if (!confirm(`Remove ${m.name}? Claude loses its tools, and a saved key is forgotten.`)) return;
    await api('mcpserver/remove', {name: m.name}); say('Removed.'); show('MCP servers');
  }, 'del');
  return [cardHead('MCP servers', btn('Add a server', add, 'go')),
    d.mcp.length ? h('div', {class: 'scroll'}, h('table', {class: 'mid'}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Address'), h('th', {})),
      d.mcp.map(m => h('tr', {}, h('td', {}, m.name), h('td', {}, m.target), h('td', {class: 'acts-cell'}, m.remote ? remove(m) : h('small', {}, 'runs here')))))) : h('p', {class: 'empty'}, 'No servers yet.')];
};

// The machines on the Machines page. Built-in ones can be changed, removed and put back.
views['Lab machines'] = async () => {
  const rows = await api('machines/list');
  const again = () => { touched = dirty = false; return show('Lab machines') };
  // One form for a new machine and for changing one.
  const form = m => {
    const input = (label, props, value) => {
      const i = h('input', {required: true, autocapitalize: 'none', ...props, value: value || ''});
      return [h('label', {}, label, i), i];
    };
    const [a, name] = input('Name', {placeholder: 'e.g. nas', maxLength: 40}, m && m.name);
    const [b, address] = input('Address', {placeholder: 'e.g. 192.0.2.30'}, m && m.address);
    // The NAS and the gateway are read over their own APIs, so they have no SSH user.
    const [c, user] = m && !m.user && m.kind != 'device' ? [null, {value: ''}] : input('SSH user', {placeholder: 'e.g. admin', maxLength: 32}, m && m.user);
    const [f, port] = input('Port it answers on', {type: 'number', min: 1, max: 65535, placeholder: 'e.g. 80'}, m && m.port || '');
    const [g, upAt] = input('Should be up', {placeholder: 'empty, always, or hours such as 20-24', required: false}, m && m.up);
    const [e2, note] = m ? input('What it is', {maxLength: 80, required: false}, m.note) : [null, {value: ''}];
    const kind = h('select', {}, h('option', {value: 'linux'}, 'Linux, over SSH'), h('option', {value: 'windows'}, 'Windows, over SSH'),
      h('option', {value: 'device'}, 'Device: only whether it answers'));
    if (m) kind.value = m.kind;
    // A device has a port and no user; the others are the other way round. The NAS and the gateway have neither.
    const fields = () => {
      const device = m?.builtin ? m.kind == 'device' : kind.value == 'device';
      if (c) { c.hidden = device; user.required = !device }
      f.hidden = !device; port.required = device;
    };
    kind.onchange = fields;
    const d = sheet(m ? 'Edit ' + m.name : 'Add a machine', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      const values = {name: name.value, address: address.value, user: user.value, kind: m && m.builtin ? '' : kind.value,
        port: Number(port.value) || 0, up: upAt.value};
      try { await api(m ? 'machine/edit' : 'machine/add', m ? {...values, machine: m.name, note: note.value} : values) } catch (x) { return }
      d.close(); say(m ? 'Saved.' : kind.value == 'device' ? 'Added.' : 'Added. Give it the SSH key to see its status.'); again();
    }}, a, b, m && m.builtin ? null : h('label', {}, 'How it is read', kind), c, f, g, e2,
      h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {class: 'go'}, m ? 'Save' : 'Add machine'))));
    name.focus();
  };
  const remove = m => btn('Remove', async () => {
    if (!confirm(`Remove ${m.name} from the Machines page?` + (m.builtin ? ' You can put it back here.' : ''))) return;
    await api('machine/remove', {name: m.name}); say('Removed.'); again();
  }, 'del');
  const acts = m => m.removed
    ? [btn('Put back', async () => { await api('machine/restore', {name: m.name}); say('Put back.'); again() })]
    : [btn('Edit', () => form(m)), remove(m)];
  return [cardHead('Machines', btn('Add a machine', () => form(), 'go')),
    h('p', {class: 'dim'}, 'A new machine or address needs this server\'s SSH key. In the Terminal, run ssh-copy-id user@address. On Windows, add the key by hand.'),
    h('div', {class: 'scroll'}, h('table', {class: 'mid'}, h('tr', {}, ['Name', 'Address', 'What it is', ''].map(t => h('th', {}, t))),
      rows.map(m => h('tr', {class: m.removed ? 'dim' : ''}, h('td', {}, m.name), h('td', {}, m.user ? `${m.user}@${m.address}` : m.address),
        h('td', {}, m.removed ? 'removed' : m.note), h('td', {class: 'acts-cell'}, acts(m))))))];
};

// Where scheduled results can be sent, and the one-time Telegram setup.
views.Messaging = async () => {
  const d = await api('notify'), root = h('div', {});
  const again = () => { dirty = false; return show('Messaging') };
  const test = c => btn('Send a test', async e => { await api('notify/test', {channel: c.id}); say(`Test sent by ${c.name}.`) }, 'go');
  const token = h('input', {type: 'password', autocomplete: 'off', placeholder: 'Bot token', 'aria-label': 'Telegram bot token'});
  const chats = h('div', {});
  const telegram = () => [
    h('p', {class: 'dim'}, d.token ? 'Token saved. Send your bot any message in Telegram, then find your chat.'
      : 'In Telegram, message @BotFather, send /newbot, and paste the token it gives you here.'),
    h('div', {class: 'row'}, token, h('button', {class: 'go', onclick: async () => {
      if (!token.value.trim()) return say('Paste the token first.');
      await api('keys/save', {name: '.telegram_bot', note: 'Telegram bot token', value: token.value.trim()}); await again() }}, d.token ? 'Replace token' : 'Save token')),
    d.token ? h('div', {class: 'btns'}, btn('Find my chat', async () => {
      const found = (await api('notify/chats')).chats;
      put(chats, found.length ? found.map(c => h('div', {class: 'row'}, h('span', {class: 'grow'}, c.name),
        h('button', {class: 'go', onclick: async () => { await api('notify/chat', {id: c.id}); await again() }}, 'This is me')))
        : h('p', {class: 'dim'}, 'No message yet. Send your bot one and try again.'));
    })) : null, chats];
  // One secret address each, kept as a key file.
  const address = c => {
    const url = h('input', {type: 'password', autocomplete: 'off', placeholder: 'https://…', 'aria-label': c.name + ' address'});
    return [h('p', {class: 'dim'}, c.hint), h('div', {class: 'row'}, url, h('button', {class: 'go', onclick: async () => {
      if (!/^https?:\/\/\S+$/.test(url.value.trim())) return say('Paste an address that starts with http:// or https://.');
      await api('keys/save', {name: c.key, note: c.name + ' address', value: url.value.trim()}); await again() }}, c.ready ? 'Replace address' : 'Save address'))];
  };
  const browser = () => {
    if (!('Notification' in window)) return h('p', {class: 'dim'}, 'This browser cannot show notifications.');
    if (Notification.permission == 'granted') return h('p', {class: 'dim'}, 'This browser allows them.');
    if (Notification.permission == 'denied') return h('p', {class: 'dim'}, 'This browser blocks them. Change that in its site settings.');
    return h('div', {class: 'btns'}, btn('Allow in this browser', async () => { await Notification.requestPermission(); watchInbox(); await again() }, 'go'));
  };
  // Push to this device, also while Backroom is closed.
  const app = () => {
    const box = h('div', {}, h('p', {class: 'dim'}, 'Looking…'));
    (async () => {
      if (!window.isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window))
        return put(box, h('p', {class: 'dim'}, 'This browser cannot take push here. It needs https with a trusted certificate. On an iPhone, first add Backroom to the Home Screen (Share, Add to Home Screen) and open it from there.'));
      const worker = await navigator.serviceWorker.ready, mine = await worker.pushManager.getSubscription();
      if (mine) return put(box, h('p', {class: 'dim'}, 'This device takes push: questions from agents and the results of tasks.'),
        h('div', {class: 'btns'}, btn('Stop on this device', async () => {
          await api('push/unsubscribe', {endpoint: mine.endpoint}); await mine.unsubscribe(); await again() })));
      put(box, h('div', {class: 'btns'}, btn('Allow on this device', async () => {
        if (await Notification.requestPermission() != 'granted') return say('This browser blocks notifications. Change that in its site settings.');
        const {key} = await api('push');
        const bytes = Uint8Array.from(atob(key.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));
        const sub = await worker.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: bytes});
        await api('push/subscribe', {endpoint: sub.endpoint, origin: location.origin}); await again();
      }, 'go')));
    })().catch(e => put(box, h('p', {class: 'bad'}, 'Push did not work here. ' + e.message)));
    return box;
  };
  put(root, cardHead('Messaging'), h('p', {class: 'dim'}, 'Scheduled actions can send their result here. Open an action, tick where to send it, then Run on a schedule.'),
    d.channels.map(c => h('div', {class: 'card'}, cardHead(c.name, h('span', {class: c.ready ? 'pill ok' : 'pill'}, c.ready ? 'Ready' : 'Not set up'), c.ready ? test(c) : null),
      c.ready ? h('p', {}, `Sends to ${c.to}.`) : null,
      c.id == 'telegram' ? telegram() : c.id == 'push' ? app() : c.id == 'browser' ? browser() : c.key ? address(c) : null)));
  return [root];
};
