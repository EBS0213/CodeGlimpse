'use strict';
const $ = id => document.getElementById(id);
const token = new URLSearchParams(location.search).get('t') || '';
const calm = matchMedia('(prefers-reduced-motion:reduce)');
const AGENTS = { claude: 'Claude', codex: 'GPT', gemini: 'Gemini' };
const HOLD = 0.7, FLY = 0.85, LAND = 0.9;

const maps = new Map();      // 프로젝트 경로 -> 담당 영역과 파일
const items = new Map();     // 조각 id -> 조각
const flows = new Map();     // 세션 id -> 작업 흐름
const waiting = [];          // 아직 보여 주지 않은 조각
let logs = [], pairs = [], newest = 0;     // pairs: 진행 중인 {agent, project}
let brand = 'claude', chosen = false;      // chosen: 사용자가 AI를 직접 골랐는지
let pinned = null, project = null, now = null, view = null, active = true;
let picked = null, pickedFile = null;      // 아래 줄에 펼친 담당 영역과, 그 안에서 고른 파일

const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const running = () => pairs.filter(p => p.agent === brand).map(p => p.project);     // 고른 AI가 진행 중인 프로젝트
const areaOf = item => maps.get(item.project)?.nodes.find(n => n.files.includes(item.file));
/* 자동으로 정한 이름은 고른 언어로, 사용자가 지은 이름은 그대로 */
const areaName = ({ label, auto }) => {
  if (!auto) return label;
  const name = auto.key ? tr(auto.key) : auto.name;
  return auto.rest ? tr('area.other', { area: name }) : name;
};
const projectName = root => { const m = maps.get(root); return m?.temp ? tr('project.temp') : m?.name ?? root.split('/').pop(); };

/* ---- 코드 페이지: 줄을 필요한 만큼만 덧붙인다 ---- */
class Page {
  constructor(title, rows) {
    this.rows = rows;
    this.at = 0;        // 다음에 넣을 줄
    this.shown = 0;     // 지금까지 보여 준 새 글자 수
    this.lines = 0;
    this.total = rows.reduce((n, r) => n + (r[0] === '+' ? r[2].length + 1 : 0), 0);
    this.el = el('div', 'page');
    const head = el('div', 'head');
    this.state = el('span');
    head.append(el('b', '', title), this.state);
    this.pre = el('pre');
    this.el.append(head, this.pre);
    this.notices = [];      // 언어를 바꾸면 다시 쓸 안내 줄
  }
  row([kind, n, text, textSay]) {
    const d = el('div', { '+': 'add', '-': 'del', '~': 'gap' }[kind] || '', text);
    if (n) d.dataset.n = n;
    if (textSay) { d.textContent = said({ text, textSay }, 'text'); this.notices.push([d, { text, textSay }]); }
    return d;
  }
  /* 머리에 적을 글을 정한다. run은 언어를 바꿀 때 다시 부른다. */
  tell(run) { this.says = run; const text = run(); if (this.state.textContent !== text) this.state.textContent = text; }
  words() { if (this.says) this.tell(this.says); for (const [d, o] of this.notices) d.textContent = said(o, 'text'); }
  /* 새 글자를 n개까지 보여 준다 */
  type(n) {
    n = Math.min(this.total, n);
    this.open?.classList.remove('cur');
    let left = n - this.shown;
    const bulk = document.createDocumentFragment();
    while (this.at < this.rows.length) {
      const r = this.rows[this.at];
      if (r[0] !== '+') { bulk.append(this.row(r)); this.at++; continue; }
      if (left <= 0) break;
      if (!this.open) { this.open = this.row([r[0], r[1], '']); this.used = 0; this.lines++; bulk.append(this.open); }
      const take = Math.min(left, r[2].length + 1 - this.used);
      this.used += take; left -= take; this.shown += take;
      this.open.textContent = r[2].slice(0, this.used);
      if (this.used > r[2].length) { this.open = null; this.at++; } else break;
    }
    if (this.shown < this.total) this.open?.classList.add('cur');
    if (bulk.childNodes.length) { this.pre.append(bulk); if (this.total) this.pre.scrollTop = this.pre.scrollHeight; }
  }
}

