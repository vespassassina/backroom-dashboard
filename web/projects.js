// Projects: every repo and folder, and one page for each: dashboard, tracker, map, files, chat. Data: projects.py.
const PROJ = {show: 'active', owner: '', tag: '', q: '', open: '', tab: '', find: '', favs: [],
  layout: localStorage.getItem('projects.layout') || 'cards', sort: localStorage.getItem('projects.sort') || 'last update'};
function openProject(name) { PROJ.open = name; PROJ.tab = ''; PROJ.find = ''; show('Projects') }
const share = p => p.tasks_total ? p.tasks_done / p.tasks_total : -1;
const SORTS = {
  'last update': (a, b) => b.updated - a.updated,
  created: (a, b) => b.created - a.created || a.name.localeCompare(b.name),
  name: (a, b) => a.name.localeCompare(b.name),
  owner: (a, b) => (a.owner || '~').localeCompare(b.owner || '~') || b.updated - a.updated,
  'public first': (a, b) => isPublic(b) - isPublic(a) || b.updated - a.updated,
  'private first': (a, b) => isPublic(a) - isPublic(b) || b.updated - a.updated,
  progress: (a, b) => share(b) - share(a) || b.updated - a.updated,
  'open tasks': (a, b) => (b.tasks_total - b.tasks_done || 0) - (a.tasks_total - a.tasks_done || 0) || b.updated - a.updated,
};
// Anything on GitHub that is not public (private or internal) reads as private; a folder alone is neither.
const isPublic = p => p.visibility == 'PUBLIC';
const visClass = p => !p.on_github ? '' : isPublic(p) ? ' vis-public' : ' vis-private';
const ownerTag = p => h('small', {class: 'owner'}, p.on_github ? [(p.visibility || 'private').toLowerCase(), ' · ', p.owner] : 'this box only');
const hideButton = (p, after) => btn(p.hidden ? 'Unhide' : 'Hide', async e => {
  e.stopPropagation();
  try { say((await api('project/hide', {name: p.name, on: !p.hidden})).message || (p.hidden ? 'Shown again.' : 'Hidden.')); after() } catch (err) {}
}, 'quiet hide');
const day = iso => (iso || '').slice(0, 10);
const tagsOf = list => [...new Set(list.flatMap(p => p.tags || []))].sort((a, b) => a.localeCompare(b));
const tagChips = p => (p.tags || []).map(t => h('span', {class: 'pill tag'}, '#' + t));
// One project's tags: tick the ones in use, or write new ones.
function editTags(p, known, after) {
  const have = new Set(p.tags || []);
  const boxes = known.map(t => h('input', {type: 'checkbox', checked: have.has(t), value: t}));
  const fresh = h('input', {placeholder: 'New tags, separated by commas', 'aria-label': 'New tags', autocapitalize: 'none'});
  const d = sheet(`Tags of ${p.name}`, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    const tags = [...boxes.filter(b => b.checked).map(b => b.value), ...fresh.value.split(',')];
    try { say((await api('project/tags', {name: p.name, tags})).message || 'Tags saved.'); d.close(); after() } catch (err) {}
  }}, known.length ? h('div', {class: 'taglist'}, known.map((t, i) => h('label', {}, boxes[i], ' ', t))) : null,
    fresh, h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {type: 'submit', class: 'btn go'}, 'Save'))));
  fresh.focus();
}
// Every tag in use, to rename or remove everywhere.
function manageTags(projects, after) {
  const rename = async (tag, to) => {
    try { say((await api('project/tag/rename', {tag, to})).message || 'Saved.'); d.close(); after() } catch (err) {}
  };
  const count = t => { const n = projects.filter(p => (p.tags || []).includes(t)).length; return n == 1 ? '1 project' : `${n} projects` };
  const row = t => {
    const name = h('input', {value: t, 'aria-label': `New name for ${t}`, maxLength: 30, required: true});
    return h('form', {class: 'row tagrow', onsubmit: e => { e.preventDefault(); if (name.value.trim() != t) rename(t, name.value) }},
      name, h('small', {class: 'dim'}, count(t)),
      h('button', {type: 'submit', class: 'btn'}, 'Rename'),
      btn('Delete', () => { if (confirm(`Remove the tag "${t}" from every project?`)) rename(t, '') }, 'del'));
  };
  const known = tagsOf(projects);
  const d = sheet('Tags', known.length ? known.map(row) : h('p', {class: 'dim'}, 'No tags yet. Add one with the Tags button on a project.'));
}
const missing = p => Object.entries(p.has || {}).filter(([, v]) => !v).map(([k]) => k);
const label = k => k.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/^./, c => c.toUpperCase());
const STATE_PILL = {done: 'ok', blocked: 'bad', waiting: 'bad'};
const state = s => pill(s, STATE_PILL[s] || '');
const tasksOf = sprints => sprints.flatMap(s => s.tasks);
const bar = tasks => {
  const done = tasks.filter(t => t.status == 'done').length;
  return h('div', {class: 'progress', title: `${done} of ${tasks.length} tasks done`}, h('i', {style: {width: tasks.length ? 100 * done / tasks.length + '%' : '0'}}));
};
const fileUrl = (name, path) => '/project/raw?' + new URLSearchParams({name, path});

