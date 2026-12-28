// The band's tablet. Every screen is drawn from what the programs say, a few times a second; what a finger is holding wins until the
// desk has caught up. Nothing is kept to send later: a press that can't get through is dropped, and says so.
'use strict';
const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';');
const clamp = (p) => Math.max(0, Math.min(1, p));
const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const keep = (k, v) => localStorage.setItem(k, JSON.stringify(v));

// ---------------------------------------------------------------- faders: where a level sits
const SCALE = [[0, -100], [0.03, -60], [0.1, -40], [0.28, -20], [0.55, -10], [0.82, 0], [1, 10]];
const toPos = (v) => { if (v <= -100) return 0; for (let i = 1; i < SCALE.length; i++) if (v <= SCALE[i][1]) { const [a, x] = SCALE[i - 1], [b, y] = SCALE[i]; return a + (b - a) * (v - x) / (y - x); } return 1; };
const toDb = (p) => { if (p <= 0.012) return -100; for (let i = 1; i < SCALE.length; i++) if (p <= SCALE[i][0]) { const [a, x] = SCALE[i - 1], [b, y] = SCALE[i]; return Math.round((x + (y - x) * (p - a) / (b - a)) * 10) / 10; } return 10; };
const db = (v) => v <= -59.95 ? 'Off' : (v > 0.04 ? '+' : v < -0.04 ? '\u2212' : '') + Math.abs(v).toFixed(1);
const step = (v, by) => by > 0 && v < -60 ? -60 : v + by < -60 ? -100 : Math.min(10, Math.round((v + by) * 10) / 10);
const TICKS = [10, 5, 0, -5, -10, -20, -40].map((v) => `<i style="bottom:${(toPos(v) * 100).toFixed(1)}%">${v > 0 ? '+' + v : String(v).replace('-', '\u2212')}</i>`).join('');

// ---------------------------------------------------------------- the three programs
const HOUR = 3600e3;
const PROG = {
  auto: { name: 'Auto Mix Live', port: 8766, where: 'Auto Mix Live, Tablet' },
  host: { name: 'Plugin Host', port: 8830, where: 'Plugin Host, Setup, Add a tablet' },
  dmx: { name: 'DMX Suite', port: 8505, where: 'DMX Suite, Setup, phone access' } };
// for each: at (address), key (or the PIN, for DMX Suite), state ('off' not found, 'add' needs a PIN, 'ok'), now (what it last said)
for (const [id, p] of Object.entries(PROG)) Object.assign(p, { id, state: 'off', now: null, meters: null, misses: 0, keys: {} }, load('prog-' + id, { at: '', key: '' }));
const remember = (p) => keep('prog-' + p.id, { at: p.at, key: p.key, keys: p.keys });  // keys: one for each PC it's been added on
const up = (id) => PROG[id].state === 'ok' && !!PROG[id].now;

const call = async (p, path, body) => {
  const headers = p.id === 'dmx' ? { 'X-DMX-Token': p.token ?? '', Cookie: p.cookie ?? '' } : { 'X-Auto-Mix': '1', 'X-Studio': '1', ...(p.key ? { Authorization: 'Bearer ' + p.key } : {}) };
  const r = await net.fetch({ url: `http://${p.at}${path}`, method: body ? 'POST' : 'GET', headers, body: body ? JSON.stringify(body) : undefined, pick: path === '/api/state' && p.id === 'dmx' ? ['master', 'drum', 'blackout', 'haze', 'autopilot', 'standby', 'gig_lock', 'fault'] : undefined });
  try { r.data = JSON.parse(r.text); } catch { r.data = null; }
  return r;
};
const why = (p, r) => r.status === 0 ? `${p.name} didn't answer. Nothing was changed.` : r.data?.error ?? `${p.name} said no (${r.status}).`;
// A press. The answer comes back to whoever asked; what went wrong is shown.
const press = async (id, path, body = {}) => {
  const p = PROG[id];
  if (p.state !== 'ok') { say(`${p.name} isn't connected.`); return false; }
  const r = await call(p, path, body);
  if (r.status === 200 && r.data?.ok !== false) { soon(id); return true; }
  if (r.status === 401) lost(p, true);
  held.clear();
  say(why(p, r)); draw();
  return false;
};
const auto = (what, body) => press('auto', '/tablet/do/' + what, body), host = (what, body) => press('host', '/tablet/do/' + what, body);

