// Shared by every page. Server data only ever goes in as text: nothing here parses HTML.
const $ = id => document.getElementById(id);
const main = $('main'), nav = $('nav'), side = $('side'), tab = $('tab');
const views = {};             // page name -> async function that returns the page's nodes
let timer, poller, watcher, envTimer, badgeTimer, sayTimer, kinTimer;
let dirty = false, touched = false, stale = false;
let view = sessionStorage.view || 'Today', openPath = sessionStorage.path || '';
let editKey = () => {}, logSource = '', pendingJob = null;
const cleaning = new Set();   // ticked caches, kept while the page redraws

// h(tag, props, ...children). Props become attributes, except on* handlers and the DOM
// properties value, checked and selected; style takes an object. Children are text or nodes.
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith('on') || k === 'value' || k === 'checked' || k === 'selected') e[k] = v;
    else if (k === 'style' && typeof v !== 'string') Object.assign(e.style, v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  e.append(...kids.flat(9).filter(x => x != null && x !== false));
  return e;
}

// replaceChildren that takes what h() takes: arrays are flattened, null and false are left out.
// The DOM method would print them as "[object HTMLButtonElement]" and "null".
const put = (el, ...kids) => el.replaceChildren(...kids.flat(9).filter(x => x != null && x !== false));

const PATHS = {
  update: 'M12 4v11M7.5 10.5 12 15l4.5-4.5M5 20h14',
  help: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5v.4M12 16.5v.2',
  today: 'M4 13l3-8h10l3 8v6H4zM4 13h5l1 2h4l1-2h5', action: 'M13 3 5 14h6l-1 7 8-11h-6z', auto: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 8v4l3 2',
  lab: 'M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01M12 7h4M12 17h4', assist: 'M5 5h14v11h-7l-4 4v-4H5zM9 10h.01M12 10h.01M15 10h.01',
  settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM9 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
  home: 'M4 11 12 4l8 7v9H4zM10 20v-6h4v6', pulse: 'M3 12h4l3-7 4 14 3-7h4', chip: 'M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4',
  search: 'M11 5a6 6 0 1 0 0 12 6 6 0 0 0 0-12zM16 16l4 4', check: 'M5 12l5 5 9-10', x: 'M6 6l12 12M18 6 6 18', plus: 'M12 5v14M5 12h14',
  term: 'M4 5h16v14H4zM7 9l3 3-3 3M12 15h5', play: 'M8 5l11 7-11 7z', sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 18l1 1M19 5l-1 1M6 18l-1 1',
  lamp: 'M8 4h8l3 8H5zM12 12v7M8 20h8', flame: 'M12 3c1 4 5 6 5 11a5 5 0 0 1-10 0c0-3 2-4 2-7 2 1 3 2 3 4z', plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4',
  drop: 'M12 3c4 5 6 8 6 11a6 6 0 0 1-12 0c0-3 2-6 6-11z', radio: 'M12 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2zM8 8a6 6 0 0 0 0 8M16 8a6 6 0 0 1 0 8M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14',
  disk: 'M4 6c0-3 16-3 16 0v12c0 3-16 3-16 0zM4 6c0 3 16 3 16 0M4 12c0 3 16 3 16 0', pc: 'M3 5h18v11H3zM9 20h6M12 16v4', box: 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8',
  wifi: 'M3 9a13 13 0 0 1 18 0M6 13a8 8 0 0 1 12 0M9 16a4 4 0 0 1 6 0M12 19h.01', film: 'M4 5h16v14H4zM8 5v14M16 5v14M4 10h4M4 14h4M16 10h4M16 14h4',
  moon: 'M19 14A8 8 0 0 1 10 5a8 8 0 1 0 9 9z', mail: 'M4 6h16v12H4zM4 7l8 6 8-6', key: 'M8 9a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 12h9v4M17 12v3',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM8.5 12l2.5 2.5 4.5-5', file: 'M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6', log: 'M4 6h16M4 12h10M4 18h13',
  history: 'M4 12a8 8 0 1 0 3-6M4 4v4h4M12 8v4l3 2', user: 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21c0-9 16-9 16 0', folder: 'M3 6h7l2 3h9v10H3z',
  family: 'M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM17 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM2 20c0-8 12-8 12 0zM15 15c4-1 7 1 7 5h-4', next: 'M9 5l7 7-7 7',
  signout: 'M10 4H5v16h5M15 8l4 4-4 4M19 12H9',
  alert: 'M12 4 2.5 20h19zM12 10v5M12 17.5v.5',
  github: 'M9 19c-4 1.3-4-2-6-2.5M15 21v-3.5c0-1 .1-1.4-.5-2 2.8-.3 5.5-1.4 5.5-6a4.600 4.6 0 0 0-1.3-3.2 4.2 4.2 0 0 0-.1-3.2s-1.1-.3-3.500 1.300a12 12 0 0 0-6.200 0C6.500 2.800 5.400 3.100 5.400 3.100a4.200 4.200 0 0 0-.100 3.200A4.600 4.600 0 0 0 4 9.500c0 4.600 2.700 5.700 5.500 6-.6.600-.6 1.200-.5 2V21'
};
// Names the actions file uses for its icons.
Object.assign(PATHS, {house: PATHS.home, water: PATHS.drop, container: PATHS.box, mail: PATHS.mail,
  layers: 'M12 4l9 5-9 5-9-5zM3 14l9 5 9-5', crate: 'M3 7h18v10H3zM7 10v4M12 10v4M17 10v4',
  restart: 'M4 12a8 8 0 1 0 2.5-5.8M4 4v4h4', power: 'M12 3v8M6.4 6.4a8 8 0 1 0 11.2 0',
  thermostat: 'M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0z'});
