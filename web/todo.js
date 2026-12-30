// To do: tasks, fixes and reviews. Run opens a chat on the item; a small model reviews the list every night.
const TODO = {done: false, q: '', kind: '', sort: localStorage.getItem('todo.sort') || 'fixes first'};
const KIND_ORDER = {fix: 0, review: 1, task: 2};
const rank = i => ({high: 0, low: 2})[i.priority] ?? 1;
const TODO_SORTS = {
  'fixes first': (a, b) => rank(a) - rank(b) || KIND_ORDER[a.kind] - KIND_ORDER[b.kind] || a.added - b.added,
  newest: (a, b) => b.added - a.added,
  oldest: (a, b) => a.added - b.added,
  title: (a, b) => a.title.localeCompare(b.title),
};

const HOW_TEXT = {normal: 'follow my Claude settings', ask: 'ask me before every command', plan: 'plan only, change nothing'};
const AREAS = ['', 'Home Assistant', 'Proxmox', 'Docker', 'NAS', 'Network', 'Media', 'Energy', 'Backroom', 'Other'];
const MODEL_TEXT = {'': 'my default model', haiku: 'Haiku (quick)', sonnet: 'Sonnet', opus: 'Opus', fable: 'Fable'};

// The popup for a new item. Every dropdown ends up in the instruction Claude gets, or in how its chat runs.
async function newTodo(done) {
  const [projects, machines] = await Promise.all([api('projects').catch(() => ({projects: []})), api('machines').catch(() => ({machines: []}))]);
  const pick = (label, options) => h('select', {'aria-label': label}, options.map(([v, t]) => h('option', {value: v}, t)));
  const field = (label, control) => h('label', {}, label, control);
  const f = {
    title: h('input', {required: true, maxlength: 120, placeholder: 'Something to do', 'aria-label': 'Title'}),
    detail: h('textarea', {rows: 5, maxlength: 4000, placeholder: 'What is wrong or wanted, where to look, what you already tried', 'aria-label': 'Details'}),
    done_when: h('textarea', {rows: 2, maxlength: 600, placeholder: 'How to tell it is finished (optional)', 'aria-label': 'Done when'}),
    kind: pick('Kind', ['task', 'fix', 'review'].map(k => [k, k])),
    priority: pick('Priority', ['normal', 'high', 'low'].map(k => [k, k])),
    project: pick('Project', [['', 'none'], ...projects.projects.filter(p => !p.hidden).map(p => [p.name.toLowerCase(), p.name]).sort((a, b) => a[1].localeCompare(b[1]))]),
    machine: pick('Machine', [['', 'any'], ...[...new Set(machines.machines.map(m => m.name))].sort().map(n => [n, n])]),
    area: pick('Area', AREAS.map(a => [a, a || 'any'])),
    how: pick('How it may work', Object.entries(HOW_TEXT)),
    model: pick('Model', Object.entries(MODEL_TEXT)),
  };
  const add = async e => {
    e.preventDefault();
    try { await api('todo/add', Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]))) } catch (x) { return }
    touched = false; d.close(); say('Added.'); done();
  };
  const d = sheet('New to-do', h('form', {class: 'todoform', onsubmit: add},
    field('Title', f.title), field('Details', f.detail), field('Done when', f.done_when),
    h('div', {class: 'fields'}, field('Kind', f.kind), field('Priority', f.priority), field('Project', f.project),
      field('Machine', f.machine), field('Area', f.area), field('How it may work', f.how), field('Model', f.model)),
    h('div', {class: 'btns'}, h('button', {type: 'submit', class: 'btn go'}, 'Add'), btn('Cancel', () => d.close()))));
  f.title.focus();
}

