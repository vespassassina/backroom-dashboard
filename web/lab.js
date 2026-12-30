// Lab: the services of the home, and its logical environment as a graph or a list. Loaded after pages.js.
const out = (url, ...kids) => h('a', {href: url, target: '_blank', rel: 'noopener noreferrer'}, ...kids);
const GROUP_CLASS = {Media: 'media', Apps: 'apps', 'Smart home': 'smarthome'};
const GROUP_ORDER = ['Media', 'Apps', 'Smart home', 'Infrastructure'];
const bytesText = b => b >= 2 ** 30 ? `${(b / 2 ** 30).toFixed(1)} GB` : `${Math.round(b / 2 ** 20)} MB`;

// ---- Services ---------------------------------------------------------

let editingServices = false;

views.Services = async () => {
  const root = h('div', {});
  let cards = await api('services'), lab = null, failed = false;
  const reload = async () => { touched = dirty = false; cards = await api('services'); lab = null; draw(); state() };
  const places = () => lab ? [...new Set([...lab.hosts.map(x => x.name), ...lab.hosts.flatMap(x => x.guests.flatMap(g => [g.name, ...g.containers.map(c => c.name)])), ...lab.devices.map(x => x.name)])].sort() : [];
  const groups = list => [...new Set(list.map(s => s.group))].sort((a, b) => (GROUP_ORDER.indexOf(a) + 1 || 99) - (GROUP_ORDER.indexOf(b) + 1 || 99) || a.localeCompare(b));
  const form = s => {
    const field = (label, props, value) => { const i = h('input', {autocapitalize: 'none', ...props, value: value || ''}); return [h('label', {}, label, i), i] };
    const [a, name] = field('Name', {required: true, maxLength: 40, placeholder: 'e.g. Grafana'}, s?.name);
    const [b, url] = field('Address', {required: true, type: 'url', placeholder: 'http://192.168.1.20:3000'}, s?.url);
    const [c, group] = field('Group', {required: true, maxLength: 30, list: 'service-groups'}, s?.group);
    const [e2, note] = field('What it is', {maxLength: 80}, s?.note);
    const [f, runs] = field('Runs in (container, guest or device)', {maxLength: 100, list: 'service-places'}, s?.runs_in);
    const d = sheet(s ? 'Edit ' + s.name : 'Add a service', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      const values = {name: name.value, url: url.value, group: group.value, note: note.value, runs_in: runs.value};
      try { await api(s ? 'services/edit' : 'services/add', s ? {...values, service: s.name} : values) } catch (x) { return }
      d.close(); say(s ? 'Saved.' : 'Added.'); reload();
    }}, a, b, c, e2, f,
      h('datalist', {id: 'service-groups'}, [...new Set([...GROUP_ORDER, ...cards.map(x => x.group)])].map(x => h('option', {value: x}))),
      h('datalist', {id: 'service-places'}, places().map(x => h('option', {value: x}))),
      h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {class: 'go'}, s ? 'Save' : 'Add service'))));
    name.focus();
  };
  const remove = async s => {
    if (!confirm(`Remove ${s.name} from this page? The service itself keeps running.` + (s.builtin ? ' You can put it back here.' : ''))) return;
    await api('services/remove', {name: s.name}); say('Removed.'); reload();
  };
  function draw() {
    const live = new Map((lab?.services || []).map(s => [s.id, s]));
    const card = s => {
      const l = live.get(s.id), state = l?.state || '';
      const why = l?.cause ? `${l.cause} is ${state == 'off' ? 'off' : 'down'}` : state == 'bad' ? 'does not answer' : '';
      return h('div', {class: 'svc'},
        out(s.url, h('span', {class: 'svc-name'}, dot(state), h('b', {}, s.name, ' ↗')),
          h('small', {}, s.note), why ? h('small', {class: state == 'bad' ? 'bad' : ''}, why) : null),
        editingServices ? h('div', {class: 'svc-acts'}, btn('Edit', () => form(s)), btn('Remove', () => remove(s), 'del')) : null);
    };
    const shown = cards.filter(s => !s.removed), gone = cards.filter(s => s.removed);
    put(root,
      cardHead('Services', btn(editingServices ? 'Done' : 'Edit', () => { editingServices = !editingServices; draw() }), btn('Add a service', () => form(), 'go', 'plus')),
      failed ? h('p', {class: 'bad'}, 'The state of the services could not be read.') : !lab ? h('p', {class: 'dim'}, 'Checking what is up…') : null,
      groups(shown).map(name => h('section', {class: GROUP_CLASS[name] || ''}, h('h2', {class: 'sec'}, name),
        h('div', {class: 'links'}, shown.filter(s => s.group == name).map(card)))),
      lab?.hosts.some(x => x.units?.length) ? h('section', {}, h('h2', {class: 'sec'}, 'System services'),
        lab.hosts.flatMap(x => [x, ...x.guests]).filter(x => x.units?.length).map(x => h('div', {class: 'unitrow'}, h('b', {}, x.name),
          h('div', {class: 'chips'}, x.units.map(u => h('span', {class: 'chip', title: u.detail}, dot(u.state), u.name)))))) : null,
      editingServices && gone.length ? h('section', {}, h('h2', {class: 'sec'}, 'Removed'), h('div', {class: 'chips'}, gone.map(s =>
        btn(`Put back ${s.name}`, async () => { await api('services/restore', {name: s.name}); say('Put back.'); reload() })))) : null);
  }
  const state = () => api('env').then(d => { lab = d; failed = false; draw() }).catch(() => { failed = true; draw() });
  const own = () => { if (view != 'Services') return clearInterval(envTimer); if (!document.querySelector('dialog[open]')) state() };
  clearInterval(envTimer); envTimer = setInterval(own, 20000);
  draw(); state();
  return [root];
};

// ---- Environment ------------------------------------------------------

const LEVELS = ['Hosts', 'Guests', 'Stacks', 'Containers'];   // how many steps of containment are open: 0 to 3
const stored = (key, otherwise) => { try { return JSON.parse(localStorage.getItem(key)) ?? otherwise } catch (e) { return otherwise } };
// What is open, where the graph is looked at, and what is selected. Kept in this browser, so a refresh changes nothing.
const env = {mode: stored('lab.mode', 'graph'), open: stored('lab.open', null), at: stored('lab.at', null), sel: null, units: stored('lab.units', [])};

const sum = (list, key) => list.some(x => x[key] != null) ? list.reduce((t, x) => t + (x[key] || 0), 0) : null;
const ratio = (used, max) => used != null && max ? used / max : null;

