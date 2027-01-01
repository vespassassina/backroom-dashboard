// Terminal: draws the screen tmux keeps on the server and sends the keys typed here.
const TERM_KEYS = {Enter: 'Enter', Backspace: 'BSpace', Tab: 'Tab', Escape: 'Escape', ArrowUp: 'Up', ArrowDown: 'Down',
  ArrowLeft: 'Left', ArrowRight: 'Right', Home: 'Home', End: 'End', PageUp: 'PPage', PageDown: 'NPage', Delete: 'DC', Insert: 'IC'};
const TERM_COLOURS = ['#2e3436', '#e5565b', '#6fcf6f', '#d9b44a', '#6aa0f0', '#c58bd8', '#4fc4c4', '#d3d7cf',
  '#7c827e', '#ff7c85', '#9be89b', '#ffd866', '#90bcff', '#e0a8f0', '#80e6e6', '#ffffff'];

// The 256-colour table: 16 named, a 6x6x6 cube, then greys.
function termColour(n) {
  if (n < 16) return TERM_COLOURS[n];
  if (n > 231) { const v = 8 + (n - 232) * 10; return `rgb(${v},${v},${v})` }
  const c = n - 16, part = i => i ? 55 + i * 40 : 0;
  return `rgb(${part(Math.floor(c / 36))},${part(Math.floor(c / 6) % 6)},${part(c % 6)})`;
}