// Starts a chat in the project's folder and opens it beside the page.
async function startWork(name, body, button) {
  if (button) button.disabled = true;
  try {
    const r = await api('project/start', {name, ...body});
    openChat(r.id, r.title); say('An agent has started. It is in the chat.');
    return true;
  } catch (e) { return false } finally { if (button) button.disabled = false }
}
const stages = (name, what, list = ['spec', 'design', 'plan', 'build']) => h('div', {class: 'btns'}, list.map(s =>
  btn(label(s), e => startWork(name, {stage: s, what}, e.currentTarget), s == 'build' ? 'go' : 'quiet')));

// Any part of a map's content.json, whatever its shape.
function tree(v) {
  if (Array.isArray(v)) return h('ul', {}, v.map(x => h('li', {}, tree(x))));
  if (v && typeof v == 'object') return h('div', {}, Object.entries(v).map(([k, x]) =>
    typeof x == 'object' ? [h('b', {}, label(k)), tree(x)] : h('div', {}, ['name', 'title', 'label', 'term'].includes(k) ? h('b', {}, String(x)) : `${label(k)}: ${x}`)));
  return h('span', {}, String(v));
}

// Markdown as elements, text only: nothing in a file or a reply can become markup. Links are http(s) only.
function markdown(text) {
  const token = /(`[^`]+`|\[[^\]]*\]\([^)\s]+\)|\*\*.+?\*\*|(?<![\w*])\*[^*\s](?:[^*]*[^*\s])?\*(?![\w*])|https?:\/\/[^\s<>()`]*[^\s<>()`.,;:!?'"*])/;
  const link = (url, label) => h('a', {href: url, title: url, target: '_blank', rel: 'noopener noreferrer'}, label);
  const inline = s => s.split(token).map((x, n) => {
    if (!(n % 2)) return x;
    if (x.startsWith('`')) return h('code', {}, x.slice(1, -1));
    if (x.startsWith('**')) return h('b', {}, inline(x.slice(2, -2)));
    if (x.startsWith('*')) return h('i', {}, inline(x.slice(1, -1)));
    if (!x.startsWith('[')) return link(x, x);
    const [, label, url] = /^\[([^\]]*)\]\(([^)]*)\)$/.exec(x);
    return /^https?:\/\//.test(url) ? link(url, label) : label;
  });
  const out = [], lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i], item = /^(\s*)([-*]|\d+\.) (.*)/.exec(line);
    if (line.trimStart().startsWith('```')) {
      const code = [];
      while (++i < lines.length && !lines[i].trimStart().startsWith('```')) code.push(lines[i]);
      out.push(h('pre', {}, code.join('\n')));
    } else if (line.startsWith('|')) {
      const rows = [];
      for (; i < lines.length && lines[i].startsWith('|'); i++) if (!/^[|\s:-]+$/.test(lines[i])) rows.push(lines[i].replace(/^\||\|\s*$/g, '').split('|'));
      i--;
      out.push(h('div', {class: 'scroll'}, h('table', {}, rows.map((r, n) => h('tr', {}, r.map(c => h(n ? 'td' : 'th', {}, inline(c.trim()))))))));
    } else if (/^#{1,6} /.test(line)) out.push(h(line.startsWith('# ') ? 'h2' : 'h3', {}, inline(line.replace(/^#+ /, ''))));
    else if (/^\s*(---+|\*\*\*+)\s*$/.test(line)) out.push(h('hr'));
    else if (line.startsWith('>')) out.push(h('blockquote', {}, inline(line.replace(/^>\s?/, ''))));
    else if (item) out.push(h('div', {class: 'li', style: {marginLeft: item[1].length * 8 + 'px'}}, /\d/.test(item[2]) ? item[2] + ' ' : '• ', inline(item[3])));
    else if (line.trim()) out.push(h('p', {}, inline(line)));
  }
  return out;
}

