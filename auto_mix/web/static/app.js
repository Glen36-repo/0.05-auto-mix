// The Mix screen. The server sends the whole picture five times a second; this draws it and sends taps back.
const $ = (q, el = document) => el.querySelector(q);
const LO = -20, HI = 5, OFF = -83;
const pos = (v, lo = LO, hi = HI) => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100)) + '%';
const num = (v) => (v > 0 ? '+' : v < 0 ? '\u2212' : '') + Math.abs(v).toFixed(1);
const desk = (v) => v === null ? '\u2013' : v <= OFF ? 'Off' : num(v);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const put = (e, t) => { if (e.textContent !== t) e.textContent = t; };
let S = null, dragging = null, asked = null, error = '', errorAt = 0;

async function act(name, body = {}) {
  try {
    const r = await fetch('/api/do/' + name, { method: 'POST', headers: { 'X-Auto-Mix': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await r.json();
    if (r.ok) { error = ''; draw(d); } else { error = d.error; errorAt = Date.now(); if (S) draw(S); }
  } catch { error = 'The app isn\u2019t answering.'; errorAt = Date.now(); if (S) draw(S); }
}

function buttons(box, list, pressed, click) {
  const key = JSON.stringify(list);
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren(...list.map((x) => { const b = el('button', '', x.name); b.type = 'button'; b.dataset.id = x.id; b.onclick = () => click(x.id); return b; }));
  }
  for (const b of box.children) b.setAttribute('aria-pressed', b.dataset.id === pressed);
}

function makeStrip(p) {
  const s = el('article', 'strip ' + p.kind);
  s.append(el('h3', '', p.name), el('div', 'big'), el('small', '', 'target'));
  const f = el('div', 'fader');
  for (const v of [5, 0, -5, -10, -15, -20]) { const t = el('div', v ? 'tick' : 'tick zero'); t.style.bottom = pos(v); t.append(el('span', '', num(v).replace('.0', ''))); f.append(t); }
  const m = el('div', 'meter'); m.append(el('i'));
  const i = el('input'); Object.assign(i, { type: 'range', min: LO, max: HI, step: 0.5 });
  i.setAttribute('aria-label', p.name + ' target in dB against the whole band');
  i.oninput = () => { dragging = p.id; show(+i.value); };
  i.onchange = () => { dragging = null; act('target', { id: p.id, db: +i.value }); };
  const cap = el('div', 'cap');
  const show = (v) => { put($('.big', s), num(v)); cap.style.bottom = `calc(${pos(v)} - 14px)`; };
  f.append(el('div', 'slot'), m, i, cap);
  const now = el('div', 'row'), dk = el('div', 'row');
  now.append(el('span', '', 'Now'), el('b')); dk.append(el('span'), el('b'));
  const mute = el('button', 'mute', 'MUTE'); mute.type = 'button'; mute.onclick = () => act('mute', { id: p.id });
  mute.setAttribute('aria-label', 'Mute ' + p.name + ' in this preset');
  s.append(f, now, dk, el('div', 'chip'), mute);
  s.update = (q) => {
    if (dragging !== q.id) { i.value = q.target; show(q.target); }
    const off = q.now !== null && q.status !== 'on target';
    const bar = $('i', m); bar.style.height = q.now === null ? '0' : pos(q.now); bar.className = off ? 'bad' : '';
    put($('b', now), q.now === null ? '\u2013' : num(q.now));
    put($('span', dk), q.desk_is === 'sub send' ? 'To sub' : 'Desk'); put($('b', dk), desk(q.desk_db));
    const diff = q.now === null ? 0 : Math.abs(q.now - q.target).toFixed(1);
    const [text, cls] = { 'on target': ['ON TARGET', 'ok'], low: ['LOW ' + diff, 'warn'], high: ['HIGH ' + diff, 'warn'], muted: ['MUTED', ''], 'no signal': ['NO SIGNAL', ''], 'fader down': ['FADER DOWN', ''],
      'desk muted': ['MUTED ON DESK', 'warn'], 'desk on': ['ON AT DESK', 'warn'], 'still in sub': ['STILL IN SUB', 'warn'], 'no desk': ['NO DESK', ''] }[q.status];
    const c = $('.chip', s); put(c, text); c.className = 'chip ' + cls;
    mute.setAttribute('aria-pressed', q.muted_in_preset);
    s.classList.toggle('off', q.muted_in_preset);
  };
  return s;
}

function makeOut(name, main) {
  const o = el('div', main ? 'out main' : 'out'), f = el('div', 'fader');
  f.append(el('div', 'slot'), el('div', 'cap'));
  o.append(el('b'), el('small'), f, el('strong', '', name));
  o.update = (db, muted) => {
    put($('b', o), db === null ? '\u2013' : muted ? 'Off' : desk(db)); put($('small', o), muted ? 'muted' : 'dB on desk');
    $('.cap', f).style.bottom = `calc(${pos(db ?? -60, -60, 10)} - 14px)`; o.classList.toggle('off', muted);
  };
  return o;
}

let strips = null, outs = null;
function draw(d) {
  S = d;
  buttons($('#pa'), Object.entries(d.pa.names).map(([id, name]) => ({ id, name })), d.pa.on_desk, (pa) => act('pa', { pa }));
  buttons($('#presets'), d.presets.map(({ id, name }) => ({ id, name })), d.preset.id, (id) => act('preset', { id }));
  const live = d.link.status === 'live', L = $('#link');
  L.className = live ? 'live' : d.link.status === 'lost' ? 'lost' : '';
  put(L, live ? '24R live' : { looking: 'Looking for the 24R', connecting: 'Connecting', lost: '24R lost' }[d.link.status]);
  const banner = $('#lost'), sick = d.link.status === 'lost' ? 'Desk link lost. The mix stays as it is on the desk. Trying again.'
    : live && d.link.detail.startsWith('no meters') ? 'The desk is connected but its meters aren\u2019t arriving. Windows Firewall may be blocking this app.' : '';
  banner.hidden = !sick; put(banner, sick);
  const C = $('#control'); C.setAttribute('aria-pressed', d.control); put(C, d.control ? 'Control ON' : 'View only'); C.disabled = !live && !d.control;
  put($('#note'), live && !d.pa.on_desk ? 'The desk is set for neither PA. Pick one.'
    : d.preset.learned_at ? 'Learned ' + new Date(d.preset.learned_at * 1000).toLocaleString('en-AU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : 'Not learned yet for ' + d.pa.names[d.pa.in_use]);
  const key = d.parts.map((p) => p.id + p.name + p.kind).join();
  if (!strips || strips.key !== key) { strips = { key, list: d.parts.map(makeStrip) }; $('#strips').replaceChildren(...strips.list); }
  d.parts.forEach((p, i) => strips.list[i].update(p));
  if (!outs) { outs = [...d.foh.low.map((m) => makeOut(m.name, false)), makeOut('MAIN', true)]; $('#fohs').replaceChildren(...outs); }
  d.foh.low.forEach((m, i) => outs[i].update(m.db, m.muted)); outs.at(-1).update(d.foh.main_db, d.foh.main_muted);
  put($('#paname'), d.pa.on_desk ? d.pa.names[d.pa.on_desk] : live ? 'Neither PA' : '');
  put($('#bassto'), { own: 'Sub + Bass Cab', house: 'Main' }[d.pa.on_desk] ?? '\u2013');
  const X = $('#extras');
  if (X.children.length !== d.extras.length) X.replaceChildren(...d.extras.map((x) => { const b = el('button'); b.type = 'button'; b.onclick = () => act('mute', { id: x.id }); b.append(el('b', '', x.name), el('br'), el('span')); return b; }));
  d.extras.forEach((x, i) => { const b = X.children[i]; b.setAttribute('aria-pressed', x.muted_in_preset); b.setAttribute('aria-label', 'Mute ' + x.name + ' in this preset');
    put($('span', b), live && x.muted_on_desk !== x.muted_in_preset ? (x.muted_on_desk ? 'Muted on desk' : 'On at desk') : x.muted_in_preset ? 'Muted' : 'On'); });
  $('#learn').disabled = !live || !!d.busy; $('#undo').disabled = !live || !d.can_undo || !!d.busy; $('#undo').title = d.can_undo ?? '';
  if (error && Date.now() - errorAt > 8000) error = '';
  put($('#msg'), error || (d.busy ? 'Working\u2026' : d.message)); $('#msg').className = error ? 'bad' : '';
  const A = $('#ask');
  if (d.ask && asked !== d.ask.token) {
    asked = d.ask.token; put($('h2', A), d.ask.title);
    $('.lines', A).replaceChildren(...d.ask.lines.map((t) => el('li', '', t))); $('.warns', A).replaceChildren(...d.ask.warnings.map((t) => el('li', '', t)));
    put($('#yes'), d.ask.moves_desk ? 'Do it' : 'Save'); if (!A.open) A.showModal(); $('#no').focus();
  } else if (!d.ask && A.open) A.close();
}

$('#yes').onclick = () => act('confirm', { token: asked });
$('#no').onclick = () => act('cancel');
$('#ask').addEventListener('cancel', (e) => { e.preventDefault(); act('cancel'); });
$('#control').onclick = () => act('control', { on: !S.control });
$('#learn').onclick = () => act('learn');
$('#undo').onclick = () => act('undo');
$('#stop').onclick = () => act('stop');
$('#saveas').onclick = () => { $('#newname').value = ''; $('#name').returnValue = ''; $('#name').showModal(); $('#newname').focus(); };
$('#name').addEventListener('close', () => { if ($('#name').returnValue === 'yes') act('save_as', { name: $('#newname').value }); });
$('#newname').onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); $('#name').close('yes'); } };

const es = new EventSource('/api/events');
es.onmessage = (e) => draw(JSON.parse(e.data));
es.onerror = () => { const b = $('#lost'); b.hidden = false; put(b, 'The app has stopped. Start 0.05 AUTO MIX again.'); };