// Each kind of node has its own icon and colour. The shape differs too, so colour is never the only sign.
const KINDS = {'Lab': ['lab', 'home'], 'Proxmox node': ['node', 'lab'], 'Virtual machine': ['vm', 'pc'],
  'LXC container': ['lxc', 'box'], 'Stack': ['stack', 'layers'], 'Container': ['ct', 'crate'],
};
const kindIcon = kind => h('span', {class: `kind k-${KINDS[kind][0]}`, title: kind}, icon(KINDS[kind][1]));

// The environment as one tree: lab, Proxmox nodes, guests, Compose stacks, containers.
function envTree(d) {
  const node = (id, kind, name, sub, state, data, children = []) => ({id, kind, name, sub, state, data, children,
    cpu: data.cpu ?? null, ram: ratio(data.mem, data.maxmem), disk: ratio(data.disk, data.maxdisk)});
  const hosts = d.hosts.map(n => node('host:' + n.name, 'Proxmox node', n.name, n.ip, n.state, n, [...n.guests.map(g => {
    const box = (c, parent) => node(`${parent}/${c.name}`, 'Container', c.name, c.detail, c.state, c);
    const id = `guest:${g.id}`, stacks = new Map();
    for (const c of g.containers) if (c.stack) stacks.set(c.stack, [...stacks.get(c.stack) || [], c]);
    const inside = [...stacks].sort().map(([name, list]) => {
      const up = list.filter(c => c.state == 'ok').length;
      const state = list.some(c => c.state == 'bad') ? 'bad' : up ? 'ok' : 'off';
      const totals = {cpu: sum(list, 'cpu'), mem: sum(list, 'mem'), maxmem: g.maxmem, disk: sum(list, 'disk'), maxdisk: g.maxdisk};
      return node(`${id}/stack:${name}`, 'Stack', name, `${up} of ${list.length} up`, state, totals, list.map(c => box(c, `${id}/stack:${name}`)));
    });
    return node(id, g.type == 'VM' ? 'Virtual machine' : 'LXC container', g.name, `${g.type} ${g.id}`, g.state, g,
      [...inside, ...g.containers.filter(c => !c.stack).map(c => box(c, id))]);
  })]));
  const all = hosts.every(x => x.state == 'ok');
  return node('lab', 'Lab', 'Lab', `${hosts.length} Proxmox nodes`, all ? 'ok' : 'bad', {}, hosts);
}

const walk = (n, fn, depth = 0, parent = null) => { fn(n, depth, parent); n.children.forEach(c => walk(c, fn, depth + 1, n)) };
// `st` is the state of one graph: what is open and selected, where it is looked at, and its name in this browser.
env.key = 'lab';
const isOpen = (n, st = env) => n.children.length > 0 && !!st.open?.includes(n.id);
// Depth 0 is the lab itself, so level 0 (Hosts) opens only that. Stacks of level 2 are guests open, stacks closed.
function openTo(tree, level) {
  const open = [];
  walk(tree, (n, depth) => { if (depth <= level && n.children.length) open.push(n.id) });
  env.open = open; localStorage.setItem('lab.open', JSON.stringify(open));
}
function toggle(n, st = env) {
  st.open = isOpen(n, st) ? st.open.filter(x => x != n.id) : [...st.open, n.id];
  localStorage.setItem(st.key + '.open', JSON.stringify(st.open));
}
// The system services of a Proxmox node or guest are part of its box, not nodes of their own.
const units = n => (/^(host|guest):/.test(n.id) && n.data.units) || [];
const failed = n => units(n).filter(u => u.state != 'ok').length;
const unitsOpen = (n, st = env) => !!st.units?.includes(n.id);
function toggleUnits(n, st = env) {
  st.units = unitsOpen(n, st) ? st.units.filter(x => x != n.id) : [...st.units || [], n.id];
  localStorage.setItem(st.key + '.units', JSON.stringify(st.units));
}
// How many problems are hidden below a closed node.
const hidden = n => n.children.reduce((t, c) => t + (c.state == 'bad') + failed(c) + hidden(c), 0);

// ---- the graph

const W = 190, HIGH = 46, COL = 236, GAP = 10, BAR = 20, ROW = 15;
// A box with services has a strip to open them, and their table below it when open.
const tall = (n, st) => HIGH + (units(n).length ? BAR + (unitsOpen(n, st) ? units(n).length * ROW + 4 : 0) : 0);

function s(tag, props, ...kids) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith('on')) e[k] = v; else e.setAttribute(k, v);
  }
  e.append(...kids.flat(9).filter(x => x != null && x !== false));
  return e;
}

// Left to right: a column per depth, leaves one under another, a parent in the middle of its children.
function place(tree, st = env) {
  const at = new Map();
  let y = 0;
  const lay = (n, depth) => {
    const kids = isOpen(n, st) ? n.children : [], top = y, first = at.size, high = tall(n, st);
    kids.forEach(c => lay(c, depth + 1));
    let mine = top;
    if (!kids.length) y += high + GAP;
    else {
      const span = y - GAP - top;
      if (high > span) {   // taller than what is behind it: that moves down to stay in the middle
        [...at.values()].slice(first).forEach(p => { p.y += (high - span) / 2 });
        y = top + high + GAP;
      } else mine = Math.max(top, Math.min(top + span - high, (at.get(kids[0].id).y + at.get(kids.at(-1).id).y) / 2));
    }
    at.set(n.id, {x: depth * COL, y: mine, high, node: n, parent: null});
    kids.forEach(c => { at.get(c.id).parent = n.id });
  };
  lay(tree, 0);
  return at;
}

const fitText = (t, n) => t.length > n ? t.slice(0, n - 1) + '…' : t;