const frame = (name, path) => h('iframe', {src: fileUrl(name, path) + '&fit=1', class: 'frame map', title: path, sandbox: 'allow-scripts', scrolling: 'no'});

// A file as something to look at. A page is framed at its full height.
async function fileBody(name, path) {
  const url = fileUrl(name, path), ext = path.split('.').pop().toLowerCase();
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg'].includes(ext)) return h('img', {src: url, alt: path, class: 'shot'});
  if (ext == 'html') return frame(name, path);
  const r = await fetch(url);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The file could not be read.');
  const text = await r.text();
  return ext == 'md' ? h('div', {}, markdown(text)) : h('pre', {}, text);
}

async function openFile(name, path) {
  try { sheet(path, await fileBody(name, path)).classList.add('wide') } catch (e) { say(e.message) }
}

// A framed map reports its height and where its links point (see FIT in backroom.py). The height is capped against a page that keeps growing.
addEventListener('message', e => {
  const frame = [...document.querySelectorAll('iframe.map')].find(f => f.contentWindow == e.source);
  if (!frame) return;
  if (e.data?.fitHeight > 0) frame.style.height = Math.min(e.data.fitHeight + 2, 60000) + 'px';
  if (e.data?.jumpTo >= 0) scrollTo({top: scrollY + frame.getBoundingClientRect().top + e.data.jumpTo - 8, behavior: 'smooth'});
});

const hasMap = p => (p.files || []).includes('docs/map/index.html')
  || Object.keys(p.map || {}).some(k => !['project', 'tagline', 'asOf', 'sourceCommit'].includes(k));

const DOC = /(^|\/)(docs?|mockups?|design|specs?)\/|^[^/]+\.md$/i;
const ART = /\.(png|jpe?g|gif|webp|svg|html|pdf|stl|step|3mf|dxf)$/i;

