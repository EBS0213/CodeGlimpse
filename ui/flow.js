'use strict';
/* 작업 흐름과 토큰: 가운데 AI에서 작업 칸과 도우미로 이어지는 그림. 모양만 맡고, 코드 재생은 app.js가 맡는다. */
const TONE = { read: '#eda12c', write: '#00d395', again: '#5b4a2a' };
const MOST = 8, ROW = 50, SETTLE = 2.3;       // 작업 칸의 최대 개수, 칸 한 줄의 높이, 움직임이 모두 끝나는 시간(초)
const fixed = (n, d) => n.toLocaleString(lang, { minimumFractionDigits: d, maximumFractionDigits: d });
const short = n => n < 1000 ? String(Math.round(n)) : n < 1e6 ? fixed(n / 1000, 1) + 'k' : fixed(n / 1e6, 2) + 'M';

/* 겹치지 않는 자리: 왼쪽 줄은 코드, 오른쪽 줄은 도우미와 다른 작업, 가운데 아래는 남는 작업 */
function places(w, h, helpers) {
  const cw = Math.min(150, Math.max(96, w * .26)), n = Math.min(6, Math.max(1, Math.floor((h - 4) / ROW))), y = i => (i + .5) * h / n;
  const r = Math.max(30, Math.min(56, h / 2 - 12, (w - 2 * cw - 16) / 2 - 12)), hub = { x: w / 2, y: h / 2, r };
  const small = Math.min(42, cw / 2 - 9), need = Math.ceil((2 * small + 18) / (h / n));
  const count = Math.min(helpers, 3, Math.max(n >= need ? 1 : 0, Math.floor((n - 1) / need))), free = n - count * need, taken = new Set(), helps = [];
  for (let i = 0; i < count; i++) {
    const from = i * need + Math.round((i + 1) * free / (count + 1));
    for (let j = 0; j < need; j++) taken.add(from + j);
    helps.push({ x: w - cw / 2 - 6, y: (y(from) + y(from + need - 1)) / 2, r: small });
  }
  const spots = [];
  for (let i = 0; i < n; i++) {
    spots.push({ key: 'L' + i, side: 'left', x: cw / 2 + 6, y: y(i) });
    if (!taken.has(i)) spots.push({ key: 'R' + i, side: 'right', x: w - cw / 2 - 6, y: y(i) });
  }
  const roomy = h / 2 - r - 14 > 52;
  if (roomy) {
    const two = w > 4 * cw + 48;
    for (const [i, x] of (two ? [w / 2 - cw / 2 - 6, w / 2 + cw / 2 + 6] : [w / 2]).entries()) spots.push({ key: 'B' + i, side: 'low', x, y: h - 27 });
  }
  return { cw, hub, helps, spots, ask: roomy && w - 2 * cw - 32 >= 96 ? { x: w / 2, y: 27, w: Math.min(220, w - 2 * cw - 32) } : null };
}

