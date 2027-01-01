// Boot, sign-in, navigation and the state sync. Loaded last.

// The menu. Each group opens its first page; the rest of its pages are tabs at the top of the page.
const GROUPS = [
  {name: 'Today', icon: 'today', pages: ['Today', 'To do', 'Recent']},
  {name: 'Projects', icon: 'folder', pages: ['Projects']},
  {name: 'Lab', icon: 'lab', pages: ['Environment', 'Services', 'Machines', 'Network', 'Storage', 'Actions', 'Terminal']},
  {name: 'Assistant', icon: 'assist', pages: ['Note to Claude', 'Scheduled jobs', 'MCP servers', 'Permissions']},
  {name: 'Settings', icon: 'settings', pages: ['System', 'Box services', 'Lab machines', 'GitHub', 'Keys', 'Messaging', 'Files', 'Appearance', 'Account']},
  // What has happened: logs, what was done, past chats and job runs.
  {name: 'Activity', icon: 'history', pages: ['Alerts', 'Timeline', 'Recent actions', 'Runs', 'History', 'Logs']},
];
const PAGES = GROUPS.flatMap(g => g.pages);

// Old view names keep working: Overview is Today, and a group name opens its first page.
function resolve(name) {
  const g = GROUPS.find(x => x.name == name);
  if (g) return g.pages[0];
  if (name == 'Overview') return 'Today';
  if (name == 'Automations') return 'Scheduled jobs';
  return PAGES.includes(name) ? name : 'Today';
}

function login() {
  clearInterval(poller); clearInterval(watcher); clearInterval(envTimer); clearInterval(badgeTimer); clearInterval(kinTimer);
  nav.hidden = side.hidden = tab.hidden = true; put(side); dirty = false; document.body.className = 'signin';
  const user = h('input', {placeholder: 'Username', autocomplete: 'username', required: true, 'aria-label': 'Username', autocapitalize: 'none'});
  const pw = h('input', {type: 'password', placeholder: 'Password', autocomplete: 'current-password', required: true, 'aria-label': 'Password'});
  const go = h('button', {class: 'go'}, 'Sign in'), err = h('p', {class: 'err', role: 'alert'});
  const submit = async e => {
    e.preventDefault(); go.disabled = true; err.textContent = '';
    try { await api('login', {user: user.value, password: pw.value}) }
    catch (x) { $('msg').hidden = true; err.textContent = x.message; go.disabled = false; pw.select(); return }
    start();
  };
  put(main, h('div', {class: 'gate'}, h('form', {onsubmit: submit}, logo(),
    h('h1', {'data-title': ''}, title()), h('p', {}, 'Keys, instructions and history for Claude'), user, pw, go, err,
    h('small', {}, 'Home network only · ' + location.hostname))));
  user.focus();
}

// Typing in a form holds a refresh back; filters and pickers do not.
main.addEventListener('input', e => { if (e.target.placeholder && !e.target.placeholder.startsWith('Filter')) touched = true });

async function show(name) {
  name = resolve(name);
  if (!leave()) return;
  if (view == 'Appearance') api('look').then(applyLook).catch(() => {});
  view = sessionStorage.view = name; touched = false; stale = false;
  const g = GROUPS.find(x => x.pages.includes(name));
  nav.querySelectorAll('button[data-view]').forEach(b => {
    const on = b.dataset.view == g.name;
    b.classList.toggle('on', on); on ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current');
  });
  // A page that takes a moment shows that it heard the click.
  const wait = setTimeout(() => { if (view == name) put(main, head(g, name, h('div', {class: 'loading', role: 'status'}, 'Loading…'))) }, 150);
  let content;
  try { content = await views[name]() }
  catch (e) { content = [h('p', {class: 'bad'}, 'This page could not be shown. ' + e.message)] }
  clearTimeout(wait);
  if (view != name) return;
  put(main, head(g, name, content));
  main.querySelector('.tabs .on')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
}

