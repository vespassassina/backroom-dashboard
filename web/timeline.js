// What changed: lanes with a line to drag on a wide screen, time running down on a phone.

const LANES = [['alerts', 'Alerts'], ['actions', 'Actions'], ['restarts', 'Restarts'], ['network', 'Network'],
  ['backups', 'Backups'], ['commits', 'Commits']];
const ZOOMS = [['6 hours', 6 * 3600], ['A day', 86400], ['A week', 7 * 86400], ['A month', 30 * 86400]];
// What is on screen, kept while you visit other pages. end and cursor empty mean now.
const TL = {span: null, end: null, cursor: null, open: null};

// From an alert: the timeline at the moment it began.
function openTimeline(a) {
  TL.span = TL.span || 86400;
  TL.end = a.first + TL.span / 4 < Date.now() / 1000 ? a.first + TL.span / 4 : null; TL.cursor = a.first; TL.open = 'alert:' + a.id;
  show('Timeline');
}

const svgEl = (tag, attrs = {}, text) => {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (text) n.textContent = text;
  return n;
};
const moment_ = t => new Date(t * 1000).toLocaleString('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
const dayOf = t => new Date(t * 1000).toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
const eventRow = e => [h('i', {class: 'dot ' + e.severity, 'aria-hidden': 'true'}), h('span', {}, h('b', {}, moment_(e.at)), ' · ', e.words)];

// The state at one moment: what was down, the figures then, and the hour before.
function stateAt(events, t) {
  const down = events.filter(e => e.lane == 'alerts' && e.at <= t && (e.end == null || t < e.end));
  const before = events.filter(e => e.at <= t && e.at > t - 3600).reverse();
  const figures = h('p', {class: 'dim'}, ' ');
  // Dragging passes many moments: ask only for the one it rests on.
  setTimeout(() => figures.isConnected && api('events/at?t=' + Math.round(t)).then(v => figures.textContent = v.length
    ? v.map(f => `${f.label} ${trendValue(f.value, f.unit)}`).join(' · ') : 'No figures were kept for this moment.')
    .catch(() => figures.textContent = 'The figures could not be read.'), 250);
  return h('div', {class: 'moment'},
    h('p', {}, h('b', {}, `At ${moment_(t)}: `), down.length ? `${down.length} open: ${down.map(e => e.words).join(', ')}` : 'no alert was open'),
    figures, h('p', {}, h('b', {}, 'In the hour before')),
    before.length ? before.map(e => h('div', {class: 'event'}, eventRow(e))) : h('p', {class: 'dim'}, 'Nothing happened.'));
}

function lanes(d, start, end, draw) {
  const width = 900, label = 90, row = 30, high = LANES.length * row + 22, below = h('div');
  const x = t => label + (width - label - 6) * (t - start) / (end - start);
  let cursor = Math.min(end, Math.max(start, TL.cursor ?? end));
  const svg = svgEl('svg', {viewBox: `0 0 ${width} ${high}`, class: 'lanes', tabindex: 0, role: 'slider', 'aria-label': 'Time'});
  LANES.forEach(([, name], i) => svg.append(svgEl('line', {class: 'grid', x1: 0, x2: width, y1: i * row + row, y2: i * row + row}),
    svgEl('text', {x: 0, y: i * row + 20}, name)));
  for (let k = 0; k <= 3; k++) {
    const t = start + (end - start) * k / 3;
    svg.append(svgEl('text', {x: x(t), y: high - 4, 'text-anchor': k == 0 ? 'start' : k == 3 ? 'end' : 'middle'},
      TL.span <= 86400 ? moment_(t) : dayOf(t)));
  }
  for (const e of d.events) {
    const i = LANES.findIndex(l => l[0] == e.lane), until = e.lane == 'alerts' ? e.end ?? d.now : e.end ?? e.at;
    if (i < 0 || until < start || e.at > end) continue;
    const y = i * row + 15, from = Math.max(x(e.at), label);
    const mark = e.lane == 'alerts'
      ? svgEl('rect', {class: e.severity, x: from, y: y - 7, rx: 4, height: 14, width: Math.max(8, x(Math.min(until, end)) - from)})
      : svgEl('circle', {class: e.severity, cx: Math.max(x(e.at), label), cy: y, r: 6});
    mark.append(svgEl('title', {}, `${moment_(e.at)} · ${e.words}`)); svg.append(mark);
  }
  const line = svgEl('line', {class: 'cursor', y1: 0, y2: high - 18}); svg.append(line);
  const put_ = t => {
    cursor = TL.cursor = t; line.setAttribute('x1', x(t)); line.setAttribute('x2', x(t));
    svg.setAttribute('aria-valuetext', moment_(t)); put(below, stateAt(d.events, t));
  };
  const to = ev => {
    const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * width / r.width;
    put_(Math.min(end, Math.max(start, start + (end - start) * (px - label) / (width - label - 6))));
  };
  svg.onpointerdown = ev => { svg.setPointerCapture(ev.pointerId); to(ev) };
  svg.onpointermove = ev => { if (ev.buttons) to(ev) };
  // Arrows jump from event to event.
  svg.onkeydown = ev => {
    const times = d.events.map(e => e.at).filter(t => t >= start && t <= end);
    const next = ev.key == 'ArrowLeft' ? times.filter(t => t < cursor - 1).pop()
      : ev.key == 'ArrowRight' ? times.find(t => t > cursor + 1) : undefined;
    if (next !== undefined) { ev.preventDefault(); put_(next) }
  };
  put_(cursor);
  return [svg, below];
}

function downward(d, start) {
  const box = h('div');
  const draw = () => {
    let day = '';
    const shown = d.events.filter(e => e.at >= start || e.lane == 'alerts').reverse();
    put(box, shown.length ? shown.map(e => {
      const title = dayOf(e.at) == day ? null : h('h2', {class: 'sec'}, day = dayOf(e.at)), open = TL.open == e.key;
      return [title, h('button', {type: 'button', class: 'event', 'data-key': e.key, 'aria-expanded': String(open),
        onclick: () => { TL.open = open ? null : e.key; draw() }}, eventRow(e)),
        // One second in, so an alert counts as open at its own beginning.
        open ? stateAt(d.events, e.at + 1) : null];
    }) : h('p', {class: 'empty'}, 'Nothing happened in this stretch.'));
  };
  draw();
  return box;
}

views.Timeline = async () => {
  const phone = matchMedia('(max-width: 700px)').matches;
  TL.span = TL.span || (phone ? 7 * 86400 : 86400);
  const end = TL.end ?? Date.now() / 1000, start = end - TL.span;
  const d = await api(`events?from=${Math.round(start - 3600)}&to=${Math.round(end)}`);
  const again = () => show('Timeline');
  const move = by => () => {
    const to = end + by * TL.span * .75;
    TL.end = to >= d.now ? null : to; TL.cursor = null; TL.open = null; again();
  };
  const bar = h('div', {class: 'row tl-bar'},
    h('div', {class: 'seg'}, ZOOMS.map(([name, span]) => h('button', {type: 'button', class: span == TL.span ? 'on' : '',
      onclick: () => { if (TL.cursor != null) TL.end = TL.cursor + span / 4 >= d.now ? null : TL.cursor + span / 4; TL.span = span; again() }}, name))),
    btn('Earlier', move(-1), 'quiet'), TL.end == null ? null : btn('Later', move(1), 'quiet'),
    TL.end == null ? null : btn('Now', () => { TL.end = TL.cursor = TL.open = null; again() }, 'quiet'));
  const body = phone ? downward(d, start) : lanes(d, start, end);
  if (phone && TL.open) setTimeout(() => main.querySelector(`[data-key="${TL.open}"]`)?.scrollIntoView({block: 'center'}));
  return [cardHead('What changed'), bar, body,
    d.oldest && start < d.oldest ? h('p', {class: 'dim'}, `The record begins on ${dayOf(d.oldest)}.`) : null];
};