const found = (p, state) => { const was = p.state; p.state = state; p.misses = 0; if (was !== state) { remember(p); draw(); } };
const lost = (p, badKey = false) => {
  p.close?.forEach((f) => f()); p.close = null; clearTimeout(p.timer); p.now = p.meters = null;
  if (badKey && p.id !== 'dmx') p.key = '';
  p.state = badKey ? 'add' : 'off'; remember(p); draw();
  // Not while its PIN is being typed. One that needs a PIN is looked at again too: it may have gone, or moved to another PC.
  p.timer = setTimeout(function again() { if (adding === p.id) p.timer = setTimeout(again, 1000); else connect(p); }, badKey ? 5000 : 2000);
};
// DMX Suite lets phones in with its own PIN, and gives a cookie and a token for each sign-in.
const signIn = async (p) => {
  if (!p.key) return 'add';
  const r = await call(p, '/api/login', { pin: p.key });
  if (r.status === 401) { p.key = ''; p.oops = 'That PIN is wrong.'; return 'add'; }
  if (r.status !== 200) { p.oops = r.status === 429 ? r.data?.error : ''; return 'off'; }
  p.cookie = (r.cookie ?? '').split(';')[0];
  p.token = (await call(p, '/')).text.match(/name="dmx-token" content="([^"]*)"/)?.[1] ?? '';
  return p.token ? 'ok' : 'off';
};
const connect = async (p) => {
  clearTimeout(p.timer);
  if (!p.at) return;
  if (p.trying) { p.timer = setTimeout(() => connect(p), 300); return; }
  p.trying = true;
  try {
    if (p.id === 'dmx') {
      const r = await call(p, '/api/state');
      if (r.status === 0 || !/dmx-suite/.test(r.server ?? '')) return lost(p);
      const s = r.status === 200 && p.token ? 'ok' : await signIn(p);
      if (s !== 'ok') return lost(p, s === 'add');
    } else {
      let r = await call(p, '/tablet/hello');
      const spare = p.keys[r.data?.pc];
      if (r.data && !r.data.known && spare && spare !== p.key) { p.key = spare; r = await call(p, '/tablet/hello'); }
      if (r.status !== 200 || r.data?.app !== { auto: 'auto-mix', host: 'plugin-host' }[p.id]) return lost(p);
      p.pc = r.data.pc; p.version = r.data.version;
      if (!r.data.known) { delete p.keys[p.pc]; return lost(p, true); }
      p.keys[p.pc] = p.key;
    }
  } finally { p.trying = false; }
  found(p, 'ok');
  p.close?.forEach((f) => f());
  if (p.id === 'auto') {
    const h = { Authorization: 'Bearer ' + p.key };
    p.close = [net.stream(`http://${p.at}/tablet/events`, h, (s) => { p.now = s; p.heard = Date.now(); draw(); }, (code) => { if (p.state === 'ok') lost(p, code === 401); }),
      net.stream(`http://${p.at}/tablet/meters`, h, (m) => { p.meters = m; }, () => {})];
  } else {
    let live = true;
    p.close = [() => { live = false; }];
    const every = async (path, ms, take) => {
      while (live) {
        const r = await call(p, path);
        if (!live) return;
        if (r.status === 200) { p.misses = 0; take(r.data); } else if (r.status === 401) { p.token = ''; return lost(p, p.id !== 'dmx'); } else if (++p.misses > 2) return lost(p);
        await new Promise((go) => { p.wake = path === '/tablet/meters' ? p.wake : go; setTimeout(go, ms); });
      }
    };
    every(p.id === 'dmx' ? '/api/state' : '/tablet/state', 400, (s) => { p.now = s; draw(); });
    if (p.id === 'host') { every('/tablet/meters', 90, (m) => { p.meters = m; }); every2(() => live); }
  }
};
const soon = (id) => PROG[id].wake?.();
// Look through the home network for whichever aren't here. An address that worked before is always tried first.
let looking = false;
const look = async () => {
  const gone = Object.values(PROG).filter((p) => p.state !== 'ok' && !p.typed && p.id !== adding);
  if (looking || !gone.length) return;
  looking = true;
  const seen = await net.scan(gone.map((p) => p.port));
  looking = false;
  for (const p of gone) {
    const here = seen.filter((a) => a.endsWith(':' + p.port));
    let ours = '';                                       // on two PCs at once: the one this tablet has been added on
    if (p.id !== 'dmx') for (const a of here) {
      const r = await net.fetch({ url: `http://${a}/tablet/hello`, method: 'GET', headers: {} });
      try { if (p.keys[JSON.parse(r.text).pc]) { ours = a; break; } } catch { /* something else on that port */ }
    }
    const to = ours || (p.state === 'off' && !here.includes(p.at) ? here[0] : '');
    if (p.state !== 'ok' && p.id !== adding && to && to !== p.at) { p.at = to; connect(p); }
  }
};
// Auto Mix sends the whole state 5 times a second: if it goes quiet, the network has gone, whatever Android thinks.
setInterval(() => { const p = PROG.auto; if (p.state === 'ok' && p.heard && Date.now() - p.heard > 4000) lost(p); }, 1000);
// Often to start with, as the Wi-Fi can still be waking up, then now and then.
const lookOn = async (n) => { await look(); setTimeout(() => lookOn(n + 1), n < 8 ? 5000 : 60000); };
// The tablet was asleep, or another app was up: don't wait for the next look.
window.woke = () => { for (const p of Object.values(PROG)) { if (p.id === 'auto' && p.state === 'ok' && Date.now() - p.heard > 1500) lost(p); if (p.state !== 'ok' && p.id !== adding) connect(p); } look(); };

// ---------------------------------------------------------------- the screen's own state
let page = 'home', mix = 'main', view = 'Band', sel = null, sound = 'EQ', locked = load('locked', false), toast = '', toastAt = 0;
let rack = 0, tab = 'knobs', choosing = false, settings = {}, all = null, adding = null, typed = '', typing = 'pin';
const chosen = load('chosen', {});                       // plugin name -> the settings shown on the tablet
const say = (t) => { toast = t; toastAt = Date.now(); draw(); };
setInterval(() => { if (toast && Date.now() - toastAt > 8000) { toast = ''; draw(); } }, 1000);

// ---------------------------------------------------------------- fingers
const F = {};                                            // every fader on the screen: {p, text(p), set(p), by(n)}
const held = new Map();                                  // the ones a finger is on, or just left: key -> {p, until}
const at = (key, p) => { const h = held.get(key); return h && h.until > Date.now() ? h.p : p; };
const queue = {};                                        // one move on its way at a time for each fader, then only the latest
const latest = async (key, send) => {
  if (key in queue) { queue[key] = send; return; }
  queue[key] = null;
  for (let go = send; go; ) { const ok = await go(); go = ok === false ? null : queue[key]; queue[key] = null; }
  delete queue[key];
};
const show = (key, p) => $$(`[data-f="${CSS.escape(key)}"]`).forEach((el) => {
  el.style.setProperty('--p', p.toFixed(4));
  const t = F[key]?.text?.(p);
  if (t != null) $$(`[data-t="${CSS.escape(key)}"]`).forEach((b) => { b.textContent = t; });
});
const drags = new Map();                                 // finger -> what it's holding, so two faders can move at once
document.addEventListener('pointerdown', (e) => {
  const el = e.target.closest('[data-f]'), key = el?.dataset.f, f = F[key];
  if (!f || locked || [...drags.values()].some((d) => d.key === key) || el.classList.contains('no')) { if (el?.classList.contains('no') && f?.no) say(f.no); return; }
  const r = el.getBoundingClientRect();
  // The knob moves with your finger from wherever it is. Touching the track never makes it jump.
  drags.set(e.pointerId, { el, key, x: e.clientX, y: e.clientY, size: el.matches('.slide') ? r.width : r.height, flat: el.matches('.slide'), from: at(key, f.p), moved: false });
  try { el.setPointerCapture(e.pointerId); } catch { /* a made-up finger */ }
  el.classList.add('held');
});
document.addEventListener('pointermove', (e) => {
  const drag = drags.get(e.pointerId);
  if (!drag) return;
  const by = drag.flat ? e.clientX - drag.x : drag.y - e.clientY;
  if (!drag.moved && Math.abs(by) < 4) return;
  drag.moved = true;
  const p = clamp(drag.from + by / drag.size), { key } = drag;
  held.set(key, { p, until: Infinity });
  show(key, p);
  const f = F[key];
  if (f) latest(key, () => f.set(p));
});
const drop = (e) => {
  const drag = drags.get(e.pointerId);
  if (!drag) return;
  drag.el.classList.remove('held');
  const h = held.get(drag.key);
  if (h) h.until = Date.now() + 900;                     // the desk repeats a move back a little late
  drags.delete(e.pointerId);
};
document.addEventListener('pointerup', drop);
document.addEventListener('pointercancel', drop);
document.addEventListener('contextmenu', (e) => e.preventDefault());
document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-do],[data-by]');
  if (!el || el.disabled) return;
  if (el.dataset.by) {
    if (locked) return;
    const [key, n] = [el.dataset.key, +el.dataset.by], f = F[key];
    if (!f) return;
    if (f.no) return say(f.no);
    if (f.step) { const p = f.step(at(key, f.p), n); held.set(key, { p, until: Date.now() + 900 }); show(key, p); }
    f.by(n);
    return;
  }
  const what = el.dataset.do;
  if (locked && !['page', 'lock', 'hush'].includes(what)) return;
  DO[what]?.(el.dataset, el);
  draw();
});