// What each Settings page is and what it is used for, shown under the tabs.
const ABOUT = {
  System: 'Backroom itself: how agents and people reach it, what runs at night and where its data is kept. Start here to see how this copy is set up.',
  'Box services': 'The services running on the machine Backroom is on, with its disk and load. Use it to see what is up and to start, stop or restart a service.',
  'Lab machines': 'The machines and devices Backroom watches, and how it reaches each one. Add, change or remove them here; the Lab pages show their state.',
  GitHub: 'The link to your GitHub account through the gh tool. It turns your repositories into project cards with their plans, pull requests and releases.',
  Keys: 'Secret files on this machine, such as API tokens, that your scripts and Claude read. Add or replace them here; a saved value is never shown again.',
  Messaging: 'The channels Backroom uses to reach you: phone, Telegram or this browser. Alerts and finished runs are sent through the ones set up here.',
  Files: 'The instruction, memory and settings files Claude reads on this machine, and AGENTS.md or GEMINI.md when there are any. Read and edit them here; earlier versions are kept when you save.',
  Appearance: 'The title, icon, theme and colours of Backroom. Changes apply to everyone who opens this copy.',
  Account: 'The one sign-in for these pages. Change the username or password here, or sign out; changing them ends other sign-ins.',
};

// The title, the group's tabs and the page's content.
function head(g, name, content) {
  const tab = (label, on, go, mark) => h('button', {type: 'button', class: on ? 'on' : '', 'aria-current': on ? 'page' : false, onclick: go}, mark, label);
  // Projects has one page; its tabs are the list, the starred projects and the one that is open.
  const tabs = g.name == 'Projects' ? [tab('All projects', !PROJ.open, () => openProject('')),
      ...PROJ.favs.map(p => tab(p, PROJ.open == p, () => openProject(p), h('span', {class: 'mark', 'aria-hidden': 'true'}, '★'))),
      PROJ.open && !PROJ.favs.includes(PROJ.open) ? tab(PROJ.open, true, () => openProject(PROJ.open)) : null].filter(Boolean)
    : g.pages.map(p => tab(p, p == name, () => show(p)));
  if (tabs.length < 2) return [h('h1', {}, g.name), content];
  // A group's pages share one box under its tabs; the title is the group's, the tab names the page.
  return h('div', {class: 'tabbed'}, h('h1', {}, g.name), h('div', {class: tabs.length > 7 && g.name != 'Projects' ? 'tabs long' : 'tabs', role: 'navigation', 'aria-label': g.name}, tabs),
    h('section', {class: 'panel', 'aria-label': name}, ABOUT[name] ? h('p', {class: 'blurb'}, ABOUT[name]) : null, content));
}

let last = null, asked = Date.now() / 1000;
async function sync() {
  const s = await api('state');
  if (last && (s.data != last.data || s.app != last.app)) stale = true;
  if (last && s.app != last.app) sessionStorage.reload = '1';   // held until it is safe to reload
  last = s;
  if (s.show && s.show.at > asked) {
    asked = s.show.at;
    if (dirty || touched) return say('Claude wants to show ' + s.show.view + '. Save or discard your edit first.');
    if (s.show.view == 'Files' && s.show.target) openPath = sessionStorage.path = s.show.target;
    await show(s.show.view);
    if (resolve(s.show.view) == 'Keys' && s.show.target) editKey(s.show.target);
    return;
  }
  if (!stale) return;
  if (dirty || touched || main.contains(document.activeElement) && document.activeElement.matches('input,textarea')) return;
  if (sessionStorage.reload) { sessionStorage.removeItem('reload'); return location.reload() }
  const y = scrollY; await show(view); scrollTo(0, y);
}

