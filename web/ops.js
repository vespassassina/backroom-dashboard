// Operations: the alert inbox.
const ago = t => new Date(t * 1000).toLocaleString('sv').slice(0, 16);

// The server gathers the context and starts the chat; the page only says which alert.
function explainButton(which) {
  return btn('Explain this', async e => {
    const b = e.currentTarget; b.disabled = true; say('Gathering the context…');
    try { const r = await api('alerts/explain', which); openChat(r.id, r.title) } catch (x) {}
    b.disabled = false;
  }, 'quiet', 'assist');
}

// A found device: put it on the map, or say whose it is. Used by the Alerts and Network pages.
function deviceButtons(d, f, done) {
  const decide = verdict => async () => {
    if (verdict == 'notmine') alert('Not yours? ' + f.not_mine + ` Its hardware address is ${d.mac}.`);
    try { await api('discovery/decide', {mac: d.mac, verdict}); say(verdict == 'mine' ? 'Noted as yours.' : 'Noted.') } catch (x) {}
    done();
  };
  return [btn('Add to map', () => addDevice(d, f, done), 'go'), btn("It's mine", decide('mine'), 'quiet'),
    d.status == 'notmine' ? null : btn('Not mine', decide('notmine'), 'quiet')];
}

function addDevice(d, f, done) {
  const name = h('input', {required: true, maxLength: 60, value: d.name || d.maker || ''});
  const type = h('select', {}, f.types.map(t => h('option', {value: t}, NET_NAMES[t])));
  type.value = 'device';
  const under = h('select', {}, h('option', {value: ''}, 'Nothing (pick later)'), f.nodes.map(n => h('option', {value: n.id}, n.name)));
  under.value = d.under;
  const dlg = sheet('Add to the map', h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try { await api('discovery/add', {mac: d.mac, name: name.value, type: type.value, under: under.value}) } catch (x) { return }
    dlg.close(); say('Added.'); done();
  }}, h('label', {}, 'Name', name), h('label', {}, 'Type', type), h('label', {}, 'Connected to', under),
    h('small', {class: 'dim'}, [d.ip, d.mac, d.suggestion].filter(Boolean).join(' · ')),
    h('div', {class: 'btns'}, btn('Cancel', () => dlg.close()), h('button', {class: 'go'}, 'Add'))));
  name.focus();
}

views.Alerts = async () => {
  const d = await api('alerts');
  const f = d.open.some(a => a.mac) ? await api('discovery') : null;
  const snooze = (a, days) => async () => {
    try { await api('alerts/snooze', {id: a.id, days}); say(days == 1 ? 'Back tomorrow.' : 'Back in a week.') } catch (x) {}
    show('Alerts');
  };
  const state = a => a.state == 'snoozed' ? pill(`Snoozed to ${ago(a.snoozed_until)}`, '') :
    pill({bad: 'Problem', warn: 'Warning', info: 'Note'}[a.severity], a.severity == 'bad' ? 'bad' : '');
  const row = a => h('section', {class: 'need ' + a.severity}, h('div', {class: 'need-body'},
    h('div', {class: 'row'}, h('b', {class: 'grow'}, a.title), state(a)),
    a.detail && h('p', {}, a.detail),
    h('small', {class: 'dim'}, `Since ${ago(a.first)} · from ${a.sources.join(', ')}`),
    a.mac && f && f.found.some(x => x.mac == a.mac) ? h('div', {class: 'btns'}, deviceButtons(f.found.find(x => x.mac == a.mac), f, () => show('Alerts'))) : null,
    h('div', {class: 'btns'}, SNOOZE.map(([days, label]) => btn(label, snooze(a, days), 'quiet')),
      btn('What changed', () => openTimeline(a), 'quiet'), explainButton({id: a.id}))));
  return [cardHead('Open'), d.open.length ? d.open.map(row) : h('p', {class: 'empty'}, 'Nothing is wrong.'),
    h('h2', {class: 'sec'}, 'Resolved'), d.past.length ? h('div', {class: 'scroll'}, h('table', {},
      h('tr', {}, h('th', {}, 'Ended'), h('th', {}, 'Began'), h('th', {}, 'What')),
      d.past.map(a => h('tr', {}, h('td', {class: 'when'}, ago(a.resolved)), h('td', {class: 'when'}, ago(a.first)), h('td', {}, h('button', {type: 'button', class: 'btn quiet', title: 'What changed then', onclick: () => openTimeline(a)}, a.title))))))
      : h('p', {class: 'empty'}, 'Nothing yet.')];
};