// ---------------------------------------------------------------- bits of screen
const fader = (key, f, { ticks = false, zero = null } = {}) => {
  F[key] = f;
  return `<div class="fader ${ticks ? '' : 'bare'} ${f.no ? 'no' : ''}" data-f="${esc(key)}" style="--p:${at(key, f.p).toFixed(4)}">${ticks ? TICKS : ''}<div class="slot"></div>${zero == null ? '' : `<div class="zero" style="bottom:${(zero * 100).toFixed(1)}%"></div>`}<div class="cap"></div></div>`;
};
const slide = (key, f, cls = '') => { F[key] = f; return `<div class="slide ${cls} ${f.no ? 'no' : ''}" data-f="${esc(key)}" style="--p:${at(key, f.p).toFixed(4)}"><div class="bar"><span></span></div><div class="cap"></div></div>`; };
const stepper = (key, n, label) => `<button class="step" data-key="${esc(key)}" data-by="${n}" aria-label="${esc(label)} ${n > 0 ? 'up' : 'down'}">${n > 0 ? '+' : '\u2212'}</button>`;
const meter = (key, cls = '') => `<div class="meter ${cls}"><span data-m="${esc(key)}"></span></div>`;
const textOf = (key, f, now) => { const h = held.get(key); return h && h.until > Date.now() && f.text ? f.text(h.p) : now; };
const level = (v, send, can = true, no = '') => ({ p: toPos(v), text: (p) => db(toDb(p)), set: (p) => send({ to: toDb(p) }), by: (n) => send({ by: n }), step: (p, n) => toPos(step(toDb(p), n)), no: can ? '' : no });
const TRY = 'Not switched on yet. In Auto Mix Live press Tablet, then Try them on the desk, with the amps off.';

// Everything the shown mix has, as strips. The desk's words, from Auto Mix.
const desk = () => PROG.auto.now;
const mixOf = (id) => desk()?.mixes.find((m) => m.id === id);
const stripHtml = (s, m, k, tap = true) => {
  const r = m.rows[s.id], key = `m/${m.id}/${s.id}`, main = m.kind === 'main';
  const f = level(r.db, (b) => auto('fader', { mix: m.id, id: s.id, ...b }), r.can, TRY), group = main && r.mute && ((desk().talk && s.kind === 'fx') || (desk().break && s.kind !== 'music'));
  return `<section class="strip ${s.kind}" aria-label="${esc(s.name)}">${stepper(key, 1, s.name)}<div class="travel">${fader(key, f, { ticks: true, zero: toPos(0) })}${meter('s/' + s.id)}</div>${stepper(key, -1, s.name)}
    <button class="mute ${group ? 'group' : ''}" data-do="mute" data-mix="${esc(m.id)}" data-id="${esc(s.id)}" data-on="${r.mute ? '' : 1}" aria-pressed="${r.mute}">${r.mute ? 'MUTED' : 'Mute'}</button>
    <button class="plate" ${tap ? `data-do="open" data-id="${esc(s.id)}"` : ''}>${esc(s.name)}<b data-t="${esc(key)}">${textOf(key, f, db(r.db))}</b></button></section>`;
};
const masterHtml = (m) => {
  const key = `m/${m.id}/`, main = m.kind === 'main', name = main ? 'MAIN' : m.name + (m.kind === 'low' ? '' : ' MIX');
  const f = level(m.db, (b) => auto('fader', { mix: m.id, ...b }), m.can, TRY);
  return `<section class="strip ${main ? 'main' : 'mon'}" style="flex:0 0 124px" aria-label="${esc(name)}">${stepper(key, 1, name)}<div class="travel">${fader(key, f, { ticks: true, zero: toPos(0) })}${meter('x/' + m.id)}</div>${stepper(key, -1, name)}
    <button class="mute" data-do="mute" data-mix="${esc(m.id)}" data-on="${m.mute ? '' : 1}" aria-pressed="${m.mute}">${m.mute ? 'MUTED' : 'Mute'}</button>
    <div class="plate" style="text-align:center;padding-top:5px;font-weight:700">${esc(name)}<b data-t="${esc(key)}">${textOf(key, f, db(m.db))}</b></div></section>`;
};
const deadStrip = (name) => `<section class="strip off"><button class="step" disabled>+</button><div class="travel"><div class="fader">${TICKS}<div class="slot"></div></div></div><button class="step" disabled>\u2212</button><button class="mute" disabled>\u2013</button><div class="plate" style="text-align:center;padding-top:6px;font-weight:700;color:#b4b8c2">${esc(name)}<b>\u2013</b></div></section>`;