// `st.onDrop(from, to)`, when given, is what dragging one node onto another does.
function graph(tree, select, redraw, screen, st = env, kinds = KINDS) {
  const world = s('g', {}), svg = s('svg', {class: 'graph', role: 'group', 'aria-label': st.label || 'Environment graph'}, world);
  const at = place(tree, st);
  const paint = () => {
    const v = st.at || {x: 16, y: 16, k: 1};
    world.setAttribute('transform', `translate(${v.x} ${v.y}) scale(${v.k})`);
  };
  const keep = () => localStorage.setItem(st.key + '.at', JSON.stringify(st.at));
  const fit = () => {
    const box = svg.getBoundingClientRect();
    if (!box.width) return false;
    const xs = [...at.values()], w = Math.max(...xs.map(p => p.x)) + W, high = Math.max(...xs.map(p => p.y + p.high));
    const k = Math.max(.1, Math.min(1.2, (box.width - 24) / w, (box.height - 24) / high));
    st.at = {k, x: Math.max(12, (box.width - w * k) / 2), y: Math.max(12, (box.height - high * k) / 2)};
    paint(); keep(); return true;
  };
  const zoom = (factor, cx, cy) => {
    const v = st.at || {x: 16, y: 16, k: 1}, box = svg.getBoundingClientRect();
    const px = cx ?? box.width / 2, py = cy ?? box.height / 2, k = Math.max(.1, Math.min(2.5, v.k * factor));
    st.at = {k, x: px - (px - v.x) * k / v.k, y: py - (py - v.y) * k / v.k};
    paint(); keep();
  };
  // A node keeps its place on the screen when it opens or closes.
  const flip = (n, change = toggle, focus = n.id) => {
    const was = at.get(n.id), v = st.at || {x: 16, y: 16, k: 1};
    change(n, st);
    const now = place(tree, st).get(n.id);
    st.at = {k: v.k, x: v.x + (was.x - now.x) * v.k, y: v.y + (was.y - now.y) * v.k};
    keep(); redraw(focus);
  };

  for (const p of at.values()) if (p.parent) {
    const a = at.get(p.parent), x1 = a.x + W, y1 = a.y + HIGH / 2, x2 = p.x, y2 = p.y + HIGH / 2, m = (x1 + x2) / 2;
    world.append(s('path', {class: 'edge' + (p.node.state == 'bad' ? ' bad' : ''), d: `M${x1} ${y1}C${m} ${y1} ${m} ${y2} ${x2} ${y2}`}));
  }
  for (const p of at.values()) {
    const n = p.node, open = isOpen(n, st), under = open ? 0 : hidden(n);
    const lines = open ? [] : [['cpu', n.cpu], ['ram', n.ram], ['disk', n.disk]].filter(([, v]) => v != null);
    const [type, glyph] = kinds[n.kind];
    const g = s('g', {class: `gn k-${type} ${n.state}${st.sel == n.id ? ' sel' : ''}`, 'data-id': n.id, transform: `translate(${p.x} ${p.y})`, tabindex: 0, role: 'button',
      'aria-label': `${n.kind} ${n.name}, ${n.state == 'ok' ? 'up' : n.state == 'off' ? 'off' : n.state == 'bad' ? 'problem' : 'not checked'}`,
      onclick: () => select(n.id), ondblclick: () => n.children.length && flip(n),
      onkeydown: e => {
        if (e.key == 'Enter' || e.key == ' ') { e.preventDefault(); select(n.id) }
        else if (n.children.length && (e.key == 'ArrowRight' && !open || e.key == 'ArrowLeft' && open)) { e.preventDefault(); flip(n) }
      }},
      s('rect', {class: 'box', width: W, height: p.high, rx: 9}),
      s('rect', {class: 'badge', x: 7, y: 8, width: 28, height: 28, rx: 7}),
      s('path', {class: 'glyph', d: PATHS[glyph], transform: 'translate(12 13) scale(.75)'}),
      s('circle', {class: 'state', cx: 34, cy: 10, r: 4.5}),
      s('text', {class: 'name', x: 43, y: 19}, fitText(n.name, 19)),
      s('text', {class: 'detail', x: 43, y: 32}, fitText(under ? `${under} problem${under > 1 ? 's' : ''} inside` : n.sub || '', 26)),
      lines.map(([kind, v], i) => [s('rect', {class: 'track', x: 43, y: 35 + i * 3.5, width: W - 53, height: 2}),
        s('rect', {class: `use-${kind}${v > .85 ? ' full' : ''}`, x: 43, y: 35 + i * 3.5, width: Math.max(1, Math.min(1, v) * (W - 53)), height: 2})]),
      s('title', {}, `${n.kind} ${n.name}` + lines.map(([k, v]) => `\n${k.toUpperCase()} ${Math.round(v * 100)} %`).join('')));
    world.append(g);
    const list = units(n);
    if (list.length) {
      const shown = unitsOpen(n, st), down = failed(n);
      const what = `${list.length} service${list.length > 1 ? 's' : ''}${down ? `, ${down} not running` : ''}`;
      const act = () => flip(n, toggleUnits, n.id + '#units');
      world.append(s('g', {class: 'units' + (down ? ' bad' : ''), transform: `translate(${p.x} ${p.y + HIGH})`},
        s('g', {class: 'more', tabindex: 0, role: 'button', 'data-id': n.id + '#units', 'aria-expanded': String(shown), 'aria-label': `${what} on ${n.name}`,
            onclick: act, onkeydown: e => { if (e.key == 'Enter' || e.key == ' ') { e.preventDefault(); act() } }},
          s('rect', {class: 'hit', x: 1, width: W - 2, height: BAR - 1}), s('path', {class: 'rule', d: `M8 0H${W - 8}`}),
          s('text', {x: 10, y: 14}, `${shown ? '−' : '+'} ${what}`)),
        shown ? list.map((u, i) => s('g', {class: `unit ${u.state}`, transform: `translate(0 ${BAR + i * ROW})`},
          s('circle', {cx: 13, cy: 7, r: 3}), s('text', {x: 22, y: 11}, fitText(u.name, 22)),
          s('text', {class: 'end', x: W - 9, y: 11, 'text-anchor': 'end'}, fitText(u.state == 'ok' ? '' : u.detail || u.state, 9)),
          s('title', {}, `${u.name}: ${u.detail || u.state}`))) : null));
    }
    if (n.children.length) world.append(s('g', {class: 'knob', transform: `translate(${p.x + W} ${p.y + HIGH / 2})`, onclick: () => flip(n), 'aria-hidden': 'true'},
      s('circle', {class: 'hit', r: 16}), s('circle', {class: 'ring', r: 9}), s('path', {d: open ? 'M-4 0H4' : 'M-4 0H4M0 -4V4'})));
  }

  // Drag pans, two fingers or the wheel zoom. A drag that moved is not a click.
  const fingers = new Map();
  let moved = 0, held = null;
  const spot = e => { const b = svg.getBoundingClientRect(); return {x: e.clientX - b.left, y: e.clientY - b.top} };
  svg.addEventListener('pointerdown', e => {
    fingers.set(e.pointerId, spot(e)); if (fingers.size == 1) moved = 0;
    const el = st.onDrop && fingers.size == 1 && e.target.closest('.gn');
    held = el ? {el, id: el.dataset.id, x: 0, y: 0} : null;
  });
  svg.addEventListener('pointermove', e => {
    const old = fingers.get(e.pointerId);
    if (!old) return;
    if (e.pointerType == 'mouse' && !e.buttons) return fingers.delete(e.pointerId);
    const now = spot(e), others = [...fingers].filter(([id]) => id != e.pointerId).map(([, p]) => p);
    moved += Math.abs(now.x - old.x) + Math.abs(now.y - old.y);
    if (moved > 5 && !svg.hasPointerCapture(e.pointerId)) svg.setPointerCapture(e.pointerId);
    if (others.length) {
      const o = others[0], before = Math.hypot(old.x - o.x, old.y - o.y), after = Math.hypot(now.x - o.x, now.y - o.y);
      if (before) zoom(after / before, (now.x + o.x) / 2, (now.y + o.y) / 2);
    } else if (held) {
      const k = st.at?.k || 1, p = at.get(held.id);
      held.x += (now.x - old.x) / k; held.y += (now.y - old.y) / k;
      if (moved > 5) { held.el.classList.add('held'); held.el.setAttribute('transform', `translate(${p.x + held.x} ${p.y + held.y})`) }
    } else {
      const v = st.at || {x: 16, y: 16, k: 1};
      st.at = {...v, x: v.x + now.x - old.x, y: v.y + now.y - old.y}; paint();
    }
    fingers.set(e.pointerId, now);
  });
  const lift = e => {
    if (!fingers.delete(e.pointerId)) return;
    if (st.at) keep();
    if (!held || moved <= 5) return void (held = null);
    // The held node lets the pointer through (CSS), so this finds what is under it.
    const onto = document.elementFromPoint(e.clientX, e.clientY)?.closest('.gn')?.dataset.id;
    const p = at.get(held.id), from = held.id;
    held.el.classList.remove('held'); held.el.setAttribute('transform', `translate(${p.x} ${p.y})`); held = null;
    if (e.type == 'pointerup' && onto && onto != from) st.onDrop(from, onto);
  };
  svg.addEventListener('pointerup', lift); svg.addEventListener('pointercancel', lift);
  svg.addEventListener('click', e => { if (moved > 5) { e.stopPropagation(); e.preventDefault() } }, true);
  svg.addEventListener('wheel', e => { e.preventDefault(); const p = spot(e); zoom(Math.exp(-e.deltaY * .0015), p.x, p.y) }, {passive: false});
  svg.addEventListener('keydown', e => {
    if (e.key == '+' || e.key == '=') zoom(1.25);
    else if (e.key == '-') zoom(.8);
    else if (e.key == 'f') fit();
    else return;
    e.preventDefault();
  });
  paint();
  // The first look at the lab is the whole of it; the size is only known once the page is shown.
  if (!st.at) { const wait = new ResizeObserver(() => { if (fit()) wait.disconnect() }); wait.observe(svg) }
  const tools = h('div', {class: 'zoom'}, h('button', {type: 'button', class: 'btn', 'aria-label': 'Zoom in', onclick: () => zoom(1.25)}, '+'),
    h('button', {type: 'button', class: 'btn', 'aria-label': 'Zoom out', onclick: () => zoom(.8)}, '−'), btn('Fit', fit),
    btn(screen.on() ? 'Exit full screen' : 'Full screen', screen.flip));
  return {el: h('div', {class: 'canvas'}, svg, tools), fit};
}