let todoTimer;
views['To do'] = async () => {
  clearInterval(todoTimer);
  const d = await api('todo');
  const redraw = () => show('To do');
  const act = (path, body, text) => async () => { try { await api(path, body); if (text) say(text) } catch (x) { return } redraw() };
  const remove = i => confirm(`Delete "${i.title}"?`) && (act('todo/delete', {id: i.id})(), true);
  // Run explains itself first: what, by whom and how. Nothing starts before Confirm.
  const run = i => async () => {
    let p;
    try { p = await api(`todo/plan?id=${i.id}`) } catch (x) { return }
    const go = btn('Confirm', async () => {
      go.disabled = true;
      try { const r = await api('todo/run', {id: i.id}); d.close(); openChat(r.id, r.title); say('Started in the chat.') } catch (x) {}
      redraw();
    }, 'go');
    const d = sheet(`Run: ${i.title}`,
      h('h3', {}, 'What'), h('p', {class: 'lines'}, i.detail || i.title),
      h('details', {}, h('summary', {}, 'The exact instruction Claude gets'), h('pre', {class: 'prompt'}, p.prompt)),
      h('h3', {}, 'Who'), h('p', {}, `Claude Code on this machine, as the Backroom user, with ${MODEL_TEXT[p.model]}.`),
      h('h3', {}, 'How'), h('p', {}, `A new chat opens with that instruction${p.folder ? ' in ' + p.folder : ''}. Claude checks the current state first, then works, and you can follow and answer there.`),
      p.unasked.length ? h('p', {class: 'warn'}, `Your Claude settings let it ${p.unasked.join(' and ')} without asking. Only the instruction tells it to ask first.`)
        : h('p', {}, {plan: 'Plan only: it can read and propose, not change.', ask: 'It asks you on the page before every command.'}[p.how]
          || 'It asks you on the page before anything your settings do not already allow.'),
      h('div', {class: 'btns'}, go, btn('Cancel', () => d.close()), btn('Delete task', () => remove(i) && d.close(), 'quiet del')));
  };
  const meta = i => [i.project, i.machine, i.area, i.how && i.how != 'normal' ? HOW_TEXT[i.how] : '', i.model ? MODEL_TEXT[i.model] : ''].filter(Boolean).join(' · ');
  const card = i => h('section', {class: 'card'},
    h('div', {class: 'row'}, pill(i.kind, i.kind == 'fix' ? 'bad' : i.status == 'done' ? 'ok' : ''),
      i.priority && i.priority != 'normal' ? pill(`${i.priority} priority`, i.priority == 'high' ? 'bad' : '') : null,
      h('b', {class: 'grow'}, i.title), h('small', {class: 'dim'}, `${i.source == 'review' ? 'from the review, ' : ''}${when(i.added).slice(0, 10)}`)),
    i.detail ? h('p', {class: 'lines'}, i.detail) : null,
    i.done_when ? h('p', {class: 'lines'}, `Done when: ${i.done_when}`) : null,
    meta(i) ? h('p', {}, h('small', {class: 'dim'}, meta(i))) : null,
    i.note ? h('p', {class: 'warn'}, i.note) : null,
    h('div', {class: 'btns'},
      i.running ? h('button', {type: 'button', class: 'btn running', disabled: true}, 'Running')
        : i.status == 'open' ? btn(i.session ? 'Run again' : 'Run', run(i), 'main', 'play') : null,
      i.session ? btn('Open chat', () => openChat(i.session, i.title), '', 'assist') : null,
      i.status == 'open' ? btn('Done', act('todo/status', {id: i.id, status: 'done'}), '', 'check')
        : btn('Reopen', act('todo/status', {id: i.id, status: 'open'})),
      btn('Delete', () => remove(i), 'quiet del')));
  const box = h('div', {});
  const draw = () => {
    const match = i => (!TODO.kind || i.kind == TODO.kind)
      && `${i.title} ${i.detail || ''} ${i.note || ''} ${meta(i)} ${i.done_when || ''}`.toLowerCase().includes(TODO.q.toLowerCase());
    const found = d.items.filter(match), sort = TODO_SORTS[TODO.sort] || TODO_SORTS['fixes first'];
    const open = found.filter(i => i.status == 'open').sort(sort);
    const done = found.filter(i => i.status == 'done').sort(TODO.sort == 'fixes first' ? (a, b) => b.done - a.done : sort);
    put(box, open.length ? open.map(card) : h('p', {class: 'dim'}, TODO.q || TODO.kind ? 'Nothing matches.' : 'Nothing to do.'),
      done.length ? h('button', {type: 'button', class: 'btn quiet', onclick: () => { TODO.done = !TODO.done; draw() }},
        TODO.done ? 'Hide finished' : `Show finished (${done.length})`) : null,
      TODO.done ? done.map(card) : null);
  };
  const search = h('input', {placeholder: 'Filter to-dos', 'aria-label': 'Filter to-dos', class: 'grow', value: TODO.q, oninput: e => { TODO.q = e.target.value; draw() }});
  const only = h('select', {'aria-label': 'Kind shown', onchange: e => { TODO.kind = e.target.value; draw() }},
    ['', 'fix', 'review', 'task'].map(k => h('option', {value: k, selected: k == TODO.kind}, k ? `only ${k}` : 'all kinds')));
  const order = h('select', {'aria-label': 'Sort by', onchange: e => { TODO.sort = e.target.value; localStorage.setItem('todo.sort', TODO.sort); draw() }},
    Object.keys(TODO_SORTS).map(k => h('option', {value: k, selected: k == TODO.sort}, `Sort: ${k}`)));
  draw();
  // While something runs, read the list again until it finishes, so the agent's changes show by themselves.
  todoTimer = setInterval(async () => {
    if (view != 'To do') return clearInterval(todoTimer);
    if (!d.items.some(i => i.running)) return;
    try { d.items = (await api('todo')).items } catch (x) { return }
    draw();
  }, 3000);
  const r = d.review;
  return [
    h('div', {class: 'row'}, h('small', {class: 'dim grow'}, !r ? 'Not reviewed yet. It runs every night at midnight.'
      : `Last review ${when(r.at)}: ${r.ok ? `${r.added} added, ${r.closed} closed. ${r.note}` : 'failed. ' + r.note}`),
      btn('Review now', act('todo/review', {}, 'Reviewing. This takes a minute.'), '', 'history')),
    h('div', {class: 'row'}, search, only, order, btn('New to-do', () => newTodo(redraw), 'go')), box];
};