const NAV = [['home', 'Home'], ['mixer', 'Mixer', 'auto'], ['lights', 'Lights', 'dmx'], ['auto', 'Auto Mix', 'auto'], ['plugins', 'Plugins', 'host']];
const dot = (p) => `<span class="dot ${{ ok: 'ok', add: 'add' }[p.state] ?? ''}"></span>`;
const top_ = (extra = '') => `<header><button class="logo" data-do="page" data-to="setup" aria-label="Connections">0.05</button><nav>${NAV.map(([id, name, p]) => `<button data-do="page" data-to="${id}" aria-pressed="${page === id}">${p ? dot(PROG[p]) : ''}${name}</button>`).join('')}</nav><div class="end">${extra}<button class="lock" data-do="lock" aria-pressed="${locked}">${locked ? 'Unlock' : 'Lock'}</button></div></header>`;
const undoBtn = (who, label) => `<button class="undo" data-do="undo" data-who="${who}" ${label ? '' : 'disabled'}>Undo ${esc((label ?? '').slice(0, 34))}</button>`;
const missing = (id, more, btn = '') => {
  const p = PROG[id];
  if (up(id)) return '';
  if (p.state === 'add') return `<div class="gone" style="background:#3b3518;color:#ffe9a3"><div class="grow"><b>${p.name} needs a PIN</b>It's on this network, but doesn't know this tablet yet.</div><button data-do="add" data-id="${id}">Enter PIN</button></div>`;
  return `<div class="gone"><div class="grow"><b>${p.name} isn't connected</b>${more} Still looking for it.</div>${btn}</div>`;
};
const deskNote = () => {
  const d = desk();
  if (!d) return '';
  if (d.link !== 'live') return `<div class="note"><span class="grow">Auto Mix Live can't see the desk (${esc(d.link)}).</span></div>`;
  if (!d.control) return `<div class="note"><span class="grow">Auto Mix Live is on View only, so nothing moves.</span><button data-do="control">Turn Control on</button></div>`;
  if (d.busy) return `<div class="note"><span class="grow">Auto Mix Live is busy: ${esc(d.busy)}.</span><button data-do="stop">STOP</button></div>`;
  if (d.soundcheck) return `<div class="note"><span class="grow">A soundcheck is running. Any fader you move is yours from then on.</span><button data-do="stop">STOP</button></div>`;
  return '';
};
const linked = () => up('auto') && desk().mixes.length > 0;
const talkBreak = () => {
  const d = desk(), no = !linked();
  return `<button class="big talk grow" data-do="group" data-what="talk" aria-pressed="${!!d?.talk}" ${no ? 'disabled' : ''}>TALK<small>${d?.talk ? 'Effects are off' : 'Effects off'}</small></button><button class="big break grow" data-do="group" data-what="break" aria-pressed="${!!d?.break}" ${no ? 'disabled' : ''}>BREAK<small>${d?.break ? 'Only music is on' : 'Only PC music'}</small></button>`;
};