function show(page) {
  $('slot').replaceChildren(...(page ? [page.el] : []));
  $('slot').classList.toggle('empty', !page);
}
const heard = () => pairs.some(p => p.agent === brand) || logs.some(l => l.source === brand) || [...items.values()].some(i => i.source === brand);
const lastDone = fits => [...items.values()].findLast(i => i.status === 'done' && fits(i));
/* 쉬는 동안에는 가장 최근 코드를 멈춘 채로 계속 보여 준다 */
let rest = null;
function idle() {
  const recent = active && lastDone(mine);
  if (recent) {
    if (rest?.id !== recent.id) {
      const page = new Page(recent.file, recent.rows);
      page.type(Infinity);
      page.tell(() => page.lines || !recent.removed ? tr('recent.lines', { n: page.lines }) : tr('recent.removed', { n: recent.removed }));
      rest = { id: recent.id, page };
    }
    if (!rest.page.el.isConnected) { show(rest.page); restEnd(); }
    return;
  }
  // 작은 창에는 코드만 보여 준다. AI를 직접 고르지 않았으면 코드가 있는 AI로 바꾼다.
  const other = active && isMini() && !chosen && lastDone(i => AGENTS[i.source] && i.source !== brand);
  if (other) { choose(other.source); return; }
  $('slot').classList.add('empty');
  const why = !active ? 'idle.off'
    : isMini() ? (chosen && !heard() ? 'silent.' + brand : 'idle.none')
    : !heard() ? 'silent.' + brand      // 고른 AI의 신호가 한 번도 없었다
    : !running().length || !logs.some(mine) ? 'idle.ask' : '';
  if (why) { $('slot').replaceChildren(el('div', 'idle', tr(why, { agent: AGENTS[brand] }))); return; }
  const feed = el('div', 'feed');
  feed.append(el('b', '', tr('idle.now')),...logs.filter(mine).slice(-14).map(logLine));
  $('slot').replaceChildren(feed);
}

/* 화면에 붙어 있을 때만 스크롤이 먹으므로, 붙인 뒤와 창 크기가 바뀐 뒤에 끝줄로 맞춘다 */
function restEnd() { if (rest?.page.el.isConnected) rest.page.pre.scrollTop = rest.page.pre.scrollHeight; }
addEventListener('resize', restEnd);

/* 고른 AI와 프로젝트에 해당하는 조각이나 기록인지 */
const mine = l => l.source === brand && (!pinned || l.project === pinned);
function logLine(l) {
  const p = el('p');
  p.append(el('time', '', timeOf(l.ts)), said(l, 'text'));
  return p;
}
const quiet = () => !now && !waiting.length && !view;

/* ---- 작업 흐름 ---- */
const net = new FlowView($('flow'), { about, pick, wake: () => wake() });
const same = item => cell => cell.file === item.file && cell.tool === item.tool;      // 그 코드를 쓴 작업 칸인지
let shown = null, choice = null;      // 보고 있는 세션, 사용자가 직접 고른 세션
const live = f => f.busy || f.helpers.some(h => h.busy);

/* 코드 칸의 상태는 실제 작업보다 늦게 재생되는 코드에 맞춘다 */
function about(cell) {
  const item = cell.file && [...items.values()].findLast(i => same(i)(cell));
  if (!item) return { busy: cell.state === 'run' };
  const area = areaOf(item), playing = now?.item.id === item.id, queued = waiting.some(i => i.id === item.id), bad = item.status === 'failed';
  const busy = !bad && (item.status === 'pending' || queued || (playing && !now.landed));
  const size = item.added || !item.removed ? tr('cell.added', { n: item.added }) : tr('cell.removed', { n: item.removed });
  return { busy, bad, hold: playing || queued, picked: picked && pickedFile === cell.file,
    note: bad ? tr('note.unused') : queued ? tr('note.queued') : busy ? tr(item.new ? 'note.writing' : 'note.editing') : [size, area && areaName(area)].filter(Boolean).join(' · ') };
}
function pick(cell) {
  const area = areaOf({ project, file: cell.file });
  if (!area || (picked && pickedFile === cell.file)) { unpick(); return; }
  picked = area.id; pickedFile = cell.file;
  drawFiles(); net.sync();
}
function unpick() { picked = pickedFile = null; closeView(); drawFiles(); net.sync(); }
/* 보던 세션이 일하는 동안에는 그대로 두고, 끝났으면 가장 최근에 움직인 세션을 보여 준다 */
function drawFlow() {
  if (!active) return;
  const all = [...flows.values()].filter(f => f.agent === brand && f.project === project).sort((a, b) => b.ts - a.ts);
  if (!all.some(f => f.session === choice)) choice = null;
  let f = all.find(f => f.session === (choice ?? shown));
  if (!f || (!choice && !live(f) && now?.item.session !== f.session)) f = all.find(live) ?? all[0] ?? null;
  shown = f?.session ?? null;
  const together = all.filter(live);
  if (f && !together.includes(f)) together.push(f);
  $('sessions').hidden = together.length < 2;
  $('sessions').replaceChildren(...(together.length < 2 ? [] : together.sort((a, b) => a.session < b.session ? -1 : 1).map((s, i) => {
    const b = el('button', live(s) ? 'busy' : '', s.ask || tr('flow.task', { n: i + 1 }));
    b.title = s.ask; b.setAttribute('aria-pressed', s === f);
    b.onclick = () => { choice = s.session; drawFlow(); };
    return b;
  })));
  net.show(f);
}
/* 코드가 들어갈 자리: 그 코드의 작업 칸, 흐름이 안 보이거나 칸이 없으면 프로젝트 칸, 작은 창이면 AI 탭 */
const landing = item => [folded ? null : net.find(same(item))?.box,$('projects').querySelector('.here'), $('brands').querySelector('[aria-pressed=true]')].find(e => e?.offsetParent);

