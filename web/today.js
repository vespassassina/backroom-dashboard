// Today: the home page. What needs you, the house at a glance, quick actions and links.
const TODAY = {open: null, all: false};   // finding shown in full; every conversation listed
const FINDING_ICONS = [['approval:', 'assist'], ['alert:', 'alert'], ['env:', 'lab'], ['health', 'alert'],
  ['disk', 'disk'], ['unit:', 'log'], ['run:', 'action']];
const findingIcon = f => (FINDING_ICONS.find(([p]) => f.id.startsWith(p)) || [0, 'today'])[1];
const SNOOZE = [[1, 'Remind me tomorrow'], [7, 'Remind me in a week']];
let homeTimer;

views.Today = async () => {
  const [d, cat] = await Promise.all([api('today'), api('actions')]);
  const names = Object.fromEntries(cat.actions.map(a => [a.id, a.name]));
  const f = d.findings;
  badge(f.length);
  const now = new Date(), hour = now.getHours();
  const hello = hour < 5 ? 'Good night' : hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
  const words = ['', 'One thing needs you', 'Two things need you', 'Three things need you', 'Four things need you'];
  const head = h('div', {class: 'hello ' + (!f.length ? 'ok' : f.some(x => x.severity == 'bad') ? 'bad' : 'warn')},
    icon(f.length ? 'today' : 'check'),
    h('div', {}, h('h2', {}, f.length ? words[f.length] || `${f.length} things need you` : 'All quiet'),
      h('small', {}, `${hello} · ${now.toLocaleDateString('en-GB', {weekday: 'long', day: 'numeric', month: 'long'})}`)));
  const needs = f.map(x => {
    const open = TODAY.open == x.id || x.ask;   // a waiting question shows its buttons at once
    return h('section', {class: 'need ' + x.severity},
      h('button', {type: 'button', class: 'need-head', 'aria-expanded': open ? 'true' : 'false',
        onclick: () => { TODAY.open = TODAY.open == x.id ? null : x.id; show('Today') }},
        icon(findingIcon(x)), h('b', {}, x.title), h('small', {}, x.detail)),
      open ? findingBody(x, names) : null);
  });
  const quick = d.quick.length ? d.quick.map(id => cat.actions.find(a => a.id == id)).filter(Boolean) : cat.actions.slice(0, 5);
  return [head, needs, houseTiles(), trendTiles(), networkTiles(),
    h('h2', {class: 'sec'}, 'Do'), h('div', {class: 'quick'}, quick.map(a =>
      h('button', {type: 'button', class: 'btn', onclick: () => openAction(a.id)}, icon(a.icon), a.name))),
    openLinks()];
};

// What has been said and done: the conversations, and what ran by itself.
views.Recent = async () => {
  const [cat, runs, chats] = await Promise.all([api('actions'), api('runs').catch(() => ({runs: []})), api('chat/sessions').catch(() => [])]);
  const names = Object.fromEntries(cat.actions.map(a => [a.id, a.name]));
  return h('div', {class: 'home-two'},
    h('section', {class: 'card'}, recentChats(chats)),
    h('section', {class: 'card'}, h('h2', {}, 'Done by itself'),
      runs.runs.length ? runs.runs.slice(0, 20).map(r => runRow(r, names[r.action] || r.action)) : h('p', {class: 'dim'}, 'Nothing has run yet.')));
};

// One tile: a label, the value and a line under it. It opens the page that says more.
function tile(label, value, note, state, page) {
  return h(page ? 'button' : 'div', {type: page ? 'button' : null, class: 'tile ' + (state || ''), onclick: page ? () => show(page) : null},
    h('small', {}, label), h('b', {}, value), h('small', {}, note || ' '));
}