const TABS = {
  Dashboard(p) {
    const epics = (p.tracker || {}).epics || [], sprints = epics.flatMap(e => e.sprints), tasks = tasksOf(sprints);
    const open = tasks.filter(t => t.status != 'done');
    const tile = (value, text) => h('section', {class: 'card tile'}, h('b', {}, value), h('small', {class: 'dim'}, text));
    const current = sprints.find(s => s.status == 'doing' || s.status == 'blocked') || sprints.find(s => s.status == 'todo');
    return [
      h('div', {class: 'tiles'},
        tile(tasks.length ? Math.round(100 * (tasks.length - open.length) / tasks.length) + '%' : '-', `${tasks.length - open.length} of ${tasks.length} tasks done`),
        tile(String(sprints.filter(s => s.status == 'done').length) + '/' + sprints.length, 'sprints done'),
        tile(String(open.filter(t => t.status == 'blocked' || t.status == 'waiting').length), 'blocked or waiting'),
        tile(p.release || '-', p.release ? `released ${day(p.released)}` : 'no release'),
        tile(String(p.prs || 0), 'open PRs'), tile(String(p.issues || 0), 'open issues')),
      current ? h('section', {class: 'card'}, h('b', {}, current.title), bar(current.tasks),
        h('ul', {}, current.tasks.filter(t => t.status != 'done').slice(0, 5).map(t => h('li', {}, t.text))), stages(p.name, current.title)) : null,
      missing(p).length ? h('section', {class: 'card'}, h('p', {}, `Missing from the project structure: ${missing(p).join(', ')}.`), stages(p.name, '', ['structure'])) : null,
      p.todos.length ? [h('h3', {}, 'To do'), p.todos.map(t => h('div', {}, `${t.status == 'done' ? 'Done: ' : ''}${t.title}`))] : null,
      h('h3', {}, 'Reports'),
      p.reports.length ? p.reports.map(r => h('p', {}, h('b', {}, `${when(r.at)} ${r.status}${r.who ? ', ' + r.who : ''}. `), r.summary, r.next ? ` Next: ${r.next}` : ''))
        : h('p', {class: 'dim'}, 'No agent has reported yet.'),
      p.decisions && p.decisions.length ? [h('h3', {}, 'Latest decisions'), h('ul', {}, p.decisions.map(x => h('li', {}, x)))] : null,
      h('h3', {}, 'Where it is'),
      p.local.length ? h('ul', {}, p.local.map(l => h('li', {}, l.path + (l.linked ? '' : ' (not linked to GitHub)')))) : h('p', {class: 'dim'}, 'Not on this box.')];
  },

  Tracker(p, again) {
    const epics = (p.tracker || {}).epics || [];
    if (!epics.length) return [h('p', {class: 'dim'}, 'No plan with tasks in docs/PLAN.md.'), stages(p.name, 'the project', ['plan', 'structure'])];
    const mark = task => h('select', {'aria-label': 'Status of ' + task.text, onchange: async e => {
      try { await api('project/task', {name: p.name, task: task.text, status: e.target.value == 'todo' ? '' : e.target.value}) } finally { again() }
    }}, ['todo', 'doing', 'waiting', 'blocked', 'done'].map(s => h('option', {value: s, selected: s == task.status}, s)));
    const loose = epics.filter(e => !e.sprints.length);
    const note = loose.length ? h('section', {class: 'card'}, h('h3', {}, 'Epics with no sprints linked'),
      h('ul', {}, loose.map(e => h('li', {}, [e.id, e.title].filter(Boolean).join(' ')))),
      h('p', {class: 'dim'}, 'docs/PLAN.md does not say which sprint belongs to them.'), stages(p.name, '', ['structure'])) : null;
    return [note, ...epics.filter(e => e.sprints.length).map(e => {
      const name = [e.id, e.title].filter(Boolean).join(' ') || (epics.length > 1 ? 'Without an epic' : 'Sprints');
      return h('section', {class: 'card'},
        h('div', {class: 'row'}, h('h3', {class: 'grow'}, name), h('small', {class: 'dim'}, `${e.sprints.length} sprints`)),
        bar(tasksOf(e.sprints)), e.title ? stages(p.name, name) : null,
        e.sprints.map(s => h('details', {open: s.status == 'doing' || s.status == 'blocked'},
          h('summary', {}, s.title, ' ', state(s.status), ' ', h('small', {class: 'dim'}, `${s.tasks.filter(t => t.status == 'done').length}/${s.tasks.length}`)),
          s.status != 'done' ? stages(p.name, s.title) : null,
          s.tasks.map(t => h('div', {class: 'row task'}, mark(t), h('span', {class: 'grow' + (t.status == 'done' ? ' dim' : '')}, t.text, t.who && t.who != 'you' ? h('small', {class: 'dim'}, ' ' + t.who) : null),
            t.status != 'done' ? btn('Build', ev => startWork(p.name, {stage: 'build', what: t.text}, ev.currentTarget), 'quiet', 'play') : null)))));
    })];
  },

  Map(p) {
    const map = Object.entries(p.map || {}).filter(([k]) => !['project', 'tagline', 'asOf', 'sourceCommit'].includes(k));
    const page = (p.files || []).includes('docs/map/index.html');
    return [h('div', {class: 'btns'}, page ? btn('Full screen', () => openFile(p.name, 'docs/map/index.html'), '') : null,
        p.artifact && p.artifact.startsWith('https://claude.ai/') ? h('a', {class: 'btn', href: p.artifact, target: '_blank', rel: 'noopener'}, 'Published map') : null),
      p.map_date ? h('p', {class: 'dim'}, 'As of ' + day(p.map_date)) : null,
      // The map page says it all; the plain list is for a project that only has the data.
      page ? frame(p.name, 'docs/map/index.html') : h('div', {class: 'empty'}, h('p', {}, 'This project has no map page yet.'),
        btn('Create a map', e => startWork(p.name, {stage: 'map'}, e.currentTarget), 'main', 'play')),
      page ? null : map.map(([k, v]) => h('details', {open: true}, h('summary', {}, label(k)), tree(v)))];
  },

  Files(p) {
    const files = p.files || [], box = h('div', {}), releases = h('div', {class: 'dim'}, 'Reading releases…');
    api('project/releases?name=' + encodeURIComponent(p.name)).then(list => put(releases, list.length ? list.map(r => h('div', {},
      h('a', {href: r.url, target: '_blank', rel: 'noopener'}, r.tag), ` ${day(r.at)} `, r.assets.map(a => [h('a', {href: a.url, target: '_blank', rel: 'noopener'}, a.name), ' ']))) : 'No releases.'))
      .catch(e => put(releases, e.message));
    const link = f => h('button', {class: 'link file', onclick: () => openFile(p.name, f)}, f);
    const draw = () => {
      const q = PROJ.find.toLowerCase(), found = files.filter(f => f.toLowerCase().includes(q));
      if (q) return put(box, found.slice(0, 200).map(link), found.length > 200 ? h('p', {class: 'dim'}, `${found.length - 200} more: narrow the search.`) : null);
      const folders = {};
      found.forEach(f => (folders[f.includes('/') ? f.slice(0, f.indexOf('/')) : '.'] ||= []).push(f));
      const group = (title, list, open) => list.length ? h('details', {open}, h('summary', {}, `${title} (${list.length})`), list.slice(0, 200).map(link)) : null;
      put(box, group('Documents', found.filter(f => DOC.test(f) && f.endsWith('.md')), true),
        group('Artefacts: pictures, pages, models', found.filter(f => ART.test(f)), true),
        h('h3', {}, 'All folders'), Object.entries(folders).sort().map(([k, v]) => group(k == '.' ? 'Top folder' : k, v)));
    };
    draw();
    return [h('h3', {}, 'Releases'), releases,
      h('input', {placeholder: 'Filter files', 'aria-label': 'Filter files', value: PROJ.find, oninput: e => { PROJ.find = e.target.value; draw() }}), box,
      files.length ? null : h('p', {class: 'dim'}, 'No files read yet.')];
  },

  Sessions: p => sessionsTab(p),
  Profile: p => profileTab(p),
  Chat(p) {
    const box = h('div', {}), text = h('textarea', {rows: 3, placeholder: `Ask or tell an agent about ${p.name}`, 'aria-label': 'First message'});
    const load = () => api('project/sessions?name=' + encodeURIComponent(p.name)).then(list => put(box, list.length ? list.map(c =>
      h('div', {class: 'row'}, h('button', {class: 'link grow file', onclick: () => openChat(c.id, c.title)}, c.title), c.busy ? pill('working', 'ok') : null,
        h('small', {class: 'dim'}, when(c.at)))) : h('p', {class: 'dim'}, 'No sessions yet.'))).catch(() => {});
    load();
    return [h('h3', {}, 'New session'), text, h('div', {class: 'btns'}, btn('Start', async e => {
      if (text.value.trim() && await startWork(p.name, {message: text.value}, e.currentTarget)) { text.value = ''; load() }
    }, 'go')), h('h3', {}, 'Sessions'), box];
  },
};