// ---------------------------------------------------------------- pages
const PAGES = {
  home() {
    const l = up('dmx') ? PROG.dmx.now : null, h = up('host') ? PROG.host.now : null, m = linked() && mixOf('main'), strips = m ? desk().strips : [], here = (s) => m.rows[s.id];
    const shown = [...strips.filter((s) => s.kind === 'vox' && here(s)).slice(0, 4), ...strips.filter((s) => s.kind === 'music' && here(s)).slice(0, 1)];
    const off = l ? '' : 'disabled', big = (cls, id, on, name, sub) => `<button class="big ${cls} grow" style="height:100%" data-do="lights" data-what="${id}" data-on="${on ? '' : 1}" aria-pressed="${!!on}" ${off}>${name}<small>${l ? sub : 'Not connected'}</small></button>`;
    const hz = l?.haze, hzOn = hz && hz.mode !== 'off', hazeAt = hzOn ? hz.level : 0, mood = l?.autopilot.mood, dry = !!h && h.racks.length > 0 && h.racks.every((r) => r.dry);
    const hf = { p: hazeAt, text: (p) => p < 0.01 ? 'Off' : Math.round(p * 100) + '%', set: haze, by: () => {}, no: l && hz.enabled ? '' : ' ' };
    return `${top_()}${deskNote()}<main class="home"><section class="card" style="flex:1.18 1 0"><div class="row" style="justify-content:space-between"><h1>Sound</h1><span class="soft">${linked() ? esc(desk().preset) : 'Not connected'}</span></div>
      ${missing('auto', 'The desk keeps playing.', '<button data-do="uc">Open UC Surface</button>')}
      <div class="row grow" style="min-height:0;align-items:stretch;gap:8px">${m ? shown.map((s, k) => stripHtml(s, m, k)).join('') + masterHtml(m).replace('flex:0 0 124px', '') : ['STEW', 'CHRIS', 'JAMIE', 'PC MUSIC', 'MAIN'].map(deadStrip).join('')}</div>
      <div class="row" style="height:68px;flex:none;align-items:stretch">${talkBreak()}</div></section>
      <div class="grow" style="display:flex;flex-direction:column;gap:12px"><section class="card grow"><div class="row" style="justify-content:space-between"><h2>Lights</h2><span class="soft">${l ? esc(l.gig_lock ? 'Gig lock is on' : l.standby.standby ? 'Standby' : '') : 'Not connected'}</span></div>
      ${missing('dmx', 'Use the pedal board or its PC.')}
      <div class="row" style="flex:1.4 1 0;min-height:80px;align-items:stretch">${big('master', 'master', l?.master, 'MASTER', l?.master ? 'Lights on' : 'Lights off')}${big('auto', 'auto', l?.autopilot.on, 'AUTOPILOT', l?.autopilot.on ? 'Running the show' : 'Off')}${big('drum', 'drum', l?.drum, 'DRUM', l?.drum ? 'Flashing on hits' : 'Off')}</div>
      <div class="row" style="flex:1 1 0;min-height:56px;align-items:stretch"><span style="width:52px;align-self:center;font-weight:600">Mood</span>${['auto', 'low', 'mid', 'high'].map((x) => { const on = l && (x === 'auto' ? !l.autopilot.mood_manual : l.autopilot.mood_manual && mood === x); return `<button class="big mood grow" data-do="mood" data-mood="${x}" aria-pressed="${!!on}" ${off}>${x.toUpperCase()}</button>`; }).join('')}</div>
      <div class="row" style="gap:28px;flex:none"><span style="width:44px;font-weight:600">Haze</span>${l ? slide('haze', hf) : '<div class="slide"><div class="bar"></div></div>'}<span class="mono" style="width:52px;text-align:right" data-t="haze">${l ? textOf('haze', hf, hf.text(hazeAt)) : '\u2013'}</span></div>
      <button class="big break" style="height:80px;flex:none;font-size:22px" data-do="lights" data-what="blackout" data-on="${l?.blackout ? '' : 1}" aria-pressed="${!!l?.blackout}" ${off}>${l?.blackout ? 'BLACKOUT IS ON' : 'BLACKOUT'}</button></section>
      <section class="card"><div class="row"><div class="grow"><h2>Plugins</h2><span class="soft">${h ? (!h.sound ? 'The Plugin Host\u2019s sound is off. Turn it on at its PC.' : dry ? 'Bypassed. Everything is dry.' : esc(((on) => !on.length ? '' : 'On for ' + (on.length > 4 ? on.length + ' channels' : on.map((r) => r.name).join(', ')))(h.racks.filter((r) => !r.dry && r.plugins.length)) || 'No plugins in any rack yet.')) : PROG.host.state === 'add' ? 'The Plugin Host needs a PIN.' : 'Plugin Host isn\u2019t connected. Still looking for it.'}</span></div>
      ${PROG.host.state === 'add' ? '<button class="tab" data-do="add" data-id="host">Enter PIN</button>' : ''}<button class="big dry" style="width:210px;height:68px" data-do="allDry" data-on="${dry ? '' : 1}" aria-pressed="${dry}" ${h ? '' : 'disabled'}>ALL DRY<small>${dry ? 'Tap for plugins' : 'Take the plugins off'}</small></button></div></section></div></main>`;
  },
  mixer() {
    if (!linked()) return `${top_()}${deskNote()}<main class="wide"><section class="card grow">${missing('auto', 'The desk keeps playing.', '<button data-do="uc">Open UC Surface</button>')}</section></main>`;
    const d = desk(), m = mixOf(mix) ?? mixOf('main'), main = m.kind === 'main', has = d.strips.filter((s) => m.rows[s.id]), group = groups(has), one = sel && d.strips.find((s) => s.id === sel);
    const strips = one ? has.filter((s) => s.id === sel) : group[view];
    return `<div class="page ${main ? '' : 'blue'}">${top_(`<div class="views">${Object.keys(group).map((v) => `<button data-do="view" data-v="${v}" aria-pressed="${v === view && !one}">${v}</button>`).join('')}</div>${undoBtn('auto', d.undo)}`)}
      <section class="mixes"><h1>${main ? 'Front of house' : esc(m.kind === 'monitor' ? m.name + '\u2019s monitor' : m.name)}</h1>${d.mixes.map((x) => `<button class="mix ${x.kind}" data-do="mix" data-id="${esc(x.id)}" aria-pressed="${x === m}">${x.kind === 'main' ? 'MAIN PA' : esc(x.name)}</button>`).join('')}<span style="width:4px"></span>${talkBreak().replaceAll(' grow', '')}</section>
      ${deskNote()}<main>${strips.map((s, k) => stripHtml(s, m, k)).join('')}${one ? panel(one) : strips.length < 8 ? '<div class="grow"></div>' : ''}${masterHtml(m)}</main></div>`;
  },
  lights: () => `${top_()}${up('dmx') ? '' : `<main class="wide"><section class="card grow">${missing('dmx', 'Use the pedal board or its PC.')}</section></main>`}`,
  auto: () => `${top_()}${up('auto') ? '' : `<main class="wide"><section class="card grow">${missing('auto', 'The desk keeps playing.', '<button data-do="uc">Open UC Surface</button>')}</section></main>`}`,
  plugins() {
    const h = up('host') ? PROG.host.now : null;
    if (!h) return `${top_()}<main class="wide"><section class="card grow">${missing('host', 'Its racks can\u2019t be worked from here until it\u2019s back.')}</section></main>`;
    const r = h.racks[rack] ?? h.racks[rack = 0];
    if (!r) return `${top_()}<main class="wide"><section class="card grow"><h1>No racks yet</h1><span class="soft">Add one on the Plugin Host\u2019s PC.</span></section></main>`;
    const plug = r.plugins.find((p) => p.id === tab), knobs = r.knobs.map((k, i) => ({ ...k, i })).filter((k) => k.targets.length), want = plug && chosen[plug.name];
    const sliders = plug ? (settings[plug.id] ?? []).map((s) => ['h/' + plug.id + '/' + s.index, s.name, s.text, { p: s.value, set: (p) => host('turn', { id: plug.id, index: s.index, to: p }), by: (n) => host('turn', { id: plug.id, index: s.index, by: n }) }])
      : knobs.map((k) => { const key = `k/${r.id}/${k.i}`, set = (p) => host('set', { at: `${r.id}/knob/${k.i}`, to: p }); return [key, k.name, (k.value * 10).toFixed(1), { p: k.value, text: (p) => (p * 10).toFixed(1), set, step: (p, n) => clamp(p + n * 0.05), by: () => set(at(key, k.value)) }]; });
    return `${top_(undoBtn('host', h.undo))}${h.locked ? '<div class="note">The Plugin Host is locked. Unlock it on its PC to change anything.</div>' : h.sound ? '' : '<div class="note">The Plugin Host\u2019s sound is off. Turn it on at its PC.</div>'}
      <section class="row" style="height:68px;flex:none;padding:0 12px;gap:8px"><div class="row racks">${h.racks.map((x, i) => `<button class="singer ${{ v: 'vox', g: 'gtr', b: 'bass', d: 'drums' }[x.part] ?? 'music'}" data-do="rack" data-n="${i}" aria-pressed="${x === r}">${esc(x.name)}<small>${!x.plugins.length ? 'No plugins' : x.dry ? 'Dry' : 'Plugins on'}</small></button>`).join('')}</div><button style="width:120px;height:52px" data-do="ab" data-id="${esc(r.id)}">Settings ${esc(r.ab || 'A')}</button><button class="big dry" style="width:170px;height:52px;font-size:16px;line-height:19px" data-do="dry" data-id="${esc(r.id)}" data-on="${r.dry ? '' : 1}" aria-pressed="${r.dry}">DRY<small>${r.dry ? 'Tap for plugins' : 'Take the plugins off'}</small></button></section>
      <main style="gap:10px;padding:0 12px 12px"><section class="card" style="width:280px;flex:none;gap:8px"><div style="display:flex;flex-direction:column;gap:8px;overflow-y:auto;flex:1">${knobs.length ? `<button class="knobs" data-do="tab" data-id="knobs" aria-pressed="${!plug}">Big knobs<small>Each one moves several settings</small></button>` : ''}
      ${r.plugins.map((p) => `<div class="plug"><button data-do="tab" data-id="${esc(p.id)}" aria-pressed="${p === plug}">${esc(p.name)}<small>${p.fault ? `<span style="color:#ffb4ad">${esc(p.fault)}</span>` : esc(p.maker)}</small></button><button class="on" data-do="plugOn" data-id="${esc(p.id)}" data-on="${p.on ? '' : 1}" aria-pressed="${p.on && !r.dry}">${p.on && !r.dry ? 'ON' : 'OFF'}</button></div>`).join('') || '<span class="soft">No plugins in this rack yet. They go in on the Plugin Host\u2019s PC.</span>'}</div>
      <div class="row" style="height:110px;flex:none;align-items:stretch">${meter('hi/' + r.id, 'wide')}<span class="soft" style="align-self:flex-end">In</span>${meter('ho/' + r.id, 'wide')}<span class="soft" style="align-self:flex-end">Out</span></div></section>
      <section class="card grow"><div class="row" style="height:44px;flex:none"><h1 class="grow">${esc(r.name)}${plug ? ', ' + esc(plug.name) : knobs.length ? ', big knobs' : ''}</h1>${plug && !plug.fault ? `<button class="tab" data-do="choose">${choosing ? 'Done' : 'Choose settings'}</button>` : ''}</div>
      ${choosing && plug ? `<span class="soft">Tap the settings you want on the tablet. Six fit.</span><div class="pick">${(all ?? []).map((s) => `<button data-do="want" data-n="${s.index}" aria-pressed="${(want ?? []).includes(s.index)}">${esc(s.name)}<small class="soft">${esc(s.text)}</small></button>`).join('') || '<span class="soft">Getting its settings\u2026</span>'}</div>`
        : `<div class="row grow" style="align-items:stretch;gap:8px;min-height:0">${sliders.map(([key, name, text, f]) => `<div class="param"><div class="read" data-t="${esc(key)}">${esc(textOf(key, f, text))}</div>${stepper(key, 1, name)}<div class="travel">${fader(key, f)}</div>${stepper(key, -1, name)}<div class="under">${esc(name)}</div></div>`).join('')}</div>`}</section></main>`;
  },
  setup() {
    const p = adding && PROG[adding];
    if (p) {
      const pin = typing === 'pin';
      return `${top_()}<main class="wide" style="justify-content:center;align-items:flex-start"><section class="card" style="width:560px;gap:14px;padding:22px"><h1>${pin ? p.name + ': type its PIN' : 'Where is ' + p.name + '?'}</h1><span class="soft">${pin ? `On its PC: ${p.where}. ${p.id === 'dmx' ? 'It\u2019s the PIN you set there.' : 'The PIN works once and lasts five minutes.'}` : 'Its PC shows the address beside the PIN. Leave it empty to look for it again.'}</span>
        <div class="typed" style="align-self:stretch">${esc(typed) || '&nbsp;'}</div>${p.oops ? `<span style="color:#ffb4ad">${esc(p.oops)}</span>` : ''}
        <div class="row" style="align-items:flex-start;gap:20px"><div class="pad10">${['1', '2', '3', '4', '5', '6', '7', '8', '9', pin ? '' : '.', '0', '\u232b'].map((k) => k ? `<button data-do="key" data-k="${k}">${k}</button>` : '<span></span>').join('')}</div><div class="grow" style="display:flex;flex-direction:column;gap:8px"><button class="gold" style="height:62px" data-do="enter">OK</button><button style="height:62px" data-do="cancel">Cancel</button></div></div></section></main>`;
    }
    return `${top_()}<main class="wide"><section class="card grow" style="padding:22px;gap:16px"><h1>Connections</h1><span class="soft">The tablet looks for each program on the home network by itself, whichever PC it\u2019s on. Any that aren\u2019t running are left greyed out.</span>
      ${Object.values(PROG).map((x) => `<div class="row" style="min-height:64px;gap:14px">${dot(x)}<div class="grow"><b style="font-size:17px">${x.name}</b><br><span class="soft">${x.state === 'ok' ? `Connected to ${esc(x.pc ? x.pc + ', ' : '')}${esc(x.at)}` : x.state === 'add' ? `Found at ${esc(x.at)}. It needs a PIN: ${x.where}.` : `Not found${x.at ? '. Last seen at ' + esc(x.at) : ''}. Still looking.`}</span></div>
        ${x.state === 'add' ? `<button class="gold" style="height:52px;width:140px" data-do="add" data-id="${x.id}">Enter PIN</button>` : ''}<button style="height:52px;width:170px" data-do="address" data-id="${x.id}">Type an address</button>${x.key ? `<button style="height:52px;width:110px" data-do="forget" data-id="${x.id}">Forget</button>` : ''}</div>`).join('')}
      <span class="soft" style="margin-top:auto">Auto Mix Live and the Plugin Host need Tablet turned on first. DMX Suite needs its phone access on.</span></section></main>`;
  },
};
const groups = (has) => {
  const fx = has.filter((s) => s.kind === 'fx'), band = has.filter((s) => !['fx', 'music', 'spare'].includes(s.kind)), music = has.filter((s) => s.kind === 'music');
  const first = [...band, ...fx, ...music].slice(0, 13);
  return { Band: first, Vocals: [...has.filter((s) => s.kind === 'vox'), ...fx], 'The rest': has.filter((s) => !first.includes(s) || s.kind === 'spare') };
};