class FlowView {
  /* about: 칸에 딸린 코드의 상태 {busy, hold, bad, note}, pick: 코드 칸을 눌렀을 때 */
  constructor(root, { about, pick, wake }) {
    Object.assign(this, { root, about, pick, wake, data: null, cells: new Map(), hubs: new Map(), until: 0, time: 0 });
    this.sum = el('div', 'sum');
    this.sums = [['token.used'], ['token.new', TONE.read], ['token.out', TONE.write], ['token.cached', TONE.again]].map(([name, color]) => {
      const box = el('div'), head = el('small'), text = el('span'), value = el('b');
      if (color) { const mark = el('i'); mark.style.background = color; head.append(mark); }
      text.dataset.t = name; box.dataset.tip = name + '.tip';
      head.append(text); box.append(head, value); this.sum.append(box);
      return value;
    });
    this.net = el('div', 'net'); this.canvas = el('canvas'); this.pen = this.canvas.getContext('2d');
    this.idle = el('div', 'idle'); this.idle.dataset.t = 'flow.idle';
    this.ask = el('div', 'node ask'); this.ask.append(el('b'), el('small')); this.ask.lastChild.dataset.t = 'flow.ask';
    this.main = this.circle('main'); this.more = el('span', 'more');
    this.net.append(this.canvas, this.ask, this.main, this.more, this.idle);
    this.bars = el('div', 'bars'); this.count = el('span'); this.columns = el('section');
    const line = el('p'); line.append(el('span'), this.count); line.firstChild.dataset.t = 'token.each'; this.bars.append(line, this.columns);
    root.append(this.sum, this.net, this.bars);
    new ResizeObserver(() => requestAnimationFrame(() => { this.settle(); this.sync(); })).observe(this.net);
  }
  circle(cls) {
    const e = el('div', 'hub ' + cls);
    e.append(e.name = el('b'), e.value = el('span'), e.note = el('small'));
    return e;
  }
  words() { this.sync(); }      // 언어가 바뀌면 칸의 글을 다시 쓴다. 바뀌지 않는 글자는 label()이 쓴다
  get visible() { return this.net.clientWidth > 0; }
  now() { return performance.now() / 1000; }
  /* 움직임 없이 마지막 모습으로 둔다 */
  settle() { for (const c of this.cells.values()) { c.born = c.done = c.plusAt = -9; c.x = null; } }

  show(data) {
    const other = data?.session !== this.data?.session;
    if (other) { for (const c of this.cells.values()) c.box.remove(), c.plus.remove(); this.cells.clear(); }
    this.data = data;
    this.sync(other);
  }