// New from the master template, or a copy of a repository.
function newProject() {
  const how = h('select', {'aria-label': 'How', onchange: () => draw()},
    [['new', 'New, from the template'], ['clone', 'Clone a repository'], ['fork', 'Fork on GitHub, then clone']]
      .map(([v, t]) => h('option', {value: v}, t)));
  const source = h('input', {placeholder: 'owner/name or address', 'aria-label': 'Repository', autocapitalize: 'none'});
  const name = h('input', {'aria-label': 'Name', autocapitalize: 'none'}), about = h('input', {placeholder: 'What it is', 'aria-label': 'What it is'});
  const publish = h('input', {type: 'checkbox'});
  const publishRow = h('label', {}, publish, ' Also make a private GitHub repository');
  const draw = () => {
    source.hidden = how.value == 'new'; publishRow.hidden = how.value != 'new';
    name.placeholder = how.value == 'new' ? 'Name' : 'Name (empty: the repository\'s)';
  };
  const go = h('button', {type: 'submit', class: 'btn go'}, 'Create');
  const d = sheet('New project', h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    go.disabled = true; go.textContent = 'Working…';
    try {
      const r = await api('project/create', {how: how.value, source: source.value.trim(), name: name.value.trim(), about: about.value, publish: publish.checked});
      d.close(); openProject(r.name); say(r.message);
    } catch (err) {} finally { go.disabled = false; go.textContent = 'Create' }
  }}, how, source, name, about, publishRow, h('div', {class: 'btns'}, go)));
  draw();
}