// One channel: who hears it, and how it sounds
const small = (key, f, name, text, zero = null, under = '') => `<div class="small"><div class="read" data-t="${esc(key)}">${esc(textOf(key, f, text))}</div>${stepper(key, 1, name)}<div class="travel">${fader(key, f, { zero })}</div>${stepper(key, -1, name)}<div class="under">${esc(name)}</div>${under}</div>`;
const knob = (s, k) => ({ p: s.knobs[k].raw, set: (p) => auto('knob', { id: s.id, knob: k, to: p }), by: (n) => auto('knob', { id: s.id, knob: k, by: n }), no: desk().ready[/\d/.test(k) ? 'eq' : 'comp'] ? '' : TRY });
const curve = (s) => {
  let d = '';
  const on = s.switches?.eq !== false;
  for (let i = 0; i <= 88; i++) {
    const u = i / 88;                                    // 36 Hz to 18 kHz, even steps of pitch, like the desk's own knob
    let g = 0;
    for (const b of [1, 2, 3, 4]) {
      const raw = s.knobs['gain' + b]?.raw, f = s.knobs['freq' + b]?.raw;
      if (raw == null || f == null || s.switches['band' + b] === false) continue;
      const v = (raw - 0.5) * 30, t = s.bands[b];
      g += t === 'Low cut' ? -30 * clamp((f - u) * 6) : v * (/shelf/.test(t) ? 1 / (1 + Math.exp((t === 'Low shelf' ? u - f : f - u) * 28)) : Math.exp(-(((u - f) / (0.16 - 0.12 * (s.knobs['q' + b]?.raw ?? 0.6))) ** 2)));
    }
    d += (i ? 'L' : 'M') + i * 5 + ' ' + (38 - (on ? Math.max(-15, Math.min(15, g)) : 0) * 2.3).toFixed(1);
  }
  return `<svg viewBox="0 0 440 76" width="100%" height="76" preserveAspectRatio="none" style="flex:none;border-radius:6px;background:#0c0d10"><path d="M0 38H440" stroke="#3b3e48"></path><path d="${d}" fill="none" stroke="${on ? 'var(--col)' : '#5d626d'}" stroke-width="3"></path></svg>`;
};
const panel = (s) => {
  const d = desk(), outs = d.mixes.filter((m) => m.kind === 'monitor' && m.rows[s.id]);
  const sends = [...outs.map((m) => { const r = m.rows[s.id], f = level(r.db, (b) => auto('fader', { mix: m.id, id: s.id, ...b }), r.can, TRY); return small(`m/${m.id}/${s.id}`, f, m.name, db(r.db), toPos(0)); }),
    ...(s.fx ?? []).map((x) => { const f = level(x.db, (b) => auto('fx_send', { id: s.id, fx: x.id, ...b }), d.ready.fx, TRY); return small(`f/${s.id}/${x.id}`, f, x.name, db(x.db), toPos(0)); })];
  const has = s.knobs && Object.keys(s.knobs).length, eq = sound === 'EQ', toggle = (which, on, name) => `<button class="on" style="height:44px" data-do="switch" data-id="${esc(s.id)}" data-which="${which}" data-on="${on ? '' : 1}" aria-pressed="${on}" aria-label="${name}">${on ? 'ON' : 'OFF'}</button>`;
  const body = !has ? '<span class="soft grow">The desk has no EQ or compression here that this app works.</span>' : eq
    ? `${curve(s)}<div class="row grow" style="align-items:stretch;gap:8px;min-height:0">${[1, 2, 3, 4].filter((b) => s.knobs['gain' + b]).map((b) => { const q = `q/${s.id}/freq${b}`; F[q] = knob(s, 'freq' + b); return small(`q/${s.id}/gain${b}`, knob(s, 'gain' + b), s.bands[b] ?? 'Band ' + b, s.knobs['gain' + b].text, 0.5, `<div class="read">${s.knobs['freq' + b].text}</div><div class="freq">${stepper(q, -1, 'Pitch')}${stepper(q, 1, 'Pitch')}</div>`); }).join('')}</div>`
    : `<div class="row grow" style="align-items:stretch;gap:8px;min-height:0">${[['threshold', 'Starts at'], ['ratio', 'How hard'], ['attack', 'Attack'], ['release', 'Let go'], ['makeup', 'Make-up']].filter(([k]) => s.knobs[k]).map(([k, n]) => small(`q/${s.id}/${k}`, knob(s, k), n, s.knobs[k].text)).join('')}</div>`;
  const pf = s.pan == null ? null : { p: (s.pan + 100) / 200, text: (p) => pan(Math.round(p * 200 - 100)), set: (p) => { const v = Math.round(p * 200 - 100); return auto('pan', { id: s.id, to: Math.abs(v) < 5 ? 0 : v }); }, by: () => {}, no: d.ready.pan ? '' : TRY };
  return `<div class="grow ${s.kind}" style="display:flex;gap:8px"><section class="card" style="flex:1.12 1 0"><h2>Who hears ${esc(s.name)}</h2>${sends.length ? `<div class="row grow" style="align-items:stretch;gap:8px;min-height:0">${sends.join('')}</div>` : '<span class="soft">It isn\u2019t sent anywhere else.</span>'}</section>
    <section class="card grow"><div class="row" style="height:44px;flex:none"><div class="views">${['EQ', 'Compression'].map((x) => `<button data-do="sound" data-v="${x}" aria-pressed="${sound === x}">${x}</button>`).join('')}</div>${has && s.switches ? toggle(eq ? 'eq' : 'comp', !!s.switches[eq ? 'eq' : 'comp'], sound) : ''}<span class="grow"></span><button class="gold" style="height:44px;width:92px" data-do="open" data-id="">Done</button></div>
    ${body}${pf ? `<div class="row" style="gap:28px;flex:none"><span style="font-weight:600">Pan</span>${slide('pan/' + s.id, pf, 'pan')}<span class="mono" style="width:46px;text-align:right" data-t="pan/${esc(s.id)}">${textOf('pan/' + s.id, pf, pan(s.pan))}</span></div>` : ''}</section></div>`;
};
const pan = (v) => Math.abs(v) < 5 ? 'C' : (v < 0 ? 'L' : 'R') + Math.abs(v);