/* ---- 아래 줄: 안내 또는 고른 코드의 담당 영역 ---- */
let note = null;      // [문장 이름, 값]
function say(key, values) {
  if (key === note?.[0] && values?.file === note?.[1]?.file) return;
  note = key ? [key, values] : null;
  if (!picked) drawFiles();
}
function drawFiles() {
  const box = $('files'), map = maps.get(project), n = map?.nodes.find(x => x.id === picked);
  if (!n) { picked = pickedFile = null; box.replaceChildren(el('span', '', note ? tr(...note) : '')); return; }
  const rename = el('button', '', tr('area.rename'));
  rename.onclick = () => {
    const input = el('input'), before = areaName(n);
    input.id = 'rename'; input.value = before; input.maxLength = 30; input.setAttribute('aria-label', tr('area.name'));
    const save = el('button', 'main', tr('area.save'));
    save.onclick = () => { if (input.value !== before) post({ project, area: n.id, label: input.value }); unpick(); };      // 그대로 두면 자동 이름으로 남는다
    input.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) save.click(); if (e.key === 'Escape') drawFiles(); };
    box.replaceChildren(input, save);
    input.select();
  };
  const parts = [el('span', '', areaName(n)), rename];
  if (n.files.includes(pickedFile) && map.nodes.length > 1) {
    const file = pickedFile, move = el('select');
    move.id = 'move';
    move.setAttribute('aria-label', tr('area.move'));
    move.append(new Option(tr('area.move'), ''), ...map.nodes.filter(x => x !== n).map(x => new Option(areaName(x), x.id)));
    move.onchange = () => { post({ project, file, area: move.value }); picked = move.value; };
    parts.push(move);
  }
  for (const f of [...n.files].sort((a, b) => (b === pickedFile) - (a === pickedFile)).slice(0, 60)) {      // 고른 파일을 맨 앞에
    const b = el('button', 'f', f.split('/').pop());
    b.title = f;
    b.setAttribute('aria-pressed', f === pickedFile);
    b.onclick = () => openFile(f);
    parts.push(b);
  }
  if (n.files.length > 60) parts.push(el('span', '', tr('area.more', { n: n.files.length - 60 })));
  box.replaceChildren(...parts);
}
async function post(body) {
  const r = await fetch('/config', { method: 'POST', headers: { 'X-Glimpse-Token': token }, body: JSON.stringify(body) });
  if (!r.ok) say('error.save');
}
async function openFile(file) {
  const from = project, r = await fetch('/file?' + new URLSearchParams({ t: token, project: from, file }));
  if (project !== from) return;
  if (!r.ok) { unpick(); say('error.open', { file }); return; }
  const page = new Page(file, await r.json());
  page.type(Infinity);
  page.tell(() => tr('head.file'));
  if (now?.flying) finishItem();
  view = page; pickedFile = file;
  show(page);
  page.pre.scrollTop = 0;
  drawFiles(); net.sync();
}
function closeView() {
  if (!view) return;
  view = null;
  wake();
  if (now) show(now.page); else idle();
}