// How the two halves talk, for whoever uses this page. Keep it true when chat.py, tools.py or mcp.py change.
function helpSheet() {
  const part = (title, ...items) => [h('h3', {}, title), h('ul', {}, items.map(i => h('li', {}, i)))];
  sheet('Backroom and Claude',
    h('p', {}, 'Backroom runs the Claude Code command line on this box, and Claude calls back into Backroom through MCP tools. ' +
      'No API key: it uses the sign-in Claude Code already has, so usage counts against your plan.'),
    part('Backroom calls Claude Code',
      'Chat: each message starts one Claude Code run. A follow-up resumes the same session, so the history stays with Claude Code.',
      'The model, effort and permission mode you pick apply to that run. Claude is told which page you are looking at.',
      'To do review: the nightly job, if you set it up, asks a small model for suggestions. It has no tools.'),
    part('Claude calls Backroom',
      'From the chat, its tools do what the page does: jobs, services, machines, to-dos, files, logs, and switching the page you see.',
      'Changes such as running an action, saving a job or stopping a service wait for your Allow. So does anything your Claude Code settings do not already allow.',
      'The chat cannot read secret values, change its own permissions or press Enter in your terminal.',
      `Claude Code elsewhere on your home network can connect to ${location.origin}/mcp with a token, to read projects, report progress and add to-dos.`),
    part('Shared files',
      'Backroom reads and edits Claude Code\'s own history, CLAUDE.md, memory, skills and settings, so a session started in a terminal shows up here too.'))
    .classList.add('help');
}

function start() {
  nav.hidden = false; document.body.className = solo ? 'solo' : '';
  put(nav, h('div', {class: 'brand'}, logo(), h('span', {'data-title': ''}, title())),
    ...GROUPS.map(g => h('button', {type: 'button', 'data-view': g.name, onclick: () => show(g.pages[0])}, icon(g.icon), h('span', {}, g.name),
      g.name == 'Today' ? h('span', {class: 'count', 'data-count': '', hidden: true}) : null)),
    h('div', {class: 'space'}),
    h('button', {type: 'button', onclick: helpSheet}, icon('help'), h('span', {}, 'Help')),
    themeButton());
  // In the menu only when there is something newer; the details are under Settings, System.
  api('updates').then(u => {
    if (u.state == 'behind') nav.querySelector('.space').after(
      h('button', {type: 'button', onclick: () => show('System')}, icon('update'), h('span', {}, 'Update')));
  }).catch(() => {});
  panel(localStorage.panel != '0' && (localStorage.panel == '1' || innerWidth > 1100));
  show(view);
  chatPanel(); startBadge();
  last = null; clearInterval(watcher); watcher = setInterval(() => sync().catch(() => {}), 3000); sync();
}
// A notification names the session that asks: /?session=<id>&project=<name>
const linked = new URLSearchParams(location.search);
if (linked.get('session') && linked.get('project')) {
  Object.assign(PROJ, {open: linked.get('project'), tab: 'Sessions'});
  Object.assign(SESS, {open: linked.get('session'), project: linked.get('project')});
  sessionStorage.view = view = 'Projects';
  history.replaceState(null, '', '/');
}
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(e => console.warn('No push here:', e));
  // A tap on a notification while Backroom is open. The browser asks first if an edit is unsaved.
  navigator.serviceWorker.addEventListener('message', e => { if (e.data?.open) location.assign(e.data.open) });
}
api('look').then(applyLook).catch(() => {}).then(() => api('me')).then(start).catch(() => {});

// Messages sent to "Browser", shown while this tab is open. Phone browsers may not allow it.
let inboxTimer;
function watchInbox() {
  clearInterval(inboxTimer);
  if (!('Notification' in window) || Notification.permission != 'granted') return;
  const look = async () => {
    try {
      const r = await fetch('/api/notify/inbox', {headers: {'X-Backroom': '1'}});
      if (!r.ok) return;
      // The first look only marks where to start, so old messages are not replayed.
      const rows = await r.json(), seen = Number(localStorage.getItem('inboxSeen'));
      for (const m of rows) if (seen && m.at > seen) new Notification(m.title, {body: m.body, tag: 'backroom-' + m.at});
      localStorage.setItem('inboxSeen', String(Math.max(seen || Date.now() / 1000, ...rows.map(m => m.at))));
    } catch (e) { console.warn('Notification not shown:', e) }
  };
  look(); inboxTimer = setInterval(look, 20000);
}
watchInbox();