// ---- the list: the same tree, the same open nodes

function thin(n) {
  const lines = [['CPU', 'cpu', n.cpu], ['RAM', 'ram', n.ram], ['Disk', 'disk', n.disk]].filter(x => x[2] != null);
  return h('span', {class: 'thin', title: lines.map(([t, , v]) => `${t} ${Math.round(v * 100)} %`).join(', ')},
    lines.map(([, kind, v]) => h('i', {}, h('b', {class: `use-${kind}${v > .85 ? ' full' : ''}`, style: {width: Math.min(100, v * 100) + '%'}}))));
}

function list(n, select, redraw) {
  const open = isOpen(n), under = open ? 0 : hidden(n), own = units(n), shown = unitsOpen(n), down = failed(n);
  return h('li', {},
    h('div', {class: 'row' + (env.sel == n.id ? ' sel' : '')},
      n.children.length ? h('button', {type: 'button', class: 'iconbtn fold' + (open ? ' open' : ''), 'aria-expanded': String(open), 'aria-label': `${open ? 'Close' : 'Open'} ${n.name}`,
        onclick: () => { toggle(n); redraw() }}, icon('next')) : h('span', {class: 'fold'}),
      h('button', {type: 'button', class: 'what', 'data-id': n.id, onclick: () => select(n.id)}, kindIcon(n.kind), dot(n.state), h('b', {}, n.name),
        h('small', {class: under ? 'bad' : ''}, under ? `${under} problem${under > 1 ? 's' : ''} inside` : n.sub), open ? null : thin(n)),
      own.length ? h('button', {type: 'button', class: 'chip' + (down ? ' bad' : ''), 'aria-expanded': String(shown), onclick: () => { toggleUnits(n); redraw() }},
        `${shown ? '−' : '+'} ${own.length} service${own.length > 1 ? 's' : ''}${down ? `, ${down} not running` : ''}`) : null),
    shown && own.length ? unitTable(own) : null,
    open ? h('ul', {}, n.children.map(c => list(c, select, redraw))) : null);
}

const unitTable = list => h('table', {class: 'unitlist'}, list.map(u => h('tr', {}, h('td', {}, dot(u.state), ' ', u.name), h('td', {class: 'dim'}, u.detail))));

// ---- properties of one node