const SVG = 'http://www.w3.org/2000/svg';
function icon(name) {
  const s = document.createElementNS(SVG, 'svg'), p = document.createElementNS(SVG, 'path');
  s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'ic'); s.setAttribute('aria-hidden', 'true');
  p.setAttribute('d', PATHS[name] || PATHS.box); s.append(p); return s;
}

function say(t) {
  const m = $('msg'); m.textContent = t; m.hidden = false;
  clearTimeout(sayTimer); sayTimer = setTimeout(() => { m.hidden = true }, 4000);
}
async function api(path, body) {
  const r = await fetch('/api/' + path, body ? {method: 'POST', headers: {'X-Backroom': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {});
  const d = await r.json();
  if (r.status == 401 && path != 'login') { login(); throw new Error('Sign in') }
  if (!r.ok) { say(d.error); throw new Error(d.error) }
  return d;
}

addEventListener('beforeunload', e => { if (dirty) e.preventDefault() });
const leave = () => !dirty || confirm('Discard unsaved changes?') && !(dirty = false);
const logo = () => h('img', {src: iconUrl(look.icon), alt: '', 'data-logo': ''});

const pad = n => String(n).padStart(2, '0');
const when = unix => { const t = new Date(unix * 1000); return `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())} ${pad(t.getHours())}:${pad(t.getMinutes())}` };
const clock = unix => { const t = new Date(unix * 1000); return `${pad(t.getHours())}:${pad(t.getMinutes())}` };
const dur = s => s == null ? '' : s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
const gb = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
const STATUS = {running: 'Running', ok: 'Finished OK', failed: 'Failed', timeout: 'Timed out', lost: 'Lost, the process was gone'};
const runLine = r => [STATUS[r.status] || r.status, r.exit_code != null && r.status != 'running' ? `exit ${r.exit_code}` : '',
  r.duration_s != null ? dur(r.duration_s) : '', r.started ? when(r.started) : ''].filter(Boolean).join(' · ');
const RISK = {look: 'Only looks. Changes nothing.', change: 'Changes something.', power: 'Switches power on.'};

const dot = s => h('i', {class: 'dot ' + s, title: {ok: 'up', bad: 'problem', off: 'off on purpose'}[s]});
// Cards or a list, remembered per page in this browser.
function layoutSwitch(key, draw) {
  const box = h('div', {class: 'seg layout', role: 'group', 'aria-label': 'View'});
  const now = () => localStorage.getItem(key) || 'cards';
  const paint = () => put(box, ['cards', 'list'].map(k => h('button', {type: 'button', class: k == now() ? 'on' : '', 'aria-pressed': String(k == now()),
    onclick: () => { localStorage.setItem(key, k); paint(); draw() }}, k == 'cards' ? 'Cards' : 'List')));
  paint();
  return {box, cards: () => now() == 'cards'};
}
const btn = (label, onclick, cls = '', ic) => h('button', {type: 'button', class: 'btn ' + cls, onclick}, ic && icon(ic), label);
// Deny, and an Allow whose reach is picked beside it. It starts at "once" on every question.
function askButtons(q, answer) {
  const reach = q.once ? null : h('select', {'aria-label': `How long to allow ${q.tool}`},
    [['once', 'once'], ['session', 'for this session'], ['always', 'always']].map(([v, t]) => h('option', {value: v}, t)));
  const press = allow => e => {
    e.target.closest('.askbtns').querySelectorAll('button, select').forEach(x => { x.disabled = true });
    answer(allow, allow && reach ? reach.value : 'once');
  };
  return h('div', {class: 'btns askbtns'},
    h('button', {type: 'button', class: 'btn', onclick: press(false)}, 'Deny'),
    h('span', {class: 'split'}, h('button', {type: 'button', class: 'btn go', onclick: press(true)}, 'Allow'), reach));
}
// A card's title with its buttons on the same line, on the right.
const cardHead = (title, ...buttons) => h('div', {class: 'cardhead'}, h('h2', {}, title), h('div', {class: 'btns'}, buttons));
const pill = (text, cls) => h('span', {class: 'pill ' + cls}, text);

// A native dialog as a sheet. The caller adds a 'close' listener when it needs one.
function sheet(title, ...body) {
  const d = h('dialog', {class: 'sheet', 'aria-label': title, onclose: () => d.remove(), onclick: e => { if (e.target === d) d.close() }},
    h('header', {class: 'sheet-head'}, h('h2', {}, title), h('button', {type: 'button', class: 'iconbtn', 'aria-label': 'Close', onclick: () => d.close()}, icon('x'))),
    h('div', {class: 'sheet-body'}, ...body));
  document.body.append(d); d.showModal(); return d;
}

const isDark = () => (document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) == 'dark';
function setTheme() { document.documentElement.dataset.theme = localStorage.theme = isDark() ? 'light' : 'dark'; paintLogos() }
// A menu row like the others. It names what a click switches to.
function themeButton() {
  const b = h('button', {type: 'button'});
  const paint = () => put(b, icon(isDark() ? 'sun' : 'moon'), h('span', {}, isDark() ? 'Light mode' : 'Dark mode'));
  b.onclick = () => { setTheme(); paint() };
  paint(); return b;
}
if (localStorage.theme) document.documentElement.dataset.theme = localStorage.theme;

// Title, icon and colours, set on Settings → Appearance. Without a title the DNS name is it.
// A theme is five colours for light and five for dark: background, panels, text, accent, second accent (buttons).
// The rest is mixed from them. A theme saved before the second accent has four and repeats the first.
const theme = (l, d) => ({light: l.split(' ').map(c => '#' + c), dark: d.split(' ').map(c => '#' + c)});
const PRESETS = {
  forest: theme('e1f6ef f9fdfc 14261f 14674a 8a5a00', '0d1f18 152d25 e9f2ed 3fa77f e8b04b'),
  ocean: theme('e1ecf6 f9fbfd 132233 1c5d99 b4531f', '0d161f 15222d e8f0f8 6aaee8 f0a070'),
  plum: theme('ede4f4 fbfafd 231a2d 6d3a93 0b6e72', '170f1d 23182b f0eaf6 bd8ee0 4cc2c4'),
  amber: theme('f6efe1 fdfcf9 2a2114 8a5a00 1c5d99', '1f180d 2d2515 f6efe2 e8b04b 6aaee8'),
  rose: theme('f5e2e8 fdf9fa 2e1a20 a83254 6d3a93', '1e0e12 2c171d f8eaed f08aa4 bd8ee0'),
  slate: theme('e7ebf1 fafbfc 1b1f24 3d4754 0369a1', '11151a 1b2027 eceef0 b4c0d0 55c1f5'),
  teal: theme('e1f6f6 f9fdfd 102a2b 0b6e72 9a4a1c', '0d1e1f 152c2d e4f4f4 4cc2c4 e8935c'),
  indigo: theme('e3e4f4 f9fafd 1b1c3a 3f43a8 9d2475', '0e0f1d 18182b ececfa 9397f0 eb7cc5'),
  crimson: theme('f6e3e1 fdf9f9 2c1613 b0261b 3d4754', '1f0e0d 2d1715 f9ebe9 ff7a6b b4c0d0'),
  olive: theme('f3f6e1 fdfdf9 222514 5c6a12 6d3a93', '1c1f0d 292d15 eff2e0 b5c554 bd8ee0'),
  copper: theme('f6e9e1 fdfbf9 2b1c12 9a4a1c 0b6e72', '1f130d 2d1e15 f7ebe2 e8935c 4cc2c4'),
  sand: theme('f3eee5 fdfcfa 33291b 76603a 5c6a12', '1c170f 292319 f0e9dc cbb287 b5c554'),
  mint: theme('e1f6f0 f9fdfc 0f2a1f 087a55 3f43a8', '0d1f19 152d25 e3f7ee 56d6a5 9397f0'),
  sky: theme('e1eff6 f9fcfd 0f2637 0369a1 9a4a1c', '0d181f 15252d e5f3fc 55c1f5 e8935c'),
  berry: theme('f6e2ef fdf9fc 2e1628 9d2475 14674a', '1f0d19 2d1525 f9eaf5 eb7cc5 3fa77f'),
  graphite: theme('ececec fbfbfb 222222 4a4a4a 6a6a6a', '161616 212121 e6e6e6 b8b8b8 8c8c8c'),
  mono: theme('ffffff ffffff 000000 000000 555555', '000000 0c0c0c ffffff ffffff cccccc'),
  midnight: theme('e4e8f4 fafafd 101626 24345c 8a5a00', '090c13 121621 e6e9f2 7f9cf5 e8b04b'),
};
const TINTS = {light: ['#ffffff', '#f3f4f6', '#e8f1ea', '#e3eefb', '#efe7f8', '#fbeee0', '#fbe6ea', '#fdf6d8', '#dff3f0', '#1f2937'],
  dark: ['#1c1f23', '#182722', '#162333', '#221b2b', '#2b2013', '#2b191c', '#262412', '#142728', '#000000', '#e5e7eb']};
const byName = () => /^[\d.]+$|^\[|^localhost$/.test(location.hostname) ? 'Backroom' : location.hostname;
const ICONS = ['door', 'home', 'server', 'chip', 'pulse', 'bolt', 'shield', 'cube', 'lamp', 'plug', 'flame', 'drop', 'wifi', 'moon', 'sun', 'key'];
let look = {title: '', scheme: 'forest', icon: 'door', custom: {}, paint: {}};
const title = () => look.title || byName();
const colours = l => l.draft || l.custom[l.scheme] || PRESETS[l.scheme] || PRESETS.forest;
const shade = hex => '#' + [1, 3, 5].map(i => Math.round(parseInt(hex.slice(i, i + 2), 16) * .45).toString(16).padStart(2, '0')).join('');
// The icon has one set of colours, the accent of the light theme until picked.
function iconColours(name, l) {
  const own = l.paint?.icon || {}, door = name == 'door';
  const bg = own.bg || (door ? '#a4552f' : colours(l).light[3]);
  return {bg, fill: own.fill || (door ? '#fff7ee' : '#ffffff'), line: own.line || (door ? '#fff7ee' : shade(bg))};
}
function iconUrl(name, l = look) {
  const c = iconColours(name, l);
  // A picture of your own keeps its transparent parts unless a background was picked for it.
  const plain = name == 'own' && !l.paint?.icon?.bg;
  return `/favicon.svg?icon=${name}&c=${plain ? '' : [c.bg, c.fill, c.line].map(x => x.slice(1)).join('-')}&v=${l.own || 0}`;
}
// Cards can have their own background, border and text, for light and for dark; what is not picked follows the theme.
// A background picked without a text colour brings the one that reads on it.
function paintCards(l) {
  const root = document.documentElement, of = m => l.paint?.[m] || {};
  const ink = m => of(m).ink || (of(m).cards && onColour(of(m).cards));
  const set = (attr, name, value, otherwise) => {
    const picked = ['light', 'dark'].some(m => value(m));
    root.toggleAttribute(attr, picked);
    root.style.setProperty(name, `light-dark(${['light', 'dark'].map(m => value(m) || otherwise).join(', ')})`);
  };
  set('data-cards', '--cardbg', m => of(m).cards, 'color-mix(in srgb, var(--main) 11%, var(--card))');
  set('data-cardink', '--cardink', ink, 'var(--ink)');
  set('data-cardedge', '--cardedge', m => of(m).edge, 'var(--edge)');
}
function paintLogos() {
  const src = iconUrl(look.icon);
  document.querySelectorAll('[data-logo], link[rel=icon]').forEach(e => { e.setAttribute(e.tagName == 'LINK' ? 'href' : 'src', src) });
}
// Text on the accent: whichever of black and white reads better.
function onColour(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
  return .2126 * r + .7152 * g + .0722 * b > .18 ? '#0b0f0d' : '#ffffff';
}
function themeVars({light, dark}) {
  const mix = (a, part, b) => `color-mix(in srgb, ${a} ${part}%, ${b})`;
  const all = ([bg, card, ink, mainc, second = mainc]) => ({bg, card, ink, main: mainc, soft: mix(ink, 66, bg), line: mix(ink, 13, card),
    tint: mix(mainc, 12, card), onmain: onColour(mainc), second, onsecond: onColour(second)});
  const l = all(light), d = all(dark);
  return Object.fromEntries(Object.keys(l).map(k => ['--' + k, `light-dark(${l[k]}, ${d[k]})`]));
}
function applyLook(l) {
  look = l; document.title = title(); document.documentElement.dataset.scheme = l.scheme;
  for (const [k, v] of Object.entries(themeVars(colours(l)))) document.documentElement.style.setProperty(k, v);
  document.querySelectorAll('[data-title]').forEach(e => { e.textContent = title() });
  paintLogos(); paintCards(l);
}

// The Today badge in the menu: how many findings are open.
function badge(n) { const c = nav.querySelector('[data-count]'); if (c) { c.textContent = n; c.hidden = !n } }