  /* 받은 내용에 맞춰 칸을 만들고 자리를 정한다 */
  sync(fresh) {
    const d = this.data, t = this.now();
    this.idle.hidden = !!d; this.main.hidden = this.ask.hidden = !d;
    if (!this.visible) return;
    this.numbers();
    if (!d) { for (const h of this.hubs.values()) h.remove(); this.hubs.clear(); this.more.hidden = true; this.draw(t); return; }
    const w = this.net.clientWidth, h = this.net.clientHeight, helpers = [...d.helpers].sort((a, b) => b.busy - a.busy);
    const at = this.at = places(w, h, helpers.length);
    this.helpers(helpers, at, t, fresh);

    const given = new Map(d.cells.map(c => [c.id, c]));
    for (const [id, data] of given) {
      const c = this.cells.get(id);
      if (!c) this.cells.set(id, this.make(data, t, fresh));
      else { if (data.plus && !c.data.plus) c.plusAt = t; c.data = data; }
    }
    for (const c of this.cells.values()) c.is = this.about(c.data);
    // 재생을 기다리는 코드, 진행 중인 작업, 최근 작업 순으로 자리를 준다
    const rank = c => (c.is.hold ? 2 : 0) + (c.is.busy ? 1 : 0);
    const list = [...this.cells.values()].filter(c => given.has(c.data.id) || c.is.hold).sort((a, b) => rank(b) - rank(a) || b.data.ts - a.data.ts);
    const chosen = new Set(list.slice(0, Math.min(MOST, at.spots.length))), spots = new Map(at.spots.map(s => [s.key, s])), leaving = new Set();
    for (const [id, c] of this.cells) {
      if (chosen.has(c)) { c.gone = null; continue; }
      if (c.slot && c.gone == null) { c.gone = t; leaving.add(c.slot); }
      if (!c.slot || calm.matches || t - c.gone > .35) { c.box.remove(); c.plus.remove(); if (!given.has(id)) this.cells.delete(id); c.slot = c.x = null; }
    }
    const used = new Set();
    for (const c of chosen) if (spots.has(c.slot) && !used.has(c.slot)) used.add(c.slot); else c.slot = null;
    for (const c of [...chosen].sort((a, b) => a.data.ts - b.data.ts)) {
      if (!c.slot) {
        const from = this.source(c), cost = s => ({ code: { left: 0, low: 1e3, right: 2e3 }, help: { right: 0, low: 200, left: 3e3 }, plain: { right: 0, low: 0, left: 1e3 } })[c.data.file ? 'code' : c.data.hub ? 'help' : 'plain'][s.side] + Math.hypot(s.x - from.x, s.y - from.y);
        const spot = at.spots.filter(s => !used.has(s.key)).sort((a, b) => cost(a) - cost(b))[0];
        c.slot = spot.key; used.add(spot.key);
        if (leaving.has(spot.key) && !fresh) c.born = t + .35;      // 먼저 있던 칸이 사라진 뒤에 나타난다
      }
      Object.assign(c, { tx: spots.get(c.slot).x, ty: spots.get(c.slot).y });
      if (c.x == null || calm.matches) { c.x = c.tx; c.y = c.ty; }
      if (!c.box.isConnected) this.net.append(c.box, c.plus);
      this.dress(c, t, at.cw);
    }
    if (at.ask && d.ask) {
      this.ask.hidden = false; this.ask.firstChild.textContent = this.ask.title = d.ask;
      this.ask.style.width = at.ask.w + 'px'; this.put(this.ask, at.ask);
    } else this.ask.hidden = true;
    if (d.run !== this.run) { this.run = d.run; this.asked = fresh ? -9 : t; }
    this.place(this.main, at.hub, AGENTS[d.agent], d.main, d.busy);
    this.until = fresh ? t : Math.max(this.until, t + SETTLE);
    this.draw(t);
    this.wake();
  }
  make(data, t, fresh) {
    const box = el(data.file ? 'button' : 'div', 'node'), c = { data, box, plus: el('span', 'plus'), born: fresh ? -9 : t, done: fresh ? -9 : null, plusAt: -9, slot: null, x: null };
    if (data.file) { box.classList.add('file'); box.onclick = () => this.pick(c.data); }
    box.append(el('b'), el('small'));
    return c;
  }
  dress(c, t, width) {
    const { data, is, box } = c, bad = is.bad || data.state === 'bad';
    if (is.busy) c.done = null; else c.done ??= Math.max(t, c.born + .4);
    for (const [name, on] of Object.entries({ run: is.busy, bad: !is.busy && bad, ok: !is.busy && !bad, picked: is.picked })) box.classList.toggle(name, !!on);
    if (data.file) box.setAttribute('aria-pressed', !!is.picked);
    box.firstChild.textContent = said(data, 'name');
    box.lastChild.textContent = (is.note ?? said(data, 'note')) +(data.plus && !is.busy && !data.file ? ` · +${short(data.plus)}` : '');      // 코드 칸은 좁아서 풀이말에만 적는다
    box.title = (data.file ?? said(data, 'name')) + (data.plus ? '\n' + tr('token.grew', { n: short(data.plus) }) : '');
    c.plus.textContent = data.plus ? '+' + short(data.plus) : '';
    box.style.width = width + 'px';
  }
  helpers(list, at, t, fresh) {
    const shown = list.slice(0, at.helps.length), ids = new Set(shown.map(h => h.id));
    for (const [id, e] of this.hubs) if (!ids.has(id)) { e.remove(); this.hubs.delete(id); }
    // 순서가 바뀌어도 자리를 지키도록 번호순으로 놓는다
    shown.sort((a, b) => this.data.helpers.indexOf(a) - this.data.helpers.indexOf(b)).forEach((h, i) => {
      let e = this.hubs.get(h.id);
      if (!e) { e = this.circle('help'); e.born = fresh ? -9 : t; e.done = fresh ? -9 : null; this.hubs.set(h.id, e); this.net.append(e); }
      if (h.busy) e.done = null; else e.done ??= t;
      e.at = at.helps[i]; e.busy = h.busy; e.parts = h.total;
      this.place(e, e.at, h.name || tr('flow.helper'), h.total, h.busy);
    });
    const rest = list.length - shown.length, last = at.helps.at(-1);
    this.more.hidden = !rest;
    if (rest) { this.more.textContent = tr('flow.more', { n: rest }); this.put(this.more, last ? { x: last.x, y: last.y + last.r - 3 } : { x: at.hub.x, y: at.hub.y + at.hub.r - 3 }); }
  }
  place(e, at, name, total, busy) {
    e.style.width = e.style.height = at.r * 2 - 10 + 'px';
    e.name.textContent = e.title = name;
    e.value.textContent = total ? short(total[0] + total[1]) : '';
    e.note.textContent = tr(!total ? 'token.none' : busy ? 'flow.busy' : 'flow.done');
    this.put(e, at);
  }
  put(e, at) { e.style.transform = `translate(${at.x}px,${at.y}px) translate(-50%,-50%)`; }
  numbers() {
    const d = this.data, total = d?.total;
    [total && total[0] + total[1], total?.[0], total?.[1], total?.[2]].forEach((v, i) => { this.sums[i].textContent = v == null ? '–' : short(v); });
    this.count.textContent = !d ? '' : total ? tr('token.count', { n: d.count }) : tr('token.none');
    const bars = d?.bars ?? [], top = Math.max(1, ...bars.map(b => b[0] + b[1]));
    while (this.columns.children.length > bars.length) this.columns.lastChild.remove();
    while (this.columns.children.length < bars.length) { const c = el('div'); c.append(el('i'), el('i')); this.columns.append(c); }
    bars.forEach(([read, write, helper], i) => {
      const c = this.columns.children[i];
      c.firstChild.style.height = read / top * 100 + '%'; c.lastChild.style.height = write / top * 100 + '%';
      c.classList.toggle('sub', !!helper);
      c.title = tr(helper ? 'token.bar.helper' : 'token.bar', { new: short(read), out: short(write) });
    });
  }