function properties(n, d, shells, close, select) {
  const x = n.data;
  const meter = (label, part, text) => part == null ? null : h('div', {class: 'meter'},
    h('span', {class: part > .85 ? 'full' : '', style: {width: Math.min(100, Math.round(part * 100)) + '%'}}), h('em', {}, `${label} ${text}`));
  const of = (used, max) => max && used != null ? `${bytesText(used)} of ${bytesText(max)}` : '';
  const up = t => t >= 86400 ? `${Math.floor(t / 86400)} d ${Math.floor(t % 86400 / 3600)} h` : t >= 3600 ? `${Math.floor(t / 3600)} h` : `${Math.floor(t / 60)} min`;
  const facts = [['State', {ok: 'Up', bad: 'Problem', off: 'Off on purpose'}[n.state] + (n.kind == 'Container' ? ` (${x.detail})` : '')],
    ['Address', x.ip], ['Cores', x.cores], ['Up for', x.uptime ? up(x.uptime) : ''], ['Stack', x.stack], ['Image', x.image], ['Ports', x.ports?.join(', ')]].filter(f => f[1]);
  // Web pages of this node and of what runs in it. "guest/container" tells two containers of one name apart.
  const guest = envParent(d, n.id), names = new Set();
  walk(n, c => {
    if (c.kind == 'Stack') return;
    names.add(c.name);
    if (c.kind == 'Container') names.add(`${envParent(d, c.id)?.name}/${c.name}`);
  });
  const pages = n.kind == 'Lab' ? [] : d.services.filter(s => names.has(s.runs_in));
  // Shells: none from outside (the list of machines is then empty), and Proxmox cannot enter a VM.
  const target = !shells.size ? null : n.kind == 'Proxmox node' && shells.has(n.name) ? n.name
    : n.kind == 'LXC container' ? `guest:${x.id}`
    : n.kind == 'Container' && guest?.type == 'LXC' ? `ct:${guest.id}/${x.name}` : null;
  return [h('header', {class: 'sheet-head'}, h('div', {}, h('small', {class: 'kindline'}, kindIcon(n.kind), n.kind), h('h2', {}, dot(n.state), ' ', n.name)),
      h('button', {type: 'button', class: 'iconbtn', 'aria-label': 'Close properties', onclick: close}, icon('x'))),
    h('dl', {class: 'hw'}, facts.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
    meter('CPU', n.cpu, `${Math.round(n.cpu * 100)} %`), meter('RAM', n.ram, of(x.mem, x.maxmem)), meter('Disk', n.disk, of(x.disk, x.maxdisk)),
    x.pools?.length ? h('div', {class: 'chips'}, x.pools.map(p => h('span', {class: 'chip'}, dot(p.state), `pool ${p.name} ${p.used}`))) : null,
    target ? h('div', {class: 'btns'}, btn('Shell', () => { if (document.fullscreenElement) document.exitFullscreen(); openShell(target, n.name) })) : null,
    pages.length ? h('div', {class: 'open-links'}, pages.map(p => out(p.url, `Open ${p.name} ↗`))) : null,
    units(n).length ? [h('h3', {}, `Services (${units(n).length})`), unitTable(units(n))] : null,
    n.children.length ? [h('h3', {}, `Inside (${n.children.length})`), h('div', {class: 'inside'}, n.children.map(c =>
      h('button', {type: 'button', class: 'chip', onclick: () => select(c.id)}, dot(c.state), c.name)))] : null];
}
// The panel floats over the graph and moves by its header. It stays wholly inside the stage, and keeps its spot.
function movable(panel, stage) {
  let spot = stored('lab.panel', null), grab = null;
  const settle = () => {
    if (!spot || panel.hidden || !stage.clientWidth) return;
    const x = Math.max(0, Math.min(spot.x, stage.clientWidth - panel.offsetWidth)), y = Math.max(0, Math.min(spot.y, stage.clientHeight - panel.offsetHeight));
    Object.assign(panel.style, {left: x + 'px', top: y + 'px', right: 'auto'});
  };
  panel.addEventListener('pointerdown', e => {
    if (e.button || !e.target.closest('.sheet-head') || e.target.closest('button') || getComputedStyle(panel).position != 'absolute') return;
    grab = {x: e.clientX - panel.offsetLeft, y: e.clientY - panel.offsetTop};
    panel.setPointerCapture(e.pointerId); e.preventDefault();
  });
  panel.addEventListener('pointermove', e => { if (grab) { spot = {x: e.clientX - grab.x, y: e.clientY - grab.y}; settle() } });
  const drop = () => {
    if (!grab) return;
    grab = null; spot = {x: panel.offsetLeft, y: panel.offsetTop};
    localStorage.setItem('lab.panel', JSON.stringify(spot));
  };
  panel.addEventListener('pointerup', drop); panel.addEventListener('pointercancel', drop);
  return settle;
}

const envParent = (d, id) => d.hosts.flatMap(h => h.guests).find(g => id.startsWith(`guest:${g.id}/`));

views.Environment = async () => {
  const problems = h('div', {class: 'card problems'}), stage = h('div', {class: 'stage'}), panel = h('div', {class: 'props', hidden: true, role: 'complementary', 'aria-label': 'Properties'});
  const read = h('small', {class: 'dim'}), bar = h('div', {class: 'envbar'});
  let d, tree, shells = new Set();
  const settle = movable(panel, stage);
  // The whole stage goes full screen, so the properties come along. Where the browser has no such mode (an iPhone)
  // or refuses it, the stage fills the window instead.
  const fill = () => { stage.classList.toggle('big'); env.at = null; draw() };
  const screen = {on: () => document.fullscreenElement == stage || stage.classList.contains('big'), flip: () => {
    if (document.fullscreenElement) return document.exitFullscreen();
    if (stage.classList.contains('big') || !stage.requestFullscreen) return fill();
    stage.requestFullscreen().catch(fill);
  }};
  stage.onfullscreenchange = () => { env.at = null; draw() };
  const byId = id => { let found; walk(tree, n => { if (n.id == id) found = n }); return found };
  // The keyboard stays on the node it was on: every change draws the page anew.
  const focus = id => stage.querySelector(`[data-id="${CSS.escape(id)}"]`)?.focus({preventScroll: true});
  const show = () => {
    const n = env.sel && byId(env.sel);
    panel.hidden = !n;
    if (n) put(panel, properties(n, d, shells, () => select(null), select));
    settle();
  };
  const select = id => {
    const was = env.sel;
    env.sel = id;
    // Picked in the panel: open the way down to it, so the graph shows it.
    if (id) walk(tree, (n, depth, parent) => { if (n.id == id) for (let p = parent; p; p = up.get(p.id)) if (!isOpen(p)) toggle(p) });
    draw(); focus(id || was || '');
  };
  let up = new Map();
  const draw = keepFocus => {
    const had = keepFocus || stage.contains(document.activeElement) && document.activeElement.dataset?.id;
    put(bar,
      h('div', {class: 'seg', role: 'group', 'aria-label': 'View'}, [['graph', 'Graph'], ['list', 'List']].map(([k, t]) =>
        h('button', {type: 'button', class: env.mode == k ? 'on' : '', 'aria-pressed': String(env.mode == k), onclick: () => { env.mode = k; localStorage.setItem('lab.mode', JSON.stringify(k)); draw() }}, t))),
      h('div', {class: 'seg', role: 'group', 'aria-label': 'Level of detail'}, LEVELS.map((t, i) =>
        h('button', {type: 'button', onclick: () => { openTo(tree, i); env.at = null; draw() }}, t))),
      h('span', {class: 'legend'}, h('i', {class: 'use-cpu'}), 'CPU', h('i', {class: 'use-ram'}), 'RAM', h('i', {class: 'use-disk'}), 'Disk'),
      h('span', {class: 'legend'}, Object.keys(KINDS).slice(1).map(k => [kindIcon(k), k])), read);
    put(stage, env.mode == 'graph' ? graph(tree, select, draw, screen).el : h('ul', {class: 'treelist'}, list(tree, select, draw)), panel);
    show();
    if (had) focus(had);
  };
  async function load() {
    [d, shells] = await Promise.all([api('env'), shellIds()]);
    tree = envTree(d);
    up = new Map(); walk(tree, (n, depth, parent) => up.set(n.id, parent));
    if (!env.open) openTo(tree, 1);
    put(problems, d.problems.length ? d.problems.map(p => h('div', {class: 'bad'}, p)) : h('div', {class: 'ok'}, 'No problems found.'));
    read.textContent = `Read at ${d.at}`;
    draw();
  }
  stage.addEventListener('keydown', e => { if (e.key != 'Escape') return; if (env.sel) select(null); else if (stage.classList.contains('big')) fill() });
  // Refreshes while the page is open, and stops when another page is shown.
  const own = () => { if (view != 'Environment') return clearInterval(envTimer); load().catch(() => {}) };
  clearInterval(envTimer); envTimer = setInterval(own, 20000);
  await load();
  return [problems, bar, stage];
};

// ---- Network: what is plugged into what, edited by hand and seeded from UniFi -----------------------

// Class (for the colour) and icon of each type of thing on the map.
const NET_KINDS = {network: ['lab', 'home'], gateway: ['node', 'shield'], switch: ['stack', 'lab'], ap: ['lxc', 'wifi'],
  server: ['vm', 'disk'], computer: ['svc', 'pc'], phone: ['ct', 'radio'], tv: ['ct', 'film'], camera: ['ct', 'radio'],
  printer: ['ct', 'layers'], iot: ['stack', 'lamp'], device: ['svc', 'box'],
  vm: ['vm', 'pc'], lxc: ['lxc', 'box'], container: ['ct', 'crate']};
const NET_NAMES = {network: 'Network', gateway: 'Gateway', switch: 'Switch', ap: 'Access point', server: 'Server', computer: 'Computer',
  phone: 'Phone or tablet', tv: 'TV or speaker', camera: 'Camera', printer: 'Printer', iot: 'Smart device', device: 'Other',
  vm: 'Virtual machine', lxc: 'LXC container', container: 'Container'};
const GEAR = ['gateway', 'switch', 'ap', 'server'];
const net = {key: 'net', label: 'Network map', open: stored('net.open', null), at: stored('net.at', null), sel: null, all: stored('net.all', true)};

// The map as a tree. With end devices hidden, what has nothing behind it and is not watched is only counted.
function netTree(rows) {
  const under = new Map();
  for (const n of rows) under.set(n.parent, [...under.get(n.parent) || [], n]);
  const sorted = list => [...list].sort((a, b) => (GEAR.includes(b.type) - GEAR.includes(a.type)) || a.name.localeCompare(b.name));
  const node = n => {
    const children = sorted(under.get(n.id) || []).map(node).filter(c => net.all || GEAR.includes(c.kind) || c.children.length || c.data.watch);
    const hiddenHere = (under.get(n.id) || []).length - children.length;
    return {id: n.id, kind: n.type, name: n.name, state: n.state, data: n, children, cpu: null, ram: null, disk: null,
      sub: [n.address, hiddenHere ? `+${hiddenHere} device${hiddenHere > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ') || NET_NAMES[n.type]};
  };
  const top = sorted(under.get('') || []).map(node);
  return {id: 'root', kind: 'network', name: 'Home network', sub: `${rows.length} on the map`, state: rows.some(n => n.state == 'bad') ? 'bad' : 'ok',
    data: {}, children: top, cpu: null, ram: null, disk: null};
}

views.Network = async () => {
  const problems = h('div', {class: 'card problems', hidden: true}), bar = h('div', {class: 'envbar'}), stage = h('div', {class: 'stage'});
  const panel = h('div', {class: 'props', hidden: true, role: 'complementary', 'aria-label': 'Properties'});
  const strangers = h('div', {hidden: true});
  let d, tree, shells = new Set();
  const settle = movable(panel, stage);
  const fill = () => { stage.classList.toggle('big'); net.at = null; draw() };
  const screen = {on: () => document.fullscreenElement == stage || stage.classList.contains('big'), flip: () => {
    if (document.fullscreenElement) return document.exitFullscreen();
    if (stage.classList.contains('big') || !stage.requestFullscreen) return fill();
    stage.requestFullscreen().catch(fill);
  }};
  stage.onfullscreenchange = () => { net.at = null; draw() };
  const row = id => d.nodes.find(n => n.id == id);
  const openUp = id => { net.open ||= []; for (let n = row(id); n; n = row(n.parent)) if (n.parent && !net.open.includes(n.parent)) net.open.push(n.parent); if (!net.open.includes('root')) net.open.push('root') };
  const select = id => { net.sel = id == 'root' ? null : id; if (net.sel) openUp(id); draw() };
  // Everything behind a node, itself included: none of these can be what it connects to.
  const behind = id => { const found = new Set([id]); let more = true; while (more) { more = false; for (const n of d.nodes) if (found.has(n.parent) && !found.has(n.id)) { found.add(n.id); more = true } } return found };

  const form = (n, parent = '') => {
    // A dialog outside a full-screen stage would not be seen.
    if (document.fullscreenElement) document.exitFullscreen();
    const input = (label, props, value) => { const i = h('input', {autocapitalize: 'none', ...props, value: value || ''}); return [h('label', {}, label, i), i] };
    const select_ = (label, options, value) => { const i = h('select', {}, options.map(([v, t]) => h('option', {value: v}, t))); i.value = value; return [h('label', {}, label, i), i] };
    const [a, name] = input('Name', {required: true, maxLength: 60, placeholder: 'e.g. Office switch'}, n?.name);
    const [b, type] = select_('Type', d.types.map(t => [t, NET_NAMES[t]]), n?.type || 'device');
    const no = n ? behind(n.id) : new Set();
    const [c, up] = select_('Connected to', [['', 'Nothing (top of the map)'], ...d.nodes.filter(x => !no.has(x.id)).sort((x, y) => x.name.localeCompare(y.name)).map(x => [x.id, x.name])], n ? n.parent : parent);
    const [e2, link] = select_('Link', [['wired', 'Cable'], ['wifi', 'Wi-Fi']], n?.link || 'wired');
    const [f, address] = input('Address (empty if it has none)', {maxLength: 253, placeholder: '192.168.1.20'}, n?.address);
    const [g2, mac] = input('Hardware address (optional, lets UniFi say whether it is up)', {maxLength: 17, placeholder: 'aa:bb:cc:dd:ee:ff'}, n?.mac);
    const [i2, web] = input('Management page (optional)', {type: 'url', maxLength: 310, placeholder: 'http://192.168.1.10'}, n?.web);
    const watch = h('input', {type: 'checkbox', checked: n?.watch || false});
    const place = h('input', {type: 'checkbox', checked: true});
    const dlg = sheet(n ? 'Edit ' + n.name : 'New entry', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      const fields = {name: name.value, type: type.value, link: link.value, address: address.value, mac: mac.value, web: web.value};
      try {
        if (n) await api('netmap/save', {node: {...fields, id: n.id, parent: up.value, watch: watch.checked}});
        else {
          const ref = (await api('netmap/entry', {entry: fields})).result;
          if (place.checked) await api('netmap/add', {refs: [ref], under: up.value});
        }
      } catch (x) { return }
      if (!n && place.checked) showAll();
      dlg.close(); say(n ? 'Saved.' : place.checked ? 'Listed and added.' : 'Listed.'); await load(); if (n) select(n.id);
    }}, a, b, c, e2, f, g2, i2, n ? h('label', {class: 'check'}, watch, ' Watch it: a problem, and a phone alert, when it does not answer')
        : h('label', {class: 'check'}, place, ' Put it on the map now'),
      h('div', {class: 'btns'}, btn('Cancel', () => dlg.close()), h('button', {class: 'go'}, n ? 'Save' : 'Add'))));
    name.focus();
  };
  const remove = async n => {
    if (!confirm(`Take ${n.name} off the map? The device itself is not touched, and it stays on the list. What is behind it moves up one step.`)) return;
    await api('netmap/remove', {id: n.id}); net.sel = null; say('Removed.'); load();
  };
  const showAll = () => { net.all = true; localStorage.setItem('net.all', 'true'); net.at = null };
  const GROUPS = [['Proxmox, VMs and LXCs', i => /^(host|guest):/.test(i.ref)], ['Machines', i => i.ref.startsWith('device:')],
    ['Added by you', i => i.ref.startsWith('own:')], ['From UniFi', i => i.ref.startsWith('unifi:')], ['Containers', i => i.ref.startsWith('ct:')]];
  // The list to pick from. What is already on the map is not offered again.
  const picker = (under = '') => {
    if (document.fullscreenElement) document.exitFullscreen();
    const picked = new Set();
    const search = h('input', {type: 'search', placeholder: 'Search the list', 'aria-label': 'Search the list', autocapitalize: 'none', oninput: () => rows()});
    const up = h('select', {}, h('option', {value: ''}, 'As Backroom or UniFi knows'), [...d.nodes].sort((a, b) => a.name.localeCompare(b.name)).map(x => h('option', {value: x.id}, x.name)));
    up.value = under;
    const box = h('div', {class: 'picklist'}), add = h('button', {class: 'go', disabled: true}, 'Add to the map');
    const count = () => { add.disabled = !picked.size; add.textContent = picked.size ? `Add ${picked.size} to the map` : 'Add to the map' };
    const forget = async i => {
      if (!confirm(`Take ${i.name} off the list? An import from UniFi does not bring it back.`)) return;
      await api('netmap/forget', {ref: i.ref});
      picked.delete(i.ref); await load(); rows(); count();
    };
    const line = i => {
      const tick = h('input', {type: 'checkbox', checked: picked.has(i.ref), onchange: () => { tick.checked ? picked.add(i.ref) : picked.delete(i.ref); count() }});
      const where = d.list.find(x => x.ref == i.parent);
      return h('div', {class: 'pick'}, h('label', {}, tick, netIcon(i.type), h('span', {}, h('b', {}, i.name),
          h('small', {class: 'dim'}, [NET_NAMES[i.type], where && 'in ' + where.name, i.address].filter(Boolean).join(' · ')),
          i.doubt ? h('small', {class: 'doubt'}, i.doubt) : null)),
        i.own ? h('button', {type: 'button', class: 'iconbtn', 'aria-label': `Take ${i.name} off the list`, onclick: () => forget(i)}, icon('x')) : null);
    };
    const rows = () => {
      const q = search.value.trim().toLowerCase();
      const free = d.list.filter(i => !i.on && (!q || `${i.name} ${i.address} ${NET_NAMES[i.type]}`.toLowerCase().includes(q)));
      put(box, GROUPS.map(([title, of]) => { const got = free.filter(of).sort((a, b) => a.name.localeCompare(b.name)); return got.length ? [h('h3', {}, `${title} (${got.length})`), got.map(line)] : null }),
        free.length ? null : h('p', {class: 'dim'}, q ? 'Nothing on the list matches.' : 'Everything on the list is on the map.'));
    };
    const dlg = sheet('Add to the map', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      let got;
      try { got = await api('netmap/add', {refs: [...picked], under: up.value}) } catch (x) { return }
      showAll(); dlg.close(); say(`${got.result} added.`); load();
    }}, search, box, h('label', {}, 'Connected to'), up,
      h('div', {class: 'btns'}, btn('New entry', () => { dlg.close(); form(null, under) }), btn('Import from UniFi', () => { dlg.close(); bringIn() }), btn('Cancel', () => dlg.close()), add)));
    rows();
  };
  const bringIn = () => {
    const clients = h('input', {type: 'checkbox', checked: true});
    const dlg = sheet('Import from UniFi', h('form', {class: 'keyform', onsubmit: async e => {
      e.preventDefault();
      e.submitter.disabled = true;
      let got;
      try { got = await api('netmap/import', {clients: clients.checked}) } catch (x) { e.submitter.disabled = false; return }
      dlg.close(); say(got.result ? `${got.result} added to the list.` : 'Nothing new on the list.'); await load(); picker();
    }}, h('p', {}, 'Adds what UniFi knows to the list, to pick from. Your map is not rearranged, and nothing is changed in UniFi.'),
      h('label', {class: 'check'}, clients, ' Also the devices connected now (computers, phones, TVs…)'),
      h('div', {class: 'btns'}, btn('Cancel', () => dlg.close()), h('button', {class: 'go'}, 'Import'))));
  };
  // Dragging one node onto another connects it there.
  net.onDrop = async (from, to) => {
    const n = row(from), target = row(to);
    if (!n || (to != 'root' && !target) || behind(from).has(to) || !confirm(`Connect ${n.name} to ${target ? target.name : 'nothing (top of the map)'}?`)) return;
    await api('netmap/save', {node: {...n, parent: target ? to : ''}});
    if (target && !net.open.includes(to)) net.open.push(to);
    load();
  };

  // An LXC or container is entered from its Proxmox node; anything else needs its own SSH machine.
  const shellOf = x => !shells.size ? null : /^(guest|ct):/.test(x.shell) ? x.shell : [x.shell, x.machine].find(id => id && shells.has(id));
  const details = n => {
    const x = n.data, up = row(x.parent);
    const facts = [['State', {ok: 'Up', bad: 'Does not answer', off: 'Off or not connected'}[n.state] || 'Not checked'], ['Address', x.address], ['Hardware', x.mac],
      ['Connected to', up ? `${up.name}, ${x.link == 'wifi' ? 'Wi-Fi' : 'cable'}` : ''], ['Watched', x.watch ? 'Yes' : '']].filter(f => f[1]);
    const all = d.nodes.filter(c => c.parent == n.id).sort((a, b) => a.name.localeCompare(b.name));
    return [h('header', {class: 'sheet-head'}, h('div', {}, h('small', {class: 'kindline'}, netIcon(n.kind), NET_NAMES[n.kind]), h('h2', {}, dot(n.state), ' ', n.name)),
        h('button', {type: 'button', class: 'iconbtn', 'aria-label': 'Close properties', onclick: () => select(null)}, icon('x'))),
      h('dl', {class: 'hw'}, facts.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
      h('div', {class: 'btns'}, x.web ? h('a', {class: 'btn', href: x.web, target: '_blank', rel: 'noopener noreferrer'}, 'Management page') : null,
        btn('Edit', () => form(x), 'go'), btn('Add behind it', () => picker(n.id)),
        shellOf(x) ? btn('Shell', () => { if (document.fullscreenElement) document.exitFullscreen(); openShell(shellOf(x), x.name) }) : null,
        x.machine ? btn('Machine status', () => { if (document.fullscreenElement) document.exitFullscreen(); show('Machines') }) : null,
        btn('Remove', () => remove(x), 'del')),
      all.length ? [h('h3', {}, `Behind it (${all.length})`), h('div', {class: 'inside'}, all.map(c =>
        h('button', {type: 'button', class: 'chip', onclick: () => { if (!net.all && !GEAR.includes(c.type)) { net.all = true; localStorage.setItem('net.all', 'true') } select(c.id) }}, dot(c.state), c.name)))] : null];
  };
  const netIcon = kind => h('span', {class: `kind k-${NET_KINDS[kind][0]}`, title: NET_NAMES[kind]}, icon(NET_KINDS[kind][1]));
  const find = id => { let found; walk(tree, n => { if (n.id == id) found = n }); return found };

  function draw() {
    const had = stage.contains(document.activeElement) && document.activeElement.dataset?.id;
    tree = netTree(d.nodes);
    put(bar, btn('Add a device', () => picker(), 'go', 'plus'), btn('Import from UniFi', bringIn),
      h('div', {class: 'seg', role: 'group', 'aria-label': 'What is shown'}, [[false, 'Network gear'], [true, 'Everything']].map(([v, t]) =>
        h('button', {type: 'button', class: net.all == v ? 'on' : '', 'aria-pressed': String(net.all == v), onclick: () => { net.all = v; localStorage.setItem('net.all', JSON.stringify(v)); net.at = null; draw() }}, t))),
      h('span', {class: 'legend'}, ['gateway', 'switch', 'ap', 'server', 'computer', 'device'].map(k => [netIcon(k), NET_NAMES[k]])),
      h('small', {class: 'dim'}, `Read at ${d.at}.${d.unifi || !d.nodes.length ? '' : ' UniFi cannot be read: only what answers is shown as up.'} Drag one onto another to connect it.`));
    put(stage, d.nodes.length ? graph(tree, select, draw, screen, net, NET_KINDS).el
      : h('div', {class: 'card'}, 'The map is empty. Add a device from the list: what Backroom already knows, plus what you import from UniFi or enter yourself.'), panel);
    const n = net.sel && find(net.sel);
    panel.hidden = !n;
    if (n) put(panel, details(n));
    settle();
    if (had) stage.querySelector(`[data-id="${CSS.escape(had)}"]`)?.focus({preventScroll: true});
  }
  // What the network shows that the map does not.
  async function loadFound() {
    const f = await api('discovery');
    strangers.hidden = !f.found.length;
    put(strangers, h('h2', {class: 'sec'}, `Found, not on the map (${f.found.length})`), h('div', {class: 'card'}, f.found.map(x => h('div', {class: 'found'},
      h('div', {class: 'grow'}, h('b', {}, x.label), x.status == 'new' ? pill('New', 'bad') : x.status == 'notmine' ? pill('Not mine', 'bad') : null,
        h('small', {class: 'dim'}, [x.ip, x.maker, x.network, x.mac].filter(Boolean).join(' · ')),
        x.status == 'notmine' ? h('small', {}, f.not_mine) : x.suggestion ? h('small', {}, x.suggestion) : null),
      h('div', {class: 'btns'}, deviceButtons(x, f, () => load()))))));
  }
  async function load() {
    loadFound().catch(() => {});
    [d, shells] = await Promise.all([api('netmap'), shellIds()]);
    // First look: everything that has something behind it is open.
    if (!net.open && d.nodes.length) net.open = ['root', ...d.nodes.filter(n => d.nodes.some(c => c.parent == n.id)).map(n => n.id)];
    if (net.sel && !row(net.sel)) net.sel = null;
    problems.hidden = !d.problems.length;
    put(problems, d.problems.map(p => h('div', {class: 'bad'}, p)));
    draw();
  }
  stage.addEventListener('keydown', e => { if (e.key != 'Escape') return; if (net.sel) select(null); else if (stage.classList.contains('big')) fill() });
  const own = () => { if (view != 'Network') return clearInterval(envTimer); if (!document.querySelector('dialog[open]') && !stage.querySelector('.held')) load().catch(() => {}) };
  clearInterval(envTimer); envTimer = setInterval(own, 20000);
  await load();
  return [problems, bar, stage, strangers];
};