// Shows what exists only on this box, and asks for the name before anything moves.
async function deleteProject(p) {
  let r;
  try { r = await api('project/removal?name=' + encodeURIComponent(p.name)) } catch (e) { return }
  const typed = h('input', {placeholder: r.name, 'aria-label': 'Type the project name', autocapitalize: 'none', autocomplete: 'off'});
  const d = sheet(`Delete ${r.name}`, h('form', {class: 'keyform', onsubmit: async e => {
    e.preventDefault();
    try { const done = await api('project/delete', {name: r.name, confirm: typed.value.trim()}); d.close(); PROJ.open = ''; show('Projects'); say(done.message) } catch (err) {}
  }},
    h('p', {}, 'Removes it from this box. Nothing changes on GitHub or any other remote.'),
    r.folders.length ? h('ul', {}, r.folders.map(f => h('li', {}, f))) : null,
    r.only_here.length ? [h('p', {class: 'warn'}, 'Only here:'), h('ul', {}, r.only_here.map(x => h('li', {}, x)))] : null,
    h('p', {class: 'dim'}, `The folder is kept in the trash for 14 days. Type ${r.name} to delete.`),
    typed, h('div', {class: 'btns'}, btn('Cancel', () => d.close()), h('button', {type: 'submit', class: 'btn del'}, 'Delete'))));
  typed.focus();
}

async function projectPage() {
  const p = await api('project?name=' + encodeURIComponent(PROJ.open));
  const body = h('div', {}), tabs = h('div', {class: 'tabs'});
  const again = async () => Object.assign(p, await api('project?name=' + encodeURIComponent(p.name))) && draw();
  if (!PROJ.tab) PROJ.tab = hasMap(p) ? 'Map' : 'Dashboard';   // the map is the way in, where there is one
  const pins = () => (p.pins || []).filter(f => (p.files || []).includes(f));
  const pin = async (path, on) => {
    try { await api('project/pin', {name: p.name, path, on}) } catch (e) { return }
    PROJ.tab = on ? path : 'Files'; await again();
  };
  const addTab = () => {
    const list = h('div', {class: 'picks'});
    const find = h('input', {placeholder: 'Filter files', 'aria-label': 'Filter files', oninput: () => fill()});
    const fill = () => {
      const folders = new Set((p.files || []).flatMap(f => f.split('/').slice(0, -1).map((_, i, all) => all.slice(0, i + 1).join('/'))));
      const found = (p.files || []).filter(f => !folders.has(f) && !pins().includes(f) && f.toLowerCase().includes(find.value.toLowerCase()));
      put(list, found.length ? found.slice(0, 200).map(f => h('button', {type: 'button', class: 'link file', onclick: () => { d.close(); pin(f, true) }}, f))
        : h('p', {class: 'dim'}, 'No file matches.'));
    };
    const d = sheet('Add a file as a tab', find, list); fill();
  };
  const fileTab = path => {
    const box = h('div', {}, h('p', {class: 'dim'}, 'Reading…'));
    fileBody(p.name, path).then(x => put(box, x), e => put(box, h('p', {class: 'bad'}, e.message)));
    return [h('div', {class: 'filehead'}, h('small', {class: 'dim'}, path), btn('Remove tab', () => pin(path, false), 'quiet', 'x')), box];
  };
  const draw = () => {
    if (!TABS[PROJ.tab] && !pins().includes(PROJ.tab)) PROJ.tab = 'Dashboard';
    const tab = (id, label, title) => h('button', {class: id == PROJ.tab ? 'on' : '', title, onclick: () => { PROJ.tab = id; draw() }}, label);
    put(tabs, Object.keys(TABS).map(t => tab(t, t)), pins().map(f => tab(f, f.split('/').pop(), f)),
      h('button', {type: 'button', class: 'addtab', 'aria-label': 'Add a file as a tab', title: 'Add a file as a tab', onclick: addTab}, '+'));
    put(body, TABS[PROJ.tab] ? TABS[PROJ.tab](p, again) : fileTab(PROJ.tab));
  };
  draw();
  // Once per arrival, so a page refresh does not undo a conversation picked by hand.
  if (PROJ.followed != p.name && followProject) { PROJ.followed = p.name; followProject(p.name).catch(() => {}) }
  return [
    h('header', {class: 'phead'},
      h('div', {class: 'grow' + visClass(p)}, h('h2', {}, p.name), ownerTag(p), h('p', {class: 'dim'}, p.about || p.description || 'No description.')),
      h('div', {class: 'btns'}, btn('Work on it', e => startWork(p.name, {stage: 'work'}, e.currentTarget), 'main', 'play'),
        hideButton(p, async () => { await again() }),
        p.local.length || !p.on_github ? btn('Delete', () => deleteProject(p), 'del') : null,
        p.url ? h('a', {class: 'btn github', href: p.url, target: '_blank', rel: 'noopener'}, icon('github'), 'Open on GitHub') : null)),
    p.note ? h('p', {class: 'warn'}, p.note) : null,
    p.unchecked ? h('div', {class: 'card'},
      h('p', {class: 'warn'}, `This repository brings ${p.unchecked.join(', ')}, which can run commands when an agent starts. Read them, then allow.`),
      h('div', {class: 'btns'}, btn('Allow', async () => { try { await api('project/allow', {name: p.name}); location.reload() } catch (e) {} }))) : null,
    tabs, body];
}