// One line of colour escapes into [text, css] runs. `look` carries over to the next line.
function termRuns(line, look) {
  const runs = [];
  line.replace(/\x1b\][^\x07\x1b]*(\x07|\x1b\\)|[\x0e\x0f]/g, '').split(/(\x1b\[[0-9;:]*m)/).forEach(part => {
    const sgr = /^\x1b\[([0-9;:]*)m$/.exec(part);
    if (!sgr) {
      if (!part) return;
      let fg = look.fg, bg = look.bg;
      if (look.inverse) [fg, bg] = [bg || '#101412', fg || '#d8e0db'];
      return runs.push([part, (fg ? `color:${fg};` : '') + (bg ? `background:${bg};` : '') + (look.bold ? 'font-weight:700;' : '')
        + (look.dim ? 'opacity:.65;' : '') + (look.underline ? 'text-decoration:underline;' : '')]);
    }
    const n = sgr[1].split(/[;:]/).map(Number);
    for (let i = 0; i < n.length; i++) {
      const c = n[i];
      if (c == 0) for (const k of Object.keys(look)) delete look[k];
      else if (c == 1) look.bold = true;
      else if (c == 2) look.dim = true;
      else if (c == 4) look.underline = true;
      else if (c == 7) look.inverse = true;
      else if (c == 22) look.bold = look.dim = false;
      else if (c == 24) look.underline = false;
      else if (c == 27) look.inverse = false;
      else if (c >= 30 && c <= 37) look.fg = termColour(c - 30);
      else if (c >= 90 && c <= 97) look.fg = termColour(c - 82);
      else if (c >= 40 && c <= 47) look.bg = termColour(c - 40);
      else if (c >= 100 && c <= 107) look.bg = termColour(c - 92);
      else if (c == 39) delete look.fg;
      else if (c == 49) delete look.bg;
      else if (c == 38 || c == 48) {
        const to = c == 38 ? 'fg' : 'bg';
        if (n[i + 1] == 5) { look[to] = termColour(n[i + 2]); i += 2 }
        else if (n[i + 1] == 2) { look[to] = `rgb(${n[i + 2]},${n[i + 3]},${n[i + 4]})`; i += 4 }
      }
    }
  });
  return runs;
}

function termDraw(out, data) {
  const look = {};
  put(out, data.text.split('\n').map((line, row) => {
    const runs = termRuns(line, look);
    if (data.cursor && data.cursor[0] == row) {
      let col = data.cursor[1], i = 0;
      while (i < runs.length && col >= runs[i][0].length) col -= runs[i++][0].length;
      if (i == runs.length) runs.push([' '.repeat(col), ''], [' ', 'cursor']);
      else {
        const [text, css] = runs[i];
        runs.splice(i, 1, [text.slice(0, col), css], [text[col], 'cursor'], [text.slice(col + 1), css]);
      }
    }
    return h('div', {}, runs.length ? runs.map(([text, css]) =>
      css == 'cursor' ? h('span', {class: 'cursor'}, text) : css ? h('span', {style: css}, text) : text) : ' ');
  }));
}

// Which shell the Terminal page shows: '' is this box, else a machine id.
const TERM_AT = {get: () => sessionStorage.getItem('term.machine') || '', set: id => sessionStorage.setItem('term.machine', id)};
// A guest or container shell is not on the list of machines: its name comes along.
function openShell(id, name) { TERM_AT.set(id); if (name) sessionStorage.setItem('term.name', name); show('Terminal') }
// The ids of the machines with a shell. None from outside, where the server refuses the terminal.
const shellIds = () => fetch('/api/term/machines').then(r => r.ok ? r.json() : {machines: []})
  .then(d => new Set(d.machines.map(m => m.id))).catch(() => new Set());

views.Terminal = async () => {
  const {machines} = await api('term/machines').catch(() => ({machines: []}));
  // machines is empty from outside, where there is no shell at all.
  if (machines.length && /^(guest|ct|session):/.test(TERM_AT.get())) machines.push({id: TERM_AT.get(), name: sessionStorage.getItem('term.name') || TERM_AT.get()});
  const at = machines.find(m => m.id == TERM_AT.get()), machine = at ? at.id : '';
  const pick = h('select', {'aria-label': 'Which machine', onchange: e => openShell(e.target.value)},
    h('option', {value: ''}, 'This box'), machines.map(m => h('option', {value: m.id}, m.name)));
  pick.value = machine;
  const out = h('div', {class: 'term', 'aria-label': 'Terminal output'});
  const input = h('textarea', {class: 'term-in', 'aria-label': 'Terminal input', autocapitalize: 'none', autocomplete: 'off', spellcheck: 'false', rows: 1});
  const note = h('p', {class: 'dim'}, machine.startsWith('session:') ? `The terminal of the session ${at.name}. The chat cannot read or type here.` : at ? `A shell on ${at.name}, over SSH. The chat cannot read or type here. Type exit to disconnect.`
    : 'A shell on this machine, as the Backroom user. The chat can type a command here; it runs only when you press Enter.');
  let mark = '', size = '', timer, dead = false, queue = Promise.resolve(), busy = false;

  const fail = e => { dead = true; clearTimeout(timer); put(note, e.message); note.className = 'bad' };
  async function post(path, body) {
    const r = await fetch('/api/term/' + path, {method: 'POST', headers: {'X-Backroom': '1', 'Content-Type': 'application/json'}, body: JSON.stringify({...body, machine})});
    const d = await r.json();
    if (r.status == 401) { login(); throw new Error('Sign in') }
    if (!r.ok) throw new Error(d.error);
    return d;
  }
  // The size that fits the box, in characters.
  async function fit() {
    const probe = h('span', {}, 'x'.repeat(50));
    out.append(probe);
    const box = probe.getBoundingClientRect(), style = getComputedStyle(out);
    probe.remove();
    const cols = Math.floor((out.clientWidth - 2 * parseFloat(style.paddingLeft)) / (box.width / 50));
    const rows = Math.floor((out.clientHeight - 2 * parseFloat(style.paddingTop)) / parseFloat(style.lineHeight));
    if (cols > 0 && `${cols} ${rows}` != size) { await post('resize', {cols, rows}); size = `${cols} ${rows}` }
  }
  async function refresh() {
    if (busy || dead) return;
    busy = true;
    try {
      // A redraw would drop a selection the user is making in the output.
      const chosen = getSelection();
      if (chosen.isCollapsed || !out.contains(chosen.anchorNode)) {
        await fit();
        const d = await post('screen', {seen: mark});
        if (d.mark != mark) {
          const atEnd = !mark || out.scrollHeight - out.scrollTop - out.clientHeight < 30;
          mark = d.mark; termDraw(out, d);
          if (atEnd) out.scrollTop = out.scrollHeight;
        }
      }
    } catch (e) { fail(e) }
    busy = false;
  }
  function loop() {
    if (!out.isConnected || dead) return;
    (document.hidden ? Promise.resolve() : refresh()).then(() => { clearTimeout(timer); timer = setTimeout(loop, 700) });
  }
  // One at a time, so keys arrive in the order they were typed.
  const send = body => {
    if (dead) return;
    queue = queue.then(() => post('keys', body)).then(() => new Promise(ok => setTimeout(ok, 30)))
      .then(refresh).catch(fail);
    out.scrollTop = out.scrollHeight;
  };

  input.addEventListener('keydown', e => {
    if (e.isComposing || e.metaKey) return;
    const k = e.key, ctrl = e.ctrlKey && !e.altKey;
    if (ctrl && (k.toLowerCase() == 'v' || k.toLowerCase() == 'c' && !getSelection().isCollapsed)) return;   // paste, copy
    let key = TERM_KEYS[k] || (/^F([1-9]|1[0-2])$/.test(k) ? k : '');
    if (k == 'Tab' && e.shiftKey) key = 'BTab';
    if (ctrl && k.length == 1 && /[a-z\[\]\\ ]/i.test(k)) key = 'C-' + (k == ' ' ? 'Space' : k.toLowerCase());
    else if (e.altKey && !e.ctrlKey && /^[a-zA-Z0-9.]$/.test(k)) key = 'M-' + k;
    if (!key) return;
    e.preventDefault(); e.stopPropagation(); send({key});
  });
  // Printable text comes through here, so phone keyboards and accents work.
  input.addEventListener('input', e => { if (e.isComposing) return; if (input.value) send({text: input.value}); input.value = '' });
  input.addEventListener('compositionend', () => { if (input.value) send({text: input.value}); input.value = '' });
  input.addEventListener('paste', e => { e.preventDefault(); const text = e.clipboardData.getData('text'); if (text) send({text, pasted: true}) });
  out.addEventListener('click', () => { if (getSelection().isCollapsed) input.focus({preventScroll: true}) });

  const bar = h('div', {class: 'btns term-keys'}, [['Enter', 'Enter'], ['Tab', 'Tab'], ['Ctrl+C', 'C-c'], ['↑', 'Up'], ['↓', 'Down'], ['Esc', 'Escape']]
    .map(([label, key]) => btn(label, () => { send({key}); input.focus({preventScroll: true}) })));
  setTimeout(() => { loop(); input.focus({preventScroll: true}) }, 0);
  return [machines.length ? h('p', {class: 'term-pick'}, h('label', {}, 'Shell on ', pick)) : null, note, h('div', {class: 'term-box'}, out, input), bar];
};