// The house now. The energy numbers and the machines arrive separately and fill in as they do.
function houseTiles() {
  const power = h('div', {class: 'tiles'}), machines = h('div', {class: 'tiles'});
  const watts = w => w == null ? '–' : Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(1)} kW` : `${Math.round(w)} W`;
  const empty = h('p', {class: 'dim'}, 'Nothing to watch yet: add nodes, devices or sensors to config.toml.');
  empty.hidden = true;
  const got = {};
  const hint = (part, n) => { got[part] = n; empty.hidden = !(got.house === 0 && got.env === 0) };
  const energy = d => {
    const t = [];
    if ('power_w' in d) t.push(tile(d.power_w < 0 ? 'Sending to grid' : 'Power now', watts(d.power_w == null ? null : Math.abs(d.power_w)), 'from the grid meter', d.power_w > 4000 ? 'warn' : ''));
    if ('cost_eur' in d) t.push(tile('Cost today', d.cost_eur == null ? '–' : `${d.currency} ${d.cost_eur.toFixed(2)}`, 'grid import'));
    if ('peak_w' in d) t.push(tile('Peak', watts(d.peak_w), 'demand this month'));
    put(power, ...t);
    hint('house', t.length);
  };
  const lab = d => {
    const guests = d.hosts.flatMap(x => x.guests), boxes = guests.flatMap(g => g.containers).filter(c => c.state != 'off');
    const bad = list => list.filter(x => x.state == 'bad');
    const count = (label, list, page) => tile(label, `${list.length - bad(list).length} of ${list.length}`,
      bad(list).length ? bad(list).map(x => x.name).join(', ') : 'all up', bad(list).length ? 'bad' : 'ok', page);
    const t = d.hosts.length ? [count('Hosts and guests', [...d.hosts, ...guests], 'Environment'), count('Containers', boxes, 'Environment')] : [];
    for (const x of d.devices.filter(v => v.tile))
      t.push(tile(x.name, x.state == 'ok' ? 'On' : 'Off', x.note, x.state == 'bad' ? 'bad' : x.state == 'ok' ? 'ok' : '', 'Machines'));
    put(machines, ...t);
    hint('env', t.length);
  };
  const draw = () => {
    api('house').then(energy).catch(() => put(power, h('p', {class: 'bad'}, 'The house numbers could not be read.')));
    api('env').then(lab).catch(() => put(machines, h('p', {class: 'bad'}, 'The machines could not be read.')));
  };
  clearInterval(homeTimer);
  homeTimer = setInterval(() => { if (view != 'Today') return clearInterval(homeTimer); draw() }, 30000);
  draw();
  return [h('h2', {class: 'sec'}, 'House now'), power, machines, empty];
}

// The line of one series, stretched to its box. The scale is its own range, never narrower than a few units,
// so a figure that only wobbles stays a flat line.
function spark(points, cls) {
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg'), line = document.createElementNS(NS, 'polyline');
  const t0 = points[0][0], span = points[points.length - 1][0] - t0 || 1, v = points.map(p => p[1]);
  const low = Math.min(...v), room = Math.max(Math.max(...v) - low, 4);
  svg.setAttribute('viewBox', '0 0 100 30'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', cls || 'spark');
  svg.setAttribute('aria-hidden', 'true');
  line.setAttribute('points', points.map(([t, y]) => `${(100 * (t - t0) / span).toFixed(1)},${(28 - 26 * (y - low) / room).toFixed(1)}`).join(' '));
  svg.append(line); return svg;
}

const trendValue = (v, unit) => unit == '%' ? `${Math.round(v)} %` : unit == 'offline' ? `${Math.round(v)} offline` : `${Math.round(v)} ${unit}`;

// Thirty days of one series, with its lowest and highest.
async function openTrend(t) {
  const box = h('div', {}, h('p', {class: 'dim'}, 'Reading…'));
  sheet(t.label, box);
  try {
    const {points} = await api('trends/series?name=' + encodeURIComponent(t.series));
    const v = points.map(p => p[1]), day = s => new Date(s * 1000).toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});
    put(box, t.note ? h('p', {class: 'bad'}, t.note) : null, points.length < 2 ? h('p', {class: 'dim'}, 'Not enough figures yet for a line.') : [
      spark(points, 'spark long'), h('p', {class: 'dim spread'}, h('span', {}, day(points[0][0])), h('span', {}, day(points[points.length - 1][0]))),
      h('p', {}, `Now ${trendValue(t.value, t.unit)} · lowest ${trendValue(Math.min(...v), t.unit)} · highest ${trendValue(Math.max(...v), t.unit)}`)]);
  } catch (e) { put(box, h('p', {class: 'bad'}, e.message)) }
}

// The last week of what matters, one tile each.
function trendTiles() {
  const box = h('div', {class: 'tiles'}), title = h('h2', {class: 'sec', hidden: true}, 'The last 7 days');
  api('trends').then(d => {
    title.hidden = !d.tiles.length;
    put(box, d.tiles.map(t => h('button', {type: 'button', class: 'tile ' + t.state, title: t.note || null, onclick: () => openTrend(t)},
      h('small', {}, t.label), h('b', {}, trendValue(t.value, t.unit)), t.points.length > 1 ? spark(t.points) : h('small', {class: 'dim'}, 'collecting'))));
  }).catch(() => { title.hidden = false; put(box, h('p', {class: 'bad'}, 'The trends could not be read.')) });
  return [title, box];
}

// Network security from UniFi and the Cloudflare tunnel. The server asks them every 5 minutes.
function networkTiles() {
  const box = h('div', {class: 'tiles'});
  const part = h('div', {}, h('h2', {class: 'sec'}, 'Network and tunnel'), box);
  part.hidden = true;
  const labels = ['Intrusion protection', 'Open ports', 'Network devices', 'Internet', 'Tunnel', 'Outside login'];
  api('network').then(d => {
    const u = d.unifi, unread = 'UniFi not read';
    const mode = {ips: 'Blocking', ids: 'Detect only', off: 'Off'};
    const unifi = () => [
      u ? tile(labels[0], mode[u.ips] || 'Unknown', u.critical ? `${u.critical} critical alert(s)` : u.rules ? `${u.rules} rules` : '', u.ips == 'ips' && !u.critical ? 'ok' : 'bad') : tile(labels[0], '–', unread),
      u?.ports ? tile(labels[1], u.ports.length ? String(u.ports.length) : 'None', u.ports.join(', ') || 'from the internet', u.ports.length ? 'warn' : 'ok') : tile(labels[1], '–', unread),
      u ? tile(labels[2], `${u.devices - u.offline.length} of ${u.devices}`, u.offline.length ? `${u.offline.join(', ')} offline` : u.updates ? `${u.updates} to update` : 'up to date', u.offline.length || u.updates ? 'warn' : 'ok') : tile(labels[2], '–', unread),
      u?.uptime != null ? tile(labels[3], `${u.uptime} %`, 'uptime', u.uptime < 99 ? 'warn' : 'ok') : tile(labels[3], '–', unread)];
    const t = [
      ...(d.has.unifi ? unifi() : []),
      d.has.tunnel ? tile(labels[4], d.tunnel == null ? '–' : d.tunnel ? 'Up' : 'Down', 'Cloudflare', d.tunnel == null ? '' : d.tunnel ? 'ok' : 'bad') : null,
      d.has.gate ? tile(labels[5], {on: 'Guarded', off: 'Not guarded', down: 'Down'}[d.gate] || '–', d.gate == 'off' ? 'check Cloudflare Access' : 'Cloudflare Access', d.gate == 'on' ? 'ok' : d.gate ? 'bad' : '') : null,
    ].filter(Boolean);
    put(box, ...t);
    part.hidden = !t.length;
  }).catch(() => { part.hidden = false; put(box, h('p', {class: 'bad'}, 'The network status could not be read.')) });
  return part;
}

// The web pages of the home, coloured by group.
function openLinks() {
  return later('env', d => !d.services.length ? [] : [h('h2', {class: 'sec'}, 'Open'), h('div', {class: 'open-links'}, d.services.map(l =>
    h('a', {class: GROUP_CLASS[l.group] || '', href: l.url, target: '_blank', rel: 'noopener noreferrer', title: l.note}, l.name)))]);
}

// The newest conversations; picking one reopens it in the chat panel. Automatic runs only show with all of them.
function recentChats(chats) {
  const own = chats.filter(r => !r.auto), list = TODAY.all ? chats : own.slice(0, 8);
  const today = new Date().toLocaleDateString('sv');
  return [h('h2', {}, 'Conversations'),
    list.length ? list.map(r => {
      const id = r.id.split('/').pop().replace('.jsonl', ''), title = r.title.split('\n')[0];
      return h('button', {type: 'button', class: 'recent', onclick: () => openChat && openChat(id, title)},
        h('span', {}, title), h('small', {class: 'dim'}, r.when.startsWith(today) ? r.when.slice(11) : r.when.slice(5, 10)));
    }) : h('p', {class: 'dim'}, 'No conversations yet.'),
    chats.length > 8 || own.length < chats.length ? h('button', {type: 'button', class: 'link', onclick: () => { TODAY.all = !TODAY.all; show('Recent') }},
      TODAY.all ? 'Show fewer' : `Show all (${chats.length})`) : null];
}

function findingBody(f, names) {
  const answer = (allow, e) => async () => {
    e.currentTarget.parentNode.querySelectorAll('button').forEach(b => { b.disabled = true });
    try { await api('chat/answer', {id: f.ask.sid, ask: f.ask.qid, allow}); say(allow ? 'Allowed.' : 'Denied.') } catch (x) {}
    show('Today');
  };
  const snooze = async days => {
    try { await api('today/snooze', {id: f.id, days}); say(days == 1 ? 'Back tomorrow.' : 'Back in a week.') } catch (x) {}
    TODAY.open = null; show('Today');
  };
  return h('div', {class: 'need-body'},
    f.ask && h('div', {class: 'btns'},
      h('button', {type: 'button', class: 'btn go', onclick: e => answer(true, e)()}, 'Allow'),
      h('button', {type: 'button', class: 'btn', onclick: e => answer(false, e)()}, 'Deny')),
    f.actions.length ? h('div', {class: 'btns'}, f.actions.map(id => btn(names[id] || id, () => openAction(id), f.actions[0] == id ? 'main' : '', 'play'))) : null,
    h('div', {class: 'btns'}, SNOOZE.map(([days, label]) => btn(label, () => snooze(days), 'quiet')),
      f.ask ? btn('Ask Claude about this', () => askClaude(`About this finding: ${f.title}. `), 'quiet', 'assist')
        : explainButton({finding: f.id})));
}

function runRow(r, name) {
  return h('div', {class: 'row run'}, h('span', {class: 'time'}, clock(r.started)),
    h('div', {class: 'grow'}, h('b', {}, name), h('small', {class: 'dim'}, runLine(r))),
    pill(r.status == 'ok' ? 'Fine' : STATUS[r.status] || r.status, r.status == 'ok' ? 'ok' : 'bad'));
}

// The count in the menu, polled so it stays right while another page is open.
function startBadge() {
  clearInterval(badgeTimer);
  const poll = () => api('today').then(d => badge(d.findings.length)).catch(() => {});
  poll(); badgeTimer = setInterval(poll, 30000);
}