/* ---- 지니 효과: 코드 페이지가 뱃지에 가까운 쪽부터 늘어나 깔때기처럼 좁아지며 뱃지 안으로 빨려 들어간다 ---- */
const clamp = x => Math.min(1, Math.max(0, x)), ease = x => { x = clamp(x); return x * x * (3 - 2 * x); };
const mix = (a, b, k) => a + (b - a) * k;
class Genie {
  constructor(page) {
    const b = page.getBoundingClientRect();
    this.x = b.x; this.y = b.y; this.w = b.width; this.h = b.height; this.q = Math.max(2, devicePixelRatio);
    this.canvas = el('canvas', 'fly');
    this.canvas.width = innerWidth * this.q; this.canvas.height = innerHeight * this.q;
    // 좁아진 부분의 글자가 거칠어지지 않게 절반씩 줄인 그림을 함께 둔다
    this.sizes = [this.paint(page)];
    while (this.sizes.length < 5) {
      const from = this.sizes.at(-1), c = el('canvas');
      c.width = from.width / 2; c.height = from.height / 2;
      c.getContext('2d').drawImage(from, 0, 0, c.width, c.height);
      this.sizes.push(c);
    }
    document.body.append(this.canvas);
  }
  /* 지금 보이는 페이지를 그대로 그림으로 옮긴다. 줄을 먼저 그리고 머리글로 덮는다. */
  paint(page) {
    const c = el('canvas'), g = this.g = c.getContext('2d'), { x, y, w, h, q } = this;
    c.width = w * q; c.height = h * q;
    g.scale(q, q); g.translate(-x, -y);       // 아래 좌표는 모두 창 기준이다
    const fill = (color, ...box) => { g.fillStyle = color; g.fillRect(...box); };
    fill(getComputedStyle(page).backgroundColor, x, y, w, h);
    const pre = page.querySelector('pre'), view = pre.getBoundingClientRect();
    g.save(); g.beginPath(); g.rect(view.x, view.y, view.width, view.height); g.clip();
    for (let row = pre.lastElementChild; row; row = row.previousElementSibling) {      // 화면에 보이는 줄만 옮긴다
      const r = row.getBoundingClientRect();
      if (r.bottom < view.top) break;
      if (r.top > view.bottom) continue;
      const s = getComputedStyle(row), edge = parseFloat(s.borderLeftWidth);
      fill(s.backgroundColor, r.x, r.y, r.width, r.height);
      fill(s.borderLeftColor, r.x, r.y, edge, r.height);
      if (parseFloat(s.borderTopWidth)) {       // 생략한 자리의 점선
        g.strokeStyle = s.borderTopColor; g.lineWidth = 1; g.setLineDash([3, 3]);
        for (const at of [r.top + .5, r.bottom - .5]) { g.beginPath(); g.moveTo(r.x, at); g.lineTo(r.right, at); g.stroke(); }
        g.setLineDash([]);
      }
      const base = this.text(row, s);
      if (row.dataset.n) {
        const n = getComputedStyle(row, '::before');
        g.fillStyle = n.color; g.textAlign = 'right';
        g.fillText(row.dataset.n, r.x + edge + parseFloat(n.width), base ?? r.y + r.height / 2 + parseFloat(s.fontSize) * .35);
        g.textAlign = 'left';
      }
    }
    g.restore();
    const head = page.querySelector('.head'), r = head.getBoundingClientRect(), s = getComputedStyle(head);
    fill(s.backgroundColor, r.x, r.y, r.width, r.height);
    fill(s.borderBottomColor, r.x, r.bottom - 1, r.width, 1);
    for (const e of head.children) this.text(e, getComputedStyle(e));
    g.strokeStyle = 'rgba(237,161,44,.6)'; g.lineWidth = 2; g.strokeRect(x, y, w, h);
    return c;
  }
  /* 글자를 화면과 같은 자리에 그리고 첫 줄의 기준선 높이를 돌려준다 */
  text(e, s) {
    const node = e.firstChild, { g, q } = this;
    g.font = s.font; g.fillStyle = s.color;
    if (!node?.data) return null;
    const range = document.createRange(), up = g.measureText('x').fontBoundingBoxAscent;
    range.selectNodeContents(e);
    const first = range.getClientRects()[0], parts = [];
    if (!first) return null;
    if (s.textOverflow === 'ellipsis' && e.scrollWidth > e.clientWidth) {
      let text = node.data;
      while (text && g.measureText(text + '…').width > e.clientWidth) text = text.slice(0, -1);
      parts.push([text + '…', first.x, first.y]);
    } else if (range.getBoundingClientRect().height < first.height * 1.5 && !node.data.includes('\t')) parts.push([node.data, first.x, first.y]);
    else {      // 여러 줄로 접혔거나 탭이 있으면 이어진 글자끼리 나눠 그린다
      let part = null, at = 0;
      for (const letter of node.data) {
        range.setStart(node, at); range.setEnd(node, at += letter.length);
        const r = [...range.getClientRects()].at(-1);      // 접힌 줄의 첫 글자는 윗줄 끝의 빈 자리도 함께 돌려준다
        if (!r || letter === '\t') { part = null; continue; }
        if (!part || Math.abs(part[2] - r.y) > r.height / 2) parts.push(part = ['', r.x, r.y]);
        part[0] += letter;
      }
    }
    if (s.textShadow !== 'none') { g.shadowColor = s.textShadow.match(/^rgba?\([^)]*\)/)?.[0] ?? 'transparent'; g.shadowBlur = 10 * q; }
    for (const [text, x, y] of parts) {
      g.fillText(text, x, y + up);
      if (s.textDecorationLine === 'line-through') g.fillRect(x, y + up - parseFloat(s.fontSize) * .3, g.measureText(text).width, 1);
    }
    g.shadowColor = 'transparent';
    return first.y + up;
  }
  /* k: 0에서 1까지, to: 들어갈 뱃지의 자리 */
  draw(k, to) {
    const g = this.canvas.getContext('2d'), { x, y, w, h, q } = this;
    g.setTransform(q, 0, 0, q, 0, 0); g.clearRect(0, 0, this.canvas.width, this.canvas.height); g.imageSmoothingQuality = 'high';
    g.save(); g.beginPath(); g.rect(0, 0, this.canvas.width, this.canvas.height); g.rect(to.x, to.y, to.w, to.h); g.clip('evenodd');      // 뱃지 뒤로 들어간다
    // 페이지와 뱃지가 더 떨어진 쪽(가로나 세로)으로 빨려 들어간다
    const gapX = Math.max(to.x - x - w, x - to.x - to.w), gapY = Math.max(to.y - y - h, y - to.y - to.h), across = gapX >= gapY;
    const [p, size, c, wide, tp, tsize, tc, twide] = across ? [x, w, y, h, to.x, to.w, to.y, to.h] : [y, h, x, w, to.y, to.h, to.x, to.w];
    const ahead = tp + tsize / 2 > p + size / 2, tail = ahead ? p : p + size, lead = ahead ? p + size : p, mouth = tp + tsize / 2, dir = ahead ? 1 : -1;
    const slim = Math.min(twide * .6, 60), m0 = tc + (twide - slim) / 2, m1 = m0 + slim;
    const bend = ease(k / .5), front = mix(lead, mouth, ease(k / .45)), slide = clamp((k - .3) / .7) ** 1.9;      // 먼저 휘어 닿고, 이어서 점점 빠르게 빨려 든다
    const rear = tail + (mouth - tail) * slide, n = 320, length = Math.abs(front - rear) + Math.abs(mouth - tail) * slide * .6;
    for (let i = 0; i < n; i++) {
      const a = rear + dir * length * i / n, b = rear + dir * length * (i + 1) / n;
      if ((a - mouth) * dir > 0) break;
      const near = ease((a - tail) / (mouth - tail)) * bend, low = mix(c, m0, near), high = mix(c + wide, m1, near), u = ahead ? i / n : 1 - (i + 1) / n;
      const pic = this.sizes[Math.min(4, Math.max(0, Math.floor(Math.log2(wide / (high - low)) + .3)))], at = Math.min(a, b), d = Math.abs(b - a) + .5;
      if (across) g.drawImage(pic, u * pic.width, 0, pic.width / n, pic.height, at, low, d, high - low);
      else g.drawImage(pic, 0, u * pic.height, pic.width, pic.height / n, low, at, high - low, d);
    }
    g.restore();
  }
}

