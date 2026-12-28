// To do: tasks, fixes and reviews. Run opens a chat on the item; a small model reviews the list every night.
const TODO = {done: false};

views['To do'] = async () => {
  const d = await api('todo');
  const redraw = () => show('To do');
  const act = (path, body, text) => async () => { try { await api(path, body); if (text) say(text) } catch (x) { return } redraw() };
  const title = h('input', {placeholder: 'Something to do', 'aria-label': 'Title', required: true, class: 'grow'});
  const detail = h('input', {placeholder: 'Details (optional)', 'aria-label': 'Details', class: 'grow'});
  const kind = h('select', {'aria-label': 'Kind'}, ['task', 'fix', 'review'].map(k => h('option', {value: k}, k)));
  const add = async e => {
    e.preventDefault();
    try { await api('todo/add', {title: title.value, detail: detail.value, kind: kind.value}) } catch (x) { return }
    touched = false; redraw();
  };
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
      h('h3', {}, 'What'), h('p', {}, i.detail || i.title),
      h('details', {}, h('summary', {}, 'The exact instruction Claude gets'), h('pre', {class: 'prompt'}, p.prompt)),
      h('h3', {}, 'Who'), h('p', {}, 'Claude Code on this machine, as the Backroom user, with your default model.'),
      h('h3', {}, 'How'), h('p', {}, 'A new chat opens with that instruction. Claude checks the current state first, then works, and you can follow and answer there.'),
      p.unasked.length ? h('p', {class: 'warn'}, `Your Claude settings let it ${p.unasked.join(' and ')} without asking. Only the instruction tells it to ask first.`)
        : h('p', {}, 'It asks you on the page before anything your settings do not already allow.'),
      h('div', {class: 'btns'}, go, btn('Cancel', () => d.close()), btn('Delete task', () => remove(i) && d.close(), 'quiet del')));
  };
  const card = i => h('section', {class: 'card'},
    h('div', {class: 'row'}, pill(i.kind, i.kind == 'fix' ? 'bad' : i.status == 'done' ? 'ok' : ''),
      h('b', {class: 'grow'}, i.title), h('small', {class: 'dim'}, `${i.source == 'review' ? 'from the review, ' : ''}${when(i.added).slice(0, 10)}`)),
    i.detail ? h('p', {}, i.detail) : null,
    i.note ? h('p', {class: 'warn'}, i.note) : null,
    h('div', {class: 'btns'},
      i.status == 'open' ? btn(i.session ? 'Run again' : 'Run', run(i), 'main', 'play') : null,
      i.session ? btn('Open chat', () => openChat(i.session, i.title), '', 'assist') : null,
      i.status == 'open' ? btn('Done', act('todo/status', {id: i.id, status: 'done'}), '', 'check')
        : btn('Reopen', act('todo/status', {id: i.id, status: 'open'})),
      btn('Delete', () => remove(i), 'quiet del')));
  const order = {fix: 0, review: 1, task: 2};
  const open = d.items.filter(i => i.status == 'open').sort((a, b) => order[a.kind] - order[b.kind] || a.added - b.added);
  const done = d.items.filter(i => i.status == 'done').sort((a, b) => b.done - a.done);
  const r = d.review;
  return [
    h('div', {class: 'row'}, h('small', {class: 'dim grow'}, !r ? 'Not reviewed yet. It runs every night at midnight.'
      : `Last review ${when(r.at)}: ${r.ok ? `${r.added} added, ${r.closed} closed. ${r.note}` : 'failed. ' + r.note}`),
      btn('Review now', act('todo/review', {}, 'Reviewing. This takes a minute.'), '', 'history')),
    h('form', {class: 'row', onsubmit: add}, title, detail, kind, h('button', {type: 'submit', class: 'btn go'}, 'Add')),
    open.length ? open.map(card) : h('p', {class: 'dim'}, 'Nothing to do.'),
    done.length ? h('button', {type: 'button', class: 'btn quiet', onclick: () => { TODO.done = !TODO.done; redraw() }},
      TODO.done ? 'Hide finished' : `Show finished (${done.length})`) : null,
    TODO.done ? done.map(card) : null];
};