// ---------------------------------------------------------------- what each button does
const dmx = (cmd, body) => press('dmx', '/api/control', { cmd, ...body });
const haze = async (p) => {
  if (p < 0.01) return dmx('haze', { action: 'off' });
  if (!await dmx('haze', { action: 'level', level: p, target: 'mode' })) return false;
  return PROG.dmx.now?.haze.mode === 'off' ? dmx('haze', { action: 'manual' }) : true;
};
const DO = {
  page: (d) => { page = d.to; sel = null; choosing = false; adding = null; toast = ''; if (page === 'setup') look(); }, hush: () => { toast = ''; }, lock: () => { locked = !locked; keep('locked', locked); },
  mix: (d) => { mix = d.id; }, view: (d) => { view = d.v; sel = null; }, open: (d) => { sel = d.id === sel ? null : d.id || null; if (sel) { if (page !== 'mixer') mix = 'main'; page = 'mixer'; } }, sound: (d) => { sound = d.v; },
  mute: (d) => auto('mute', { mix: d.mix, ...(d.id ? { id: d.id } : {}), on: !!d.on }), group: (d) => auto(d.what, { on: !desk()?.[d.what] }),
  switch: (d) => auto('switch', { id: d.id, which: d.which, on: !!d.on }), undo: (d) => { held.clear(); return d.who === 'auto' ? auto('undo') : host('undo'); }, stop: () => auto('stop'), control: () => auto('control', { on: true }),
  // lit as soon as DMX Suite has said yes, without waiting for its next word
  lights: async (d) => { const on = !!d.on, own = d.what === 'auto'; if (await (own ? press('dmx', '/api/autopilot/power', { on }) : dmx(d.what, { on })) && up('dmx')) { if (own) PROG.dmx.now.autopilot.on = on; else PROG.dmx.now[d.what] = on; draw(); } }, mood: (d) => press('dmx', '/api/autopilot/action', { action: 'mood', mood: d.mood }),
  allDry: (d) => host('dry', { on: !!d.on }), dry: (d) => host('set', { at: d.id + '/dry', to: d.on ? 1 : 0 }), ab: (d) => host('ab', { id: d.id }), plugOn: (d) => host('set', { at: `slot/${d.id}/on`, to: d.on ? 1 : 0 }),
  rack: (d) => { rack = +d.n; tab = 'knobs'; choosing = false; }, tab: (d) => { tab = d.id; choosing = false; getSettings(); },
  choose: () => { choosing = !choosing; if (choosing) { all = null; askSettings(tab).then((s) => { all = s; draw(); }); } else getSettings(); },
  want: (d) => {
    const plug = PROG.host.now?.racks[rack]?.plugins.find((p) => p.id === tab), n = +d.n, now = chosen[plug?.name] ?? [];
    if (!plug) return;
    if (!now.includes(n) && now.length >= 6) return say('Six fit. Take one off first.');
    chosen[plug.name] = now.includes(n) ? now.filter((x) => x !== n) : [...now, n].sort((a, b) => a - b); keep('chosen', chosen);
  },
  add: (d) => { page = 'setup'; adding = d.id; typing = 'pin'; typed = ''; PROG[d.id].oops = ''; }, address: (d) => { page = 'setup'; adding = d.id; typing = 'at'; typed = PROG[d.id].at.split(':')[0]; PROG[d.id].oops = ''; }, cancel: () => { adding = null; },
  key: (d) => { typed = d.k === '\u232b' ? typed.slice(0, -1) : (typed + d.k).slice(0, 15); }, enter: () => enter(), forget: (d) => { const p = PROG[d.id]; p.key = p.cookie = p.token = ''; delete p.keys[p.pc]; lost(p, true); },
  uc: () => { if (!net.ucSurface()) say('UC Surface isn\u2019t on this tablet.'); },
};
const enter = async () => {
  const p = PROG[adding];
  if (typing === 'at') {
    if (typed && !/^(\d{1,3}\.){3}\d{1,3}$/.test(typed)) { p.oops = 'An address looks like 192.168.1.20'; return; }
    p.at = typed ? typed + ':' + p.port : ''; p.typed = !!typed; adding = null; lost(p); if (typed) connect(p); else look();
    return;
  }
  if (!typed) return;
  if (p.id === 'dmx') { p.key = typed; const s = await signIn(p); if (s !== 'ok') { p.oops ||= why(p, { status: 0 }); typed = ''; draw(); return; } } else {
    const r = await call(p, '/tablet/pair', { pin: typed, name: 'Tablet' });
    typed = '';
    if (r.status !== 200 || !r.data?.key) { p.oops = why(p, r); draw(); return; }
    p.key = r.data.key;
    if (p.pc) p.keys[p.pc] = p.key;
  }
  p.oops = ''; adding = null; remember(p); draw(); connect(p);
};
// The plugin that's showing: its settings, twice a second
const askSettings = async (id, want) => { const r = await call(PROG.host, '/tablet/settings', { id, ...(want ? { want } : {}) }); return r.status === 200 && r.data?.ok ? r.data.settings : null; };
const getSettings = async () => {
  const plug = up('host') && PROG.host.now.racks[rack]?.plugins.find((p) => p.id === tab);
  if (!plug || plug.fault || page !== 'plugins') return;
  if (!chosen[plug.name]) { const s = await askSettings(plug.id); if (!s) return; chosen[plug.name] = s.slice(0, 6).map((x) => x.index); keep('chosen', chosen); }
  const s = await askSettings(plug.id, chosen[plug.name]);
  if (s) { settings[plug.id] = s; draw(); }
};
const every2 = async (live) => { while (live()) { await getSettings(); await new Promise((go) => setTimeout(go, 400)); } };

