// Actions: big keys that run fixed scripts, the sheet for one action, the Runs page and the search box.

views.Actions = async () => {
  const d = await api('actions');
  const groups = [...new Set(d.actions.map(a => a.group))];
  return [h('p', {class: 'dim'}, 'Buttons in front of your scripts. None of them uses AI.'),
    groups.map(g => [h('h2', {class: 'sec'}, g), h('div', {class: 'keys'},
      d.actions.filter(a => a.group == g).map(keyBtn))])];
};

const liveLine = a => a.running ? 'Running now' : a.last ? `${STATUS[a.last.status] || a.last.status}, ${when(a.last.started)}` : 'Not run yet';
// The colour says what pressing it does: see RISK.
function keyBtn(a) {
  return h('button', {type: 'button', class: 'key ' + a.risk, onclick: () => openAction(a.id)},
    icon(a.icon), h('span', {class: 'key-name'}, a.name, h('small', {}, liveLine(a))));
}

// One action: what it is, Run (asks first when it changes or switches power), live output, earlier runs,
// and the way to make it a schedule.
async function openAction(id, done) {
  const [cat, ways] = await Promise.all([api('actions'), api('notify')]);
  const a = cat.actions.find(x => x.id == id);
  if (!a) return say('No such action.');
  let runId = null, alive = true;
  const out = h('pre', {class: 'out', 'aria-live': 'polite'}, 'No run yet.');
  const status = h('p', {class: 'soft', role: 'status'});
  const earlier = h('div', {class: 'list-plain'});
  const pick = a.input ? h('select', {'aria-label': 'Input'}, a.input.values.map(v => h('option', {value: v}, v))) : null;
  const runBtn = btn('Run now', () => {
    if (a.risk == 'look') return doRun(false);
    confirmRow.hidden = false; runBtn.hidden = true;
  }, 'main', 'play');
  const confirmRow = h('div', {class: 'confirm', hidden: true},
    h('p', {}, a.risk == 'power' ? 'This restarts or switches power. Run it now?' : 'This changes something. Run it now?'),
    h('div', {class: 'btns'}, btn('Yes, run it', () => { confirmRow.hidden = true; doRun(true) }, 'go'),
      btn('Cancel', () => { confirmRow.hidden = true; runBtn.hidden = false }, 'quiet')));

  // Where a scheduled run sends its result.
  const tick = (value, label, off) => h('label', {class: 'tick'}, h('input', {type: 'checkbox', value, disabled: off}), label);
  const sends = ways.channels.map(c => tick(c.id, c.ready ? c.name : `${c.name} (set up under Settings, Messaging)`, !c.ready));
  const onlyBad = tick('bad', 'Only when something is wrong');
  const chosen = () => sends.map(l => l.firstChild).filter(x => x.checked).map(x => x.value);
  const doRun = async confirmed => {
    const body = {id: a.id};
    if (pick) body.input = pick.value;
    if (confirmed) body.confirm = true;
    try { runId = (await api('actions/run', body)).run.id } catch (x) { return }
    out.textContent = ''; runBtn.disabled = true;
    follow();
  };
  const follow = async () => {
    while (alive && runId) {
      let r;
      try { r = (await api('runs?id=' + runId)).run } catch (x) { return }
      if (!alive) return;
      out.textContent = r.output || (r.status == 'running' ? 'Waiting for output.' : '(no output)');
      status.textContent = runLine(r) + (r.bad ? '. The output looks wrong.' : '');
      if (r.status != 'running') { runBtn.disabled = false; refreshEarlier(); return }
      await new Promise(res => setTimeout(res, 1500));
    }
  };
  const refreshEarlier = async () => {
    const all = await api('runs').catch(() => ({runs: []}));
    const mine = all.runs.filter(r => r.action == a.id).slice(0, 5);
    put(earlier, ...(mine.length ? mine.map(r => h('button', {type: 'button', class: 'row-btn', onclick: async () => {
      const x = (await api('runs?id=' + r.id)).run;
      out.textContent = x.output || '(no output)'; status.textContent = runLine(x);
    }}, h('b', {}, when(r.started)), ' ', runLine(r))) : [h('p', {class: 'dim'}, 'No earlier runs.')]));
  };

  if (a.running) { runId = a.running; runBtn.disabled = true; follow() }
  refreshEarlier();
  const d = sheet(a.name, h('p', {}, a.about), h('p', {class: 'risk ' + a.risk}, RISK[a.risk]),
    h('p', {class: 'dim'}, 'Used for: ' + a.for),
    pick && h('label', {class: 'field'}, 'Input', pick),
    h('div', {class: 'btns'}, runBtn), confirmRow, status, out,
    h('h3', {}, 'Earlier runs'), earlier,
    h('h3', {}, 'Schedule it'), h('p', {class: 'dim'}, 'Send the result to:'), h('div', {class: 'ticks'}, sends, onlyBad),
    h('div', {class: 'btns'}, btn('Run on a schedule', () => {
      d.close();
      pendingJob = {name: a.name, kind: 'command', command: scheduleCommand(a, pick && pick.value, chosen(), onlyBad.firstChild.checked)};
      show('Scheduled jobs');
    }, 'quiet', 'auto')));
  d.addEventListener('close', () => { alive = false; if (done) done() });
}

// The command line the job wizard gets: the same run the button makes, with the chosen input.
function scheduleCommand(a, value, send = [], onlyProblems = false) {
  let cmd = `python3 ${a.cli} run ${a.id}`;
  if (value) cmd += ` input=${value}`;
  if (a.risk != 'look') cmd += ' --confirm';
  if (send.length) cmd += ` --send=${send.join(',')}` + (onlyProblems ? ' --only-problems' : '');
  return cmd;
}

views.Runs = async () => {
  const [d, cat] = await Promise.all([api('runs'), api('actions')]);
  const names = Object.fromEntries(cat.actions.map(a => [a.id, a.name]));
  const root = h('div', {}), view = layoutSwitch('runs.layout', () => draw());
  const name = r => names[r.action] || r.action;
  const output = async (r, pane) => {
    const x = (await api('runs?id=' + r.id)).run;
    pane.textContent = (x.output || '(no output)') + '\n\n' + runLine(x);
  };
  const card = r => h('button', {type: 'button', class: 'acard', onclick: () => {
    const pane = h('pre', {}, 'Loading…');
    sheet(name(r), pane).classList.add('wide'); output(r, pane).catch(() => {});
  }}, h('b', {}, name(r)), h('small', {class: 'dim'}, when(r.started)), h('small', {}, runLine(r)));
  const split = () => {
    const pane = h('pre', {}, 'Pick a run to see its output.');
    return h('div', {class: 'split'}, h('div', {class: 'list'}, d.runs.map(r => h('button', {type: 'button', class: 'row-btn', onclick: () => output(r, pane)},
      h('b', {}, when(r.started)), ' ', name(r), h('small', {}, runLine(r))))), pane);
  };
  const draw = () => put(root, h('div', {class: 'row'}, h('span', {class: 'grow dim'}, 'What the buttons and nightly jobs did.'), view.box),
    !d.runs.length ? h('p', {class: 'empty'}, 'No runs yet.') : view.cards() ? h('div', {class: 'agrid'}, d.runs.map(card)) : split());
  draw();
  return [root];
};