views.Projects = async () => {
  const listing = api('projects').then(d => { PROJ.favs = d.projects.filter(p => p.favourite && !p.hidden && p.activity != 'archived').map(p => p.name).sort((a, b) => a.localeCompare(b)); return d });
  if (PROJ.open) return (await Promise.all([projectPage(), listing]))[0];
  const d = await listing;
  PROJ.followed = '';
  const box = h('div', {});
  const openIt = openProject;
  const star = p => h('button', {type: 'button', class: 'star' + (p.favourite ? ' on' : ''), 'aria-pressed': String(!!p.favourite),
    'aria-label': `Favourite ${p.name}`, title: p.favourite ? 'Remove from favourites' : 'Add to favourites',
    onclick: async e => {
      e.stopPropagation();
      try { await api('project/favourite', {name: p.name, on: !p.favourite}); show('Projects') } catch (err) {}
    }}, p.favourite ? '★' : '☆');
  const known = tagsOf(d.projects);
  if (!known.includes(PROJ.tag)) PROJ.tag = '';
  const tagButton = p => btn('Tags', e => { e.stopPropagation(); editTags(p, known, () => show('Projects')) }, 'quiet hide');
  const pills = p => [p.report ? pill(p.report.status, p.report.status == 'blocked' ? 'bad' : 'ok') : null,
    pill(p.activity, p.activity == 'active' ? 'ok' : ''), p.git_tag ? pill(p.git_tag, '') : null, !p.on_github ? pill('not on GitHub', 'bad') : null];
  const progress = p => h('div', {class: 'done'},
    h('div', {class: 'progress'}, h('i', {style: {width: p.tasks_total ? 100 * share(p) + '%' : '0'}})),
    h('small', {class: 'dim'}, p.tasks_total ? `${p.tasks_done}/${p.tasks_total}` : 'no tasks'));
  const changed = p => p.updated ? when(p.updated).slice(0, 10) : 'never';
  const facts = p => [`updated ${changed(p)}`, p.created && `created ${when(p.created).slice(0, 10)}`, p.sprint, p.release && `release ${p.release}`, p.prs && `${p.prs} open PRs`,
    p.issues && `${p.issues} issues`, missing(p).length && `missing: ${missing(p).join(', ')}`].filter(Boolean).join(' · ');
  const about = p => p.about || p.description || 'No description.';
  // The name is the keyboard way in; a click anywhere else on the item does the same.
  const name = p => h('button', {type: 'button', class: 'pname', title: p.name}, p.name);
  const card = p => h('section', {class: 'pcard' + visClass(p), onclick: () => openIt(p.name)},
    h('header', {}, name(p), star(p)),
    h('div', {class: 'ownline'}, ownerTag(p), tagButton(p), hideButton(p, () => show('Projects'))),
    h('div', {class: 'pills'}, pills(p)),
    p.tags?.length ? h('div', {class: 'tags'}, tagChips(p)) : null,
    h('p', {class: 'about'}, about(p)),
    h('small', {class: 'dim last'}, p.report ? `${when(p.report.at).slice(0, 10)}: ${p.report.summary}` : ''),
    progress(p),
    h('small', {class: 'dim facts', title: facts(p)}, facts(p)));
  const line = p => h('section', {class: 'pline' + visClass(p), onclick: () => openIt(p.name)},
    star(p), name(p), h('span', {class: 'dim about', title: about(p)}, about(p)),
    h('div', {class: 'pills'}, tagChips(p), pills(p)), progress(p), ownerTag(p), h('small', {class: 'dim date'}, PROJ.sort == 'created' ? (p.created ? when(p.created).slice(0, 10) : '') : changed(p)), h('div', {class: 'rowops'}, tagButton(p), hideButton(p, () => show('Projects'))));
  const FILTERS = {active: p => p.activity == 'active' || p.favourite, all: () => true, public: p => p.on_github && isPublic(p),
    private: p => p.on_github && !isPublic(p), blocked: p => p.report && p.report.status == 'blocked',
    'not on GitHub': p => !p.on_github || p.local.some(l => !l.linked), 'missing structure': p => missing(p).length};
  // A hidden project shows only under "hidden", an archived repo only under "archived".
  for (const [k, f] of Object.entries(FILTERS)) FILTERS[k] = p => !p.hidden && p.activity != 'archived' && f(p);
  FILTERS.archived = p => !p.hidden && p.activity == 'archived';
  FILTERS.hidden = p => !!p.hidden;
  const draw = () => {
    const found = d.projects.filter(p => FILTERS[PROJ.show](p) && (!PROJ.owner || p.owner == PROJ.owner)
      && (!PROJ.tag || (p.tags || []).includes(PROJ.tag)) && `${p.name} ${p.about || ''} ${p.owner} ${(p.tags || []).join(' ')}`.toLowerCase().includes(PROJ.q.toLowerCase()))
      .sort((a, b) => !!b.favourite - !!a.favourite || SORTS[PROJ.sort](a, b));
    const rows = PROJ.layout == 'rows';
    // Favourites are pinned in a grid of their own, above the rest.
    const grid = list => h('div', {class: rows ? 'plines' : 'pgrid'}, list.map(rows ? line : card));
    const pinned = found.filter(p => p.favourite), rest = found.filter(p => !p.favourite);
    put(box, !found.length ? h('p', {class: 'dim'}, 'Nothing here.') : !pinned.length ? grid(rest)
      : [h('h2', {class: 'sec'}, 'Pinned'), grid(pinned), rest.length ? [h('h2', {class: 'sec'}, 'All projects'), grid(rest)] : null]);
    put(layouts, ['cards', 'rows'].map(k => h('button', {type: 'button', class: k == PROJ.layout ? 'on' : '', 'aria-pressed': String(k == PROJ.layout),
      onclick: () => { PROJ.layout = k; localStorage.setItem('projects.layout', k); draw() }}, label(k))));
  };
  const layouts = h('div', {class: 'seg', role: 'group', 'aria-label': 'View'});
  const order = h('select', {'aria-label': 'Sort by', onchange: e => { PROJ.sort = e.target.value; localStorage.setItem('projects.sort', PROJ.sort); draw() }},
    Object.keys(SORTS).map(k => h('option', {value: k, selected: k == PROJ.sort}, `Sort: ${k}`)));
  const pick = h('select', {'aria-label': 'Show', onchange: e => { PROJ.show = e.target.value; draw() }},
    Object.keys(FILTERS).map(k => h('option', {value: k, selected: k == PROJ.show}, `${k} (${d.projects.filter(FILTERS[k]).length})`)));
  const owners = [...new Set(d.projects.map(p => p.owner).filter(Boolean))].sort();
  if (!owners.includes(PROJ.owner)) PROJ.owner = '';
  const owner = h('select', {'aria-label': 'Owner', onchange: e => { PROJ.owner = e.target.value; draw() }},
    ['', ...owners].map(o => h('option', {value: o, selected: o == PROJ.owner}, o || 'all owners')));
  const tag = h('select', {'aria-label': 'Tag', onchange: e => { PROJ.tag = e.target.value; draw() }},
    ['', ...known].map(t => h('option', {value: t, selected: t == PROJ.tag}, t ? '#' + t : 'all tags')));
  const search = h('input', {placeholder: 'Filter projects', 'aria-label': 'Filter projects', class: 'grow', value: PROJ.q, oninput: e => { PROJ.q = e.target.value; draw() }});
  const s = d.sync;
  draw();
  return [
    h('div', {class: 'row'}, h('small', {class: 'dim grow'}, !s ? 'Not synced yet.' : `Synced ${when(s.at)}, ${s.projects} projects${s.errors.length ? `, ${s.errors.length} could not be read` : ''}.`),
      btn('Manage tags', () => manageTags(d.projects, () => show('Projects')), ''), btn('New project', newProject, ''), btn('Sync now', async () => { try { await api('projects/sync', {}); say('Syncing. Reload in a few minutes.') } catch (e) {} }, '', 'history')),
    h('div', {class: 'row ptools'}, search, pick, owner, tag, order, layouts),
    d.projects.some(p => p.on_github) ? null : h('div', {class: 'card'}, h('p', {}, 'No GitHub repositories yet. Connect GitHub to fill this page.'),
      h('div', {class: 'btns'}, btn('Connect GitHub', () => show('GitHub'), 'go'))), box];
};