/* ---- 재생 ---- */
function select(root) {
  if (project === root) return;
  project = root; picked = pickedFile = view = null;
  drawFlow(); drawFiles(); drawTabs(); drawLogs();
}
function start(item) {
  if (!choice && flows.has(item.session)) shown = item.session;
  select(item.project);
  const page = new Page(item.file, item.rows);
  // 실제 걸린 시간에 맞추되 기다리기 지루하지 않게 줄인다.
  const real = item.ms ? item.ms / 1000 : page.total / 120;
  now = { item, page, t: 0, length: page.total ? Math.min(8, Math.max(1.2, page.total / 500, real)) : 0.8, end: null };
  show(page);
  drawFlow();
}
/* 걸린 시간 */
function took(ms) {
  if (ms == null) return '';
  const all = Math.round(ms / 1000);
  return ms < 60000 ? tr('time.seconds', { n: fixed(ms / 1000, 1) }) : tr('time.minutes', { m: Math.floor(all / 60), s: all % 60 });
}
/* 페이지 머리에 상태, 줄 수, 걸린 시간을 적는다 */
function tell(key, values) {
  const { page, item } = now;
  page.tell(() => [tr(key, values), tr('head.lines', { n: page.lines }), took(item.ms), waiting.length ? tr('head.queue', { n: waiting.length }) : ''].filter(Boolean).join(' · '));
}
function finishItem() {
  wake();
  if (!now) return;
  now.page.el.remove();
  now.genie?.canvas.remove();
  for (const e of document.querySelectorAll('#projects .hit,#brands .hit')) e.classList.remove('hit');
  now = null;
  drawFlow();
  if (!waiting.length && !view) { idle(); say(); }
}
function step(n) {
  const { item, page } = now, area = areaOf(item), file = item.file, into = { file, area: () => areaName(area) };
  now.t += n;
  if (now.t < now.length) {
    page.type(Math.floor(page.total * now.t / now.length));
    tell(item.past ? 'head.recent' : item.new ? 'head.writing' : 'head.editing', { agent: AGENTS[item.source] });
    say(item.past ? 'say.recent' : item.new ? 'say.writing' : 'say.editing', { file, project: () => projectName(item.project) });
  } else if (now.end == null) {
    page.type(Infinity);
    if (item.status === 'pending') { tell('head.saving'); say('say.saving', { file }); if (waiting.length && now.t > now.length + 3) finishItem(); return; }
    else {
      now.end = now.t;
      const ok = item.status === 'done';
      tell(!ok ? 'note.unused' : area ? 'head.area' : 'note.saved', into);
      page.el.classList.toggle('failed', !ok);
      if (!ok) say('say.failed', { file }); else if (area) say('say.entering', into); else say();
    }
  }
  if (now.end == null) return;
  const p = (now.t - now.end - HOLD) / FLY, spot = area && landing(item);
  if (p < 0) return;
  if (item.status !== 'done' || !spot) { finishItem(); return; }
  if (p < 1 && !calm.matches) { fly(p, spot); return; }
  if (!now.landed) {
    now.landed = true;
    page.el.remove();
    now.genie?.canvas.remove();
    $('slot').classList.add('empty');
    drawProjects();
    net.sync();
    light(item);
    say('say.entered', into);
  }
  if (p > 1 + LAND / FLY) finishItem();
}
function fly(p, spot) {
  if (!now.genie) { now.genie = new Genie(now.page.el); now.page.el.remove(); now.flying = true; $('slot').classList.add('empty'); }
  const b = spot.getBoundingClientRect(), to = { x: b.x, y: b.y, w: b.width, h: b.height };
  if (now.spot !== spot) { now.from = now.to; now.turned = p; now.spot = spot; }      // 날아가는 도중에 흐름을 접거나 펴면 새 자리로 부드럽게 방향을 바꾼다
  if (now.from) { const k = ease((p - now.turned) / .2); for (const key in to) to[key] = mix(now.from[key], to[key], k); }
  now.genie.draw(p, now.to = to);
  if (p > 0.6 && !now.lit) { now.lit = true; light(now.item); }
}
/* 코드가 들어가는 자리를 밝힌다. 작업 칸이 안 보이면 대신 들어가는 칸이나 탭을 밝힌다. */
function light(item) {
  const spot = landing(item);
  if (spot?.matches('.node')) net.hit(same(item)); else spot?.classList.add('hit');
}

