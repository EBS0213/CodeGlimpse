'use strict';
/* 화면의 언어: 고른 언어의 번역 파일(lang/*.json) 하나만 읽고, 빠진 문장이 있을 때만 영어 파일을 더 읽는다. */
const LANGS = { en: 'English', zh: '简体中文', ko: '한국어', ja: '日本語', es: 'Español', pt: 'Português', de: 'Deutsch', fr: 'Français', it: 'Italiano', ru: 'Русский' };
const known = code => { code = String(code ?? '').slice(0, 2).toLowerCase(); return Object.hasOwn(LANGS, code) ? code : null; };

/* 기본은 영어. 'lang'은 Language 단추로 직접 골랐을 때만 저장하므로, 맥의 언어와 상관없이 고른 언어만 따른다. */
let lang = known(localStorage.getItem('lang')) ?? 'en';
let table = null, spare = null, plural, digits, clock, listing;

const load = async code => { const r = await fetch(`/lang/${code}.json`); if (!r.ok) throw new Error(code); return r.json(); };
async function learn(code) {
  lang = code;
  const got = await load(code);
  if (lang !== code) return;      // 읽는 사이에 다른 언어를 골랐다
  table = got;
  plural = new Intl.PluralRules(code);
  digits = new Intl.NumberFormat(code, { maximumFractionDigits: 2 });
  listing = new Intl.ListFormat(code, { style: 'short', type: 'unit' });
  clock = new Intl.DateTimeFormat(code, { hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: code === 'en' ? 'h12' : 'h23' });
  document.documentElement.lang = code === 'zh' ? 'zh-Hans' : code;
  repaint();
}

/* 문장 이름과 값으로 고른 언어의 문장을 만든다. 개수 n이 있으면 그 언어의 규칙에 맞는 꼴을 쓴다. */
function tr(key, values = {}) {
  if (!table) return '';
  let text = table[key] ?? spare?.[key];
  if (text == null) {
    if (!spare) { spare = {}; load('en').then(d => { spare = d; repaint(); }, () => {}); }
    return '';
  }
  if (typeof text === 'object') text = text[plural.select(Number(values.n))] ?? text.other;
  return text.replace(/\{(\w+)\}/g, (_, name) => {
    let v = values[name];
    if (typeof v === 'function') v = v();
    return typeof v === 'number' ? digits.format(v) : v ?? '';
  });
}
/* 서버가 보낸 [문장 이름, 값]을 쓴다. 예전 기록이나 다른 버전의 맥이 보낸 것은 받은 글을 그대로 보여 준다. */
function said(o, field) {
  const s = o[field + 'Say'];
  return Array.isArray(s) && table && Object.hasOwn(table, s[0]) ? tr(s[0], s[1]) : o[field] ?? '';
}
const timeOf = ts => {
  const at = new Date(ts * 1000);
  if (!clock) return '';
  return lang === 'en' ? clock.format(at) : clock.formatToParts(at).filter(p => p.type !== 'literal').map(p => p.value).join(':');
};
/* 바뀌지 않는 글자: data-t는 내용, data-name은 읽어 주는 이름, data-tip은 풀이말 */
function label(root) {
  const each = (name, run) => { for (const e of [root, ...root.querySelectorAll(`[data-${name}]`)]) if (e.dataset?.[name]) run(e, tr(e.dataset[name])); };
  each('t', (e, s) => { e.textContent = s; });
  each('name', (e, s) => e.setAttribute('aria-label', s));
  each('tip', (e, s) => { e.title = s; e.setAttribute('aria-label', s); });
}

/* ---- Language 단추 ---- */
function languageMenu(button, list, chose) {
  const open = on => {
    list.hidden = !on;
    button.setAttribute('aria-expanded', on);
    if (on) (list.querySelector('[aria-checked=true]') ?? list.firstChild).focus();
  };
  for (const [code, name] of Object.entries(LANGS)) {
    const b = document.createElement('button');
    b.textContent = name; b.lang = code === 'zh' ? 'zh-Hans' : code; b.tabIndex = -1;
    b.setAttribute('role', 'menuitemradio'); b.setAttribute('aria-checked', code === lang);
    b.onclick = () => {
      for (const other of list.children) other.setAttribute('aria-checked', other === b);
      open(false); button.focus();
      localStorage.setItem('lang', code);
      chose(code);
    };
    list.append(b);
  }
  button.onclick = () => open(list.hidden);
  button.onkeydown = e => { if (e.key === 'ArrowDown') { e.preventDefault(); open(true); } };
  list.onkeydown = e => {
    const all = [...list.children], at = all.indexOf(document.activeElement);
    const to = { ArrowDown: (at + 1) % all.length, ArrowUp: (at + all.length - 1) % all.length, Home: 0, End: all.length - 1 }[e.key];
    if (to != null) { e.preventDefault(); all[to].focus(); }
    if (e.key === 'Escape') { e.preventDefault(); open(false); button.focus(); }
    if (e.key === 'Tab') open(false);
  };
  addEventListener('pointerdown', e => { if (!list.hidden && !list.contains(e.target) && !button.contains(e.target)) open(false); });
}