  source(c) { return this.hubs.get(c.data.hub)?.at ?? this.at.hub; }
  /* 코드가 들어갈 칸. 보이지 않으면 없음 */
  find(match) { const c = [...this.cells.values()].find(c => match(c.data)); return c && c.slot && c.gone == null && this.visible ? c : null; }
  hit(match) { const c = this.find(match); if (c) { c.hit = this.now() + 1.1; this.until = Math.max(this.until, c.hit + .1); } }

  /* 진행 중인 일이나 끝나지 않은 움직임이 있을 때만 화면을 갱신한다 */
  get moving() {
    if (!this.visible || !this.data) return false;
    if (this.now() < this.until) return true;
    return !calm.matches && (this.data.busy || [...this.hubs.values()].some(h => h.busy) || [...this.cells.values()].some(c => c.slot && c.is?.busy));
  }
  frame() {
    const t = this.now();
    if (t - this.time < .03) return;                          // 초당 30번이면 충분하다
    if ([...this.cells.values()].some(c => c.gone != null && t - c.gone > .35)) this.sync();
    this.draw(t);
  }
  draw(t) {
    const w = this.net.clientWidth, h = this.net.clientHeight, q = Math.max(2, devicePixelRatio), { pen, canvas, at, data: d } = this;
    const step = Math.min(.1, t - this.time); this.time = t;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * q) || canvas.height !== Math.round(h * q)) { canvas.width = Math.round(w * q); canvas.height = Math.round(h * q); }
    pen.setTransform(q, 0, 0, q, 0, 0); pen.clearRect(0, 0, w, h);
    if (!d || !at) return;
    const still = calm.matches, since = from => still || from == null ? 99 : t - from;
    if (!this.ask.hidden) this.wire(at.ask, at.hub, since(this.asked), since(this.asked) > .7 ? since(this.asked) - .7 : null, t, true);
    for (const e of this.hubs.values()) {
      const age = since(e.born);
      this.wire(at.hub, e.at, age, e.busy ? null : since(e.done), t);
      e.style.opacity = ease(age / .3);
    }
    for (const c of this.cells.values()) {
      if (!c.slot) continue;
      const age = since(c.born), ended = c.done == null || t < c.done ? null : since(c.done), pull = 1 - Math.exp(-step * 12);
      c.x = Math.abs(c.tx - c.x) < .5 ? c.tx : mix(c.x, c.tx, pull); c.y = Math.abs(c.ty - c.y) < .5 ? c.ty : mix(c.y, c.ty, pull);
      const away = c.gone == null ? 1 : 1 - ease((t - c.gone) / .3), alpha = age < 0 ? 0 : ease(age / .3) * away;
      c.box.style.opacity = alpha; this.put(c.box, c);
      c.box.classList.toggle('hit', t < (c.hit ?? 0));
      if (age > 0 && c.gone == null) this.wire(this.source(c), c, age, ended, t);
      const rise = since(c.plusAt) / 1.4;                     // 늘어난 문맥의 양이 선을 따라 돌아온다
      c.plus.style.opacity = rise < 1 ? Math.sin(Math.PI * rise) : 0;
      if (rise < 1) { const [x, y] = this.along(this.source(c), c)(1 - ease(rise) * .6); this.dot(x, y, 4, TONE.write); this.put(c.plus, { x, y: y - 14 }); }
    }
    this.ring(at.hub, d.main, d.busy, t);
    for (const e of this.hubs.values()) { pen.globalAlpha = ease(since(e.born) / .3); this.ring(e.at, e.parts, e.busy, t); pen.globalAlpha = 1; }
  }
  along(a, b) {
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2 + (b.x - a.x) * .1;
    return u => [(1 - u) ** 2 * a.x + 2 * u * (1 - u) * mx + u * u * b.x, (1 - u) ** 2 * a.y + 2 * u * (1 - u) * my + u * u * b.y];
  }
  dot(x, y, r, color) {
    const { pen } = this;
    pen.fillStyle = pen.shadowColor = color; pen.shadowBlur = 9; pen.beginPath(); pen.arc(x, y, r, 0, 7); pen.fill(); pen.shadowBlur = 0;
  }
  /* age: 시작한 뒤 지난 시간, ended: 끝난 뒤 지난 시간(진행 중이면 null) */
  wire(a, b, age, ended, t, oneWay) {
    const { pen } = this, at = this.along(a, b), grow = ease(age / .35), busy = ended == null;
    pen.beginPath(); for (let i = 0; i <= 24; i++) pen.lineTo(...at(i / 24 * grow));
    pen.strokeStyle = busy ? 'rgba(255,176,0,.75)' : `rgba(237,161,44,${.6 * mix(1, .45, ease(ended / 2))})`; pen.lineWidth = busy ? 1.8 : 1.1; pen.stroke();
    if (calm.matches) return;
    if (busy) for (let i = 0; i < 3; i++) this.dot(...at((t * .8 + i / 3) % 1 * grow), 2.4, '#ffbd5c');      // 일을 시키는 방향
    else if (!oneWay && ended < .6) this.dot(...at(1 - ease(ended / .6)), 4, TONE.write);                     // 결과가 돌아오는 방향
  }
  ring({ x, y, r }, total, busy, t) {
    const { pen } = this, circle = (radius, from, to) => { pen.beginPath(); pen.arc(x, y, radius, from, to); };
    pen.fillStyle = '#0b0b0b'; circle(r + 5, 0, 7); pen.fill();
    pen.lineWidth = r > 45 ? 6 : 5; pen.strokeStyle = '#1c1710'; circle(r, 0, 7); pen.stroke();
    const sum = total ? total[0] + total[1] : 0;
    let from = -Math.PI / 2;
    if (sum) for (const [n, color] of [[total[0], TONE.read], [total[1], TONE.write]]) {
      const to = from + n / sum * Math.PI * 2;
      if (n) { pen.strokeStyle = color; circle(r, from, Math.max(from, to - .04)); pen.stroke(); }
      from = to;
    }
    if (busy && !calm.matches) { pen.lineWidth = 1.5; pen.strokeStyle = 'rgba(255,189,92,.9)'; for (const o of [0, Math.PI]) { circle(r + 7, t * 2.2 + o, t * 2.2 + o + 1); pen.stroke(); } }
  }
}