/* 보여 줄 코드나 움직이는 흐름이 있을 때만 화면을 갱신한다 */
let last = 0, ticking = false;
function wake() {
  if (ticking) return;
  ticking = true;
  last = performance.now();
  requestAnimationFrame(frame);
}
function frame(t) {
  const gap = (t - last) / 1000;
  last = t;
  if (gap > 3) catchUp();
  if (active && !view) {
    if (!now && waiting.length) start(waiting.shift());
    // 새 코드가 밀리면 그만큼 빨리 넘겨 지금 만드는 코드를 따라잡는다.
    // 칸으로 들어가는 움직임은 알아볼 수 있을 만큼만 빠르게 한다.
    if (now) step(Math.min(0.1, Math.max(0, gap)) * (1 + Math.min(now.end == null ? 5 : 0.6, waiting.length)));
  }
  if (active && net.moving) net.frame();
  ticking = active && ((!view && Boolean(now || waiting.length)) || net.moving);
  if (ticking) requestAnimationFrame(frame);
}
/* 창이 가려진 동안에는 화면이 멈춘다. 다시 보이면 밀린 코드를 건너뛰고 가장 새 코드부터 보여 준다. */
function catchUp() {
  if (!waiting.length) return;
  waiting.splice(0, waiting.length - 1);
  finishItem();
}