// ---------------------------------------------------------------- drawing
// Make what's there match, keeping every element that's still wanted, so a finger never loses its fader.
const morph = (a, b) => {
  for (const n of a.getAttributeNames()) if (!b.hasAttribute(n)) a.removeAttribute(n);
  for (const n of b.getAttributeNames()) if (a.getAttribute(n) !== b.getAttribute(n)) a.setAttribute(n, b.getAttribute(n));
  if (a.dataset.f && [...drags.values()].some((d) => d.el === a)) a.classList.add('held');
  const want = [...b.childNodes];
  while (a.childNodes.length > want.length) a.lastChild.remove();
  want.forEach((w, i) => {
    const h = a.childNodes[i];
    if (!h) a.append(w); else if (h.nodeType !== w.nodeType || h.nodeName !== w.nodeName || (h.dataset?.f ?? '') !== (w.dataset?.f ?? '')) h.replaceWith(w);
    else if (h.nodeType === 3) { if (h.data !== w.data) h.data = w.data; } else if (h.dataset.m === undefined || h.dataset.m !== w.dataset.m) morph(h, w);
  });
};
let due = false, guest = '';
const draw = () => { if (!due) { due = true; requestAnimationFrame(paint); } };
const paint = () => {
  due = false;
  const box = document.createElement('div'), body = PAGES[page]();
  box.innerHTML = `<div class="page ${locked ? 'locked' : ''}">${body}${toast ? `<div class="toast" role="status">${esc(toast)}<button data-do="hush">OK</button></div>` : ''}</div>`;
  const app = $('#app');
  if (app.firstChild) morph(app.firstChild, box.firstChild); else app.append(box.firstChild);
  // a program's own screen sits under the tabs
  const p = page === 'lights' && up('dmx') ? PROG.dmx : page === 'auto' && up('auto') ? PROG.auto : null, want = p && !locked && !toast ? p.id + p.at : '';
  if (want !== guest) { guest = want; if (want) net.guest(`http://${p.at}/`, p.id === 'dmx' ? p.cookie : 'auto_mix_tablet=' + p.key, 57); else net.guestHide(); }
};
const meters = () => {
  const a = PROG.auto.meters, h = PROG.host.meters;
  for (const el of $$('[data-m]')) {
    const [kind, id] = el.dataset.m.split('/'), v = kind === 's' ? a?.strips[id] : kind === 'x' ? a?.mixes[id] : kind === 'hi' ? h?.strips[id] && Math.max(h.strips[id][0], h.strips[id][1]) : h?.strips[id] && Math.max(h.strips[id][2], h.strips[id][3]);
    const gap = ((1 - clamp(((v ?? -120) + 60) / 60)) * 101).toFixed(1) + '%';
    if (el.style.height !== gap) el.style.height = gap;
  }
  setTimeout(() => requestAnimationFrame(meters), 60);
};
// The tablet's own Back button goes Home, and never closes it.
window.back = () => { if (adding) adding = null; else if (sel) sel = null; else page = 'home'; draw(); };
if (!Object.values(PROG).some((p) => p.key)) page = 'setup';
draw(); meters();
Object.values(PROG).forEach(connect); lookOn(0);