/* ---- 탭, 기록, 단추 ---- */
/* 그림 단추의 모양은 모두 여기서 정한다. fill은 채우는 칸, line은 선 */
const SMALL = { line: 'M11 20.5H2V3.5H22V11', fill: 'M14 14H22.8V21.3H14Z' }, PANEL = 'M2 3.5H22V20.5H2Z';
const ICONS = {
  mini: { ...SMALL, line: SMALL.line + 'M5.4 6.9L10.6 12.1M10.6 7.9V12.1H6.4' },      // 화살표가 작은 네모 쪽으로
  full: { ...SMALL, line: SMALL.line + 'M10.6 12.1L5.4 6.9M9.6 6.9H5.4V11.1' },       // 화살표가 바깥쪽으로
  opened: { line: PANEL, fill: 'M5 6.5H9.5V17.5H5Z' },                                 // 흐름이 열려 있다
  folded: { line: PANEL + 'M7 7V17' },
};
const icon = (button, { line, fill = '' }) => { button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${line}"/><path class="fill" d="${fill}"/></svg>`; };
const full = $('mini').cloneNode();      // 작은 창에서 큰 창으로 돌아가는 단추
full.id = 'full'; full.hidden = false; full.dataset.tip = 'view.full';
full.onclick = () => setMini(false);
icon($('mini'), ICONS.mini); icon(full, ICONS.full);
function drawTabs() {
  $('brands').replaceChildren(...Object.keys(AGENTS).map(a => {
    const count = pairs.filter(p => p.agent === a).length, b = el('button', count ? 'busy' : '', AGENTS[a] + (count ? ` ${count}` : ''));
    b.title = count ? tr('tabs.busy', { n: count }) : tr('tabs.none');
    b.setAttribute('aria-pressed', a === brand);
    b.onclick = () => { chosen = true; choose(a); };
    return b;
  }), full);
  drawProjects();
}
/* 고른 AI가 진행 중인 프로젝트를 먼저, 최근에 끝낸 프로젝트를 뒤에 놓는다 */
function drawProjects() {
  const on = running(), recent = [...items.values()].reverse().filter(i => i.source === brand && maps.has(i.project)).map(i => i.project);
  const roots = [...new Set([...on, ...recent])].slice(0, Math.max(5, on.length));
  $('projects').replaceChildren(...roots.map(root => {
    const b = el('button', on.includes(root) ? 'on' : ''), last = logs.findLast(l => l.project === root && l.source === brand);
    b.classList.toggle('here', root === project);
    const name = el('b', '', projectName(root));
    b.append(name, el('small', '', on.includes(root) ? (last ? said(last, 'text') : tr('project.busy')) : tr('project.recent')));
    b.title = root;
    b.setAttribute('aria-pressed', root === pinned);
    b.onclick = () => pin(root === pinned ? null : root);
    return b;
  }), ...(roots.length ? [] : [el('span', '', tr('project.none', { agent: AGENTS[brand] }))]));
}
function choose(agent) {
  if (agent === brand) return;
  brand = agent; pinned = null; picked = pickedFile = null;
  closeView();
  const root = [...running(), [...items.values()].findLast(mine)?.project].find(r => maps.has(r)) ?? null;
  if (root === project) drawFlow(); else select(root);
  filter();
}
function pin(root) {
  pinned = root;
  if (root) { closeView(); select(root); }
  filter();
}
/* 고정과 직접 고른 AI를 풀고, 지금 코드를 쓰는 AI를 따라간다 */
function follow() {
  chosen = false; pinned = null;
  const agent = pairs[0]?.agent ?? [...items.values()].findLast(i => AGENTS[i.source])?.source ?? brand;
  if (agent !== brand && !running().length) choose(agent); else filter();
}
/* 고른 AI나 프로젝트가 아닌 코드는 재생하지 않는다 */
function filter() {
  for (let i = waiting.length - 1; i >= 0; i--) if (!mine(waiting[i])) waiting.splice(i, 1);
  if (now && !mine(now.item)) finishItem();
  if (active && !now) for (const i of items.values()) if (i.status === 'pending' && mine(i) && !waiting.includes(i)) queue(i);
  if (quiet()) { say(); idle(); }
  drawTabs(); drawLogs(); drawFlow();
}
function drawLogs() {
  if ($('history').hidden) return;
  $('history').replaceChildren(...logs.filter(mine).slice(-150).reverse().map(logLine));
}
/* ---- 보기 방식 ---- */
const keep = (key, on) => localStorage.setItem(key, on ? '1' : '');
let folded = false, folding = null;      // 흐름을 접었는지, 접거나 펴는 중인 움직임
function endFold() {
  const main = document.querySelector('main');
  folding?.forEach(a => a.cancel()); folding = null;
  main.classList.remove('moving'); main.classList.toggle('solo', folded);
  $('flow').style.width = '';
  restEnd();
}
/* 흐름은 너비를 지킨 채 오른쪽부터 가려지고, 코드는 넓은 너비로 한 번만 배치한 뒤 밀어 움직인다. 줄바꿈을 매 프레임 다시 계산하지 않는다. */
function slide() {
  if (folding) { folding.forEach(a => a.reverse()); return; }      // 움직이는 도중에 다시 누르면 그 자리에서 되돌아간다
  const main = document.querySelector('main'), wide = $('flow'), code = $('slot');
  main.classList.remove('solo');
  const width = wide.offsetWidth, open = code.offsetLeft;
  main.classList.add('solo', 'moving');
  wide.style.width = width + 'px';
  const by = open - code.offsetLeft, way = folded ? 'normal' : 'reverse', time = { duration: 200, easing: 'ease-in-out', direction: way, fill: 'both' };
  restEnd();
  folding = [
    wide.animate([{ clipPath: 'inset(0 0 0 0)' }, { clipPath: 'inset(0 100% 0 0)' }], time),
    code.animate([{ transform: `translateX(${by}px)`, clipPath: `inset(0 ${by}px 0 0)` }, { transform: 'none', clipPath: 'inset(0 0 0 0)' }], time),
  ];
  const mine = folding;
  const done = () => { if (folding === mine) endFold(); };
  folding[1].onfinish = done;
}
function setSolo(on, smooth) {
  folded = on;
  $('flow').inert = on;      // 접힌 화면에는 키보드 초점이 가지 않는다
  if (smooth && !calm.matches) slide(); else endFold();
  const b = $('fold');
  icon(b, on ? ICONS.folded : ICONS.opened);
  b.setAttribute('aria-expanded', !on);
  b.dataset.tip = on ? 'view.unfold' : 'view.fold'; label(b);
  if (on && picked) unpick();
  keep('solo', on);
}
const host = window.webkit?.messageHandlers?.glimpse;      // 맥 앱 안에서만 있다
const isMini = () => document.body.classList.contains('mini');
function setMini(on) {
  if (on && picked) unpick();
  if (folding) endFold();
  document.body.classList.toggle('mini', on);
  // 작은 창에는 이 설정들을 풀 단추가 없으므로 남겨 두지 않는다.
  if (on && !active) setActive(true);
  if (on && (pinned || chosen)) follow();
  if (quiet()) idle();
  keep('mini', on);
  host?.postMessage(on ? 'mini' : 'full');
}
$('fold').onclick = () => setSolo(!folded, true);
$('mini').onclick = () => setMini(true);
$('mini').hidden = !host;
setSolo(Boolean(localStorage.getItem('solo')));
if (host && localStorage.getItem('mini')) setMini(true);

/* 비활성화하면 재생을 멈추고 그동안의 코드는 쌓아 두지 않는다 */
function setActive(on) {
  active = on;
  $('power').dataset.t = active ? 'power.on' : 'power.off'; label($('power'));
  $('power').setAttribute('aria-pressed', active);
  wake();
  if (active) { for (const i of items.values()) if (i.status === 'pending') queue(i); }
  else { waiting.length = 0; finishItem(); net.show(null); }
  if (quiet()) idle();
  drawFlow();
}
$('power').onclick = () => setActive(!active);
$('logs').onclick = () => {
  const on = $('history').hidden;
  $('history').hidden = !on;
  $('logs').setAttribute('aria-pressed', on);
  document.querySelector('main').classList.toggle('logs', on);
  drawLogs();
};

/* ---- 언어: 고르면 보이는 글을 모두 그 자리에서 다시 쓴다 ---- */
function repaint() {
  label(document); label(full);
  net.words();
  for (const page of [now?.page, view, rest?.page]) page?.words();
  drawFoot();
  if (!greeted) return;
  drawTabs(); drawLogs(); drawFlow(); drawFiles(); restEnd();
  if (quiet()) idle();
}
/* 맥 앱의 메뉴와 안내 창도 같은 언어로 바꾼다. 읽지 못하면 영어로 보여 준다. */
const speak = code => learn(code).then(() => host?.postMessage({ language: lang }), () => { if (!table && code !== 'en') return speak('en'); });
languageMenu($('language'), $('languages'), speak);

/* ---- 서버 연결 ---- */
function receive(item, replay) {
  items.set(item.id, item);
  newest = Math.max(newest, item.id);
  if (replay) queue(item);
}
function queue(item) {
  // AI를 직접 고르기 전에는 지금 코드를 쓰는 AI를 따라간다. 작은 창은 다른 AI가 작업 중이어도 새 코드 쪽으로 바꾼다.
  // 작은 창에서 고른 AI의 코드가 하나도 없으면 그 선택 때문에 새 코드를 가리지 않는다.
  if (chosen && isMini() && !mine(item) && !now && !lastDone(mine)) chosen = false;
  const held = now?.item.status === 'pending' && now.t > now.length;      // 다 보여 주고 저장만 기다리는 코드
  const playing = [held ? null : now?.item, ...waiting].some(i => i && !i.past);
  if (!chosen && active && !playing && AGENTS[item.source] && (isMini() || !running().length)) choose(item.source);
  if (waiting.includes(item)) return;
  if (!active || !mine(item)) return;
  if (view) unpick();      // 지난 코드를 보던 중이라도 새 코드를 바로 보여 준다
  waiting.push(item);
  net.sync();
  wake();
  if (now?.item.past) finishItem();      // 지난 코드보다 새 코드가 먼저다
}
let state = 'live.start', latest = null;      // 맨 아래 줄: 연결 상태와 마지막 기록
function drawFoot() {
  $('dot').className = { 'live.start': '', 'live.lost': 'off' }[state] ?? 'on';
  $('live').textContent = tr(state, { agents: () => listing.format(new Set(pairs.map(p => AGENTS[p.agent]))) });
  $('now').textContent = latest ? said(latest, 'text') : '';
}
const source = new EventSource('/events?t=' + encodeURIComponent(token));
const on = (kind, run) => source.addEventListener(kind, e => run(JSON.parse(e.data)));
const setBusy = list => { pairs = list; state = pairs.length ? 'live.busy' : 'live.idle'; drawFoot(); };
let greeted = false;
on('hello', d => {
  // 처음 연결할 때 지난 기록은 재생하지 않고, 다시 연결할 때는 놓친 것만 이어서 재생한다.
  for (const m of d.maps) maps.set(m.project, m);
  flows.clear();
  for (const f of d.flows) flows.set(f.session, f);
  logs = d.logs; setBusy(d.busy);
  if (!chosen && !greeted) brand = pairs[0]?.agent ?? d.items.findLast(i => AGENTS[i.source])?.source ?? brand;
  for (const i of d.items) {
    const old = items.get(i.id);
    if (old) old.status = i.status; else receive(i, greeted ? i.id > newest :i.status === 'pending');
  }
  newest = Math.max(newest, d.serial);
  const again = greeted;
  greeted = true;
  const recent = d.items.filter(i => i.status === 'done' && maps.has(i.project) && mine(i)).at(-1);
  if (!project) project = [recent?.project, ...running()].find(r => maps.has(r)) ?? null;
  // 켜자마자 빈 화면이 되지 않게 최근 코드를 한 번 보여 준다
  if (!again && recent && !view && !now && !waiting.length) waiting.push({ ...recent, past: true });
  wake();
  drawTabs(); drawFlow(); drawLogs();
  if (quiet()) idle();
});
on('flow', f => {
  flows.delete(f.session); flows.set(f.session, f);
  for (const old of [...flows.keys()].slice(0, -60)) flows.delete(old);
  if (f.agent === brand && f.project === project) drawFlow();
});
on('map', m => {
  if (!m.nodes.length) {      // 폴더가 지워진 프로젝트는 화면에서 뺀다
    maps.delete(m.project);
    if (pinned === m.project) pinned = null;
    if (project === m.project) select([...maps.keys()].at(-1) ?? null); else drawTabs();
    return;
  }
  maps.set(m.project, m);
  if (!project) { project = m.project; drawFlow(); }
  else if (quiet() && !pinned && !picked && running().length && !running().includes(project) && running().includes(m.project)) select(m.project);
  drawTabs();
  if (m.project === project) { net.sync(); if (picked) drawFiles(); }
});
on('item', i => receive(i, true));
on('status', d => { const i = items.get(d.id); if (i) { i.status = d.status; net.sync(); } });
on('busy', d => {
  setBusy(d);
  if (!chosen && quiet() && pairs.length && !running().length) choose(pairs[0].agent);
  drawTabs(); if (quiet()) idle();
});
on('log', l => { logs = [...logs.slice(-399), l]; latest = l; drawFoot(); drawLogs(); drawProjects(); if (quiet()) idle(); });
source.onerror = () => { state = 'live.lost'; drawFoot(); };
speak(lang);
