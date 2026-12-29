// The Mix screen and what every screen shares. The server sends the whole picture five times a second;
// this draws it and sends taps back.
import { drawSoundcheck } from './soundcheck.js';
import { drawAnalyse } from './analyse.js';
import { drawLearned } from './learned.js';
import { drawTune } from './tune.js';
import { playNoise } from './noise.js';
import { $, LO, HI, act, btn, buttons, el, num, onDraw, page, pos, put, wheel } from './common.js';
const OFF = -83;
const desk = (v) => v === null ? '\u2013' : v <= OFF ? 'Off' : num(v);
const when = (s) => new Date(s * 1000).toLocaleString('en-AU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: 'numeric', minute: '2-digit' });
const clock = (s) => new Date(s * 1000).toLocaleTimeString('en-AU', { hour: 'numeric', minute: '2-digit' });
let S = null, dragging = null, wheeled = null, asked = null, error = '', errorAt = 0, view = 'mix';
onDraw((d, problem) => { if (problem === undefined) { error = ''; draw(d); } else { error = problem; errorAt = Date.now(); if (S) draw(S); } });

// A live meter: -60 to 0 dBFS. Jumps up at once, falls 30 dB a second, and holds the peak for a second.
function makeMeter() {
  const box = el('div', 'meter'), bar = el('i'), hold = el('em'); box.append(bar, hold);
  return { box, bar, hold, want: -90, now: -90, peak: -90, at: 0, full: 0 };
}
let live = null, last = 0;
function meterFrame(t) {
  const dt = Math.min(0.1, (t - last) / 1000); last = t;
  const all = strips && outs ? [...strips.ids.map((id, i) => [strips.list[i].meter, live?.parts[id]]), ...S.foh.low.map((m, i) => [outs[i].meter, live?.low[m.id]]), [outs.at(-1).meter, live?.main]] : [];
  for (const [m, v] of all) {
    m.want = v ?? -90; m.now = Math.max(m.want, m.now - 30 * dt, -90);
    if (m.now >= m.peak) { m.peak = m.now; m.at = t; } else if (t - m.at > 1000) m.peak = Math.max(m.now, m.peak - 30 * dt);
    if (m.want >= -1) m.full = t;
    const p = (x) => Math.max(0, Math.min(100, (x + 60) / 60 * 100));
    m.bar.style.clipPath = `inset(${100 - p(m.now)}% 0 0 0)`;
    m.hold.style.bottom = `calc(${p(m.peak)}% - 2px)`; m.hold.hidden = m.peak <= -60; m.hold.className = m.peak > -6 ? 'hot' : '';
    m.box.classList.toggle('full', m.full > 0 && t - m.full < 1500);
  }
  requestAnimationFrame(meterFrame);
}

function makeStrip(p) {
  const s = el('article', 'strip ' + p.kind);
  s.append(el('h3', '', p.name), el('div', 'big'), el('small', '', 'target'));
  const f = el('div', 'fader');
  for (const v of [5, 0, -5, -10, -15, -20]) { const t = el('div', v ? 'tick' : 'tick zero'); t.style.bottom = pos(v); t.append(el('span', '', num(v).replace('.0', ''))); f.append(t); }
  const m = makeMeter(), mark = el('div', 'nowmark');
  const i = el('input'); Object.assign(i, { type: 'range', min: LO, max: HI, step: 0.5 });
  i.setAttribute('aria-label', p.name + ' target in dB against the whole band');
  i.oninput = () => { dragging = p.id; show(+i.value); };
  i.onchange = () => { dragging = null; act('target', { id: p.id, db: +i.value }); };
  wheel(f, (n) => {                    // sent once the wheel stops, or moves on to another fader
    if (wheeled && wheeled.i !== i) wheeled.done();
    i.value = +i.value + n * 0.5; i.oninput();
    clearTimeout(wheeled?.timer);
    const done = () => { clearTimeout(wheeled?.timer); wheeled = null; i.onchange(); };
    wheeled = { i, done, timer: setTimeout(done, 300) };
  });
  const cap = el('div', 'cap');
  const show = (v) => { put($('.big', s), num(v)); cap.style.bottom = `calc(${pos(v)} - 14px)`; };
  f.append(el('div', 'slot'), mark, m.box, i, cap); s.meter = m;
  const now = el('div', 'row'), dk = el('div', 'row'), pan = el('div', 'row'); pan.append(el('span', '', 'Pan'), el('b'));
  now.append(el('span', '', 'Now'), el('b')); dk.append(el('span'), el('b'));
  const mute = el('button', 'mute', 'MUTE'); mute.type = 'button'; mute.onclick = () => act('mute', { id: p.id });
  mute.setAttribute('aria-label', 'Mute ' + p.name + ' in this preset');
  s.append(f, now, dk, pan, el('div', 'chip'), mute);
  s.update = (q) => {
    if (dragging !== q.id) { i.value = q.target; show(q.target); }
    const off = q.now !== null && q.status !== 'on target';
    mark.hidden = q.now === null; if (q.now !== null) mark.style.bottom = pos(q.now); mark.classList.toggle('bad', off);
    put($('b', now), q.now === null ? '\u2013' : num(q.now));
    put($('span', dk), q.desk_is === 'sub send' ? 'Sub' : 'Desk'); put($('b', dk), desk(q.desk_db));
    const turned = q.pan !== null && q.pan_saved !== null && q.pan !== q.pan_saved && !q.muted_in_preset;
    put($('b', pan), q.pan === null ? '\u2013' : q.pan); pan.classList.toggle('turned', turned); pan.title = turned ? `The preset has ${q.pan_saved}` : q.pan === null ? 'A stereo pair: left alone' : 'In Main, on the desk';
    const diff = q.now === null ? 0 : Math.abs(q.now - q.target).toFixed(1);
    const [text, cls] = { 'on target': ['ON TARGET', 'ok'], low: ['LOW ' + diff, 'warn'], high: ['HIGH ' + diff, 'warn'], muted: ['MUTED', ''], 'no signal': ['NO SIGNAL', ''], 'fader down': ['FADER DOWN', ''], playing: ['PLAYING', ''], hiss: ['HISS. MIC OFF?', 'warn'],
      'desk muted': ['MUTED ON DESK', 'warn'], 'desk on': ['ON AT DESK', 'warn'], 'still in sub': ['STILL IN SUB', 'warn'], 'no desk': ['NO DESK', ''] }[q.status];
    const c = $('.chip', s); put(c, text); c.className = 'chip ' + cls;
    mute.setAttribute('aria-pressed', q.muted_in_preset);
    s.classList.toggle('off', q.muted_in_preset);
  };
  return s;
}

function makeOut(name, main) {
  const o = el('div', main ? 'out main' : 'out'), f = el('div', 'fader');
  const m = makeMeter(); o.meter = m;
  f.append(el('div', 'slot'), m.box, el('div', 'cap'));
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
    : d.preset.tonight_at ? 'Soundchecked ' + clock(d.preset.tonight_at)
    : d.preset.learned_at ? 'Learned ' + when(d.preset.learned_at) + '. Not soundchecked tonight' : 'Not learned or soundchecked for ' + d.pa.names[d.pa.in_use]);
  const key = d.parts.map((p) => p.id + p.name + p.kind).join();
  if (!strips || strips.key !== key) { strips = { key, ids: d.parts.map((p) => p.id), list: d.parts.map(makeStrip) }; $('#strips').replaceChildren(...strips.list); }
  d.parts.forEach((p, i) => strips.list[i].update(p));
  if (!outs) { outs = [...d.foh.low.map((m) => makeOut(m.name, false)), makeOut('MAIN', true)]; $('#fohs').replaceChildren(...outs); }
  d.foh.low.forEach((m, i) => outs[i].update(m.db, m.muted)); outs.at(-1).update(d.foh.main_db, d.foh.main_muted);
  put($('#paname'), d.pa.on_desk ? d.pa.names[d.pa.on_desk] : live ? 'Neither PA' : '');
  put($('#bassto'), { own: 'Sub + Bass Cab', house: 'Main' }[d.pa.on_desk] ?? '\u2013');
  put($('#level'), `${d.preset.level.toFixed(0)} dB, max ${d.preset.ceiling.toFixed(0)}`);
  const M = $('#micnow'); put(M, d.mic.db !== null ? d.mic.db.toFixed(1) + ' dB' + (d.mic.over ? ' TOO LOUD' : '') : d.mic.channel ? 'Calibrate' : 'Set up mic');
  M.classList.toggle('over', d.mic.over); M.classList.toggle('warned', !!d.mic.channel && !!d.mic.problem);
  const X = $('#extras');
  if (X.children.length !== d.extras.length) X.replaceChildren(...d.extras.map((x) => { const b = el('button'); b.type = 'button'; b.onclick = () => act('mute', { id: x.id }); b.append(el('b', '', x.name), el('br'), el('span')); return b; }));
  d.extras.forEach((x, i) => { const b = X.children[i]; b.setAttribute('aria-pressed', x.muted_in_preset); b.setAttribute('aria-label', 'Mute ' + x.name + ' in this preset');
    put($('span', b), live && x.muted_on_desk !== x.muted_in_preset ? (x.muted_on_desk ? 'Muted on desk' : 'On at desk') : x.muted_in_preset ? 'Muted' : 'On'); });
  $('#learn').disabled = !live || !!d.busy; $('#undo').disabled = !live || !d.can_undo || !!d.busy; $('#undo').title = d.can_undo ?? '';
  if (error && Date.now() - errorAt > 8000) error = '';
  put($('#msg'), error || (d.busy ? 'Working\u2026' : d.message)); $('#msg').className = error ? 'bad' : '';
  const run = d.soundcheck?.state === 'running', B = $('#badge');
  B.hidden = !run && !d.preset.tonight_at; B.className = 'badge ' + (run ? 'run' : 'locked'); put(B, run ? 'AUTO RUNNING' : 'LOCKED');
  drawSoundcheck($('#soundcheck'), d, view === 'soundcheck', error || (d.busy ? 'Working\u2026' : d.message), !!error);
  drawLearned($('#learned'), d, view === 'learned');
  drawAnalyse($('#analyse'), d, view === 'analyse');
  drawTune($('#tune'), d, view === 'tune', error || d.message, !!error);
  playNoise(d.noise.on && d.noise.page === page, d.noise);
  drawMic(d);
  drawUpdate(d.update);
  drawTablet(d.tablet);
  drawPlugs(d.plugins);
  const A = $('#ask');
  if (d.ask && asked !== d.ask.token) {
    asked = d.ask.token; put($('h2', A), d.ask.title);
    $('.lines', A).replaceChildren(...d.ask.lines.map((t) => el('li', '', t))); $('.warns', A).replaceChildren(...d.ask.warnings.map((t) => el('li', '', t)));
    put($('#yes'), d.ask.go); if (!A.open) A.showModal(); $('#no').focus();
  } else if (!d.ask && A.open) A.close();
}

function show(v) {
  view = v;
  for (const id of ['mix', 'learned', 'tune', 'soundcheck', 'analyse']) $('#' + id).hidden = id !== v;
  $('.presets').hidden = v !== 'mix'; $('footer').hidden = v === 'soundcheck';
  for (const b of document.querySelectorAll('.tab')) { b.classList.toggle('on', b.dataset.view === v); if (b.dataset.view === v) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); }
  if (S) draw(S);
}
for (const b of document.querySelectorAll('.tab')) b.onclick = () => show(b.dataset.view);
$('#auto').onclick = () => show('soundcheck');
$('#toanalyse').onclick = () => { show('analyse'); act('analyse'); };
for (const b of document.querySelectorAll('[data-close]')) b.onclick = () => b.closest('dialog').close();

$('#level').onclick = () => {
  put($('#leveldlg h2'), `${S.preset.name}, ${S.pa.names[S.pa.in_use]}`);
  $('#lv').value = S.preset.level; $('#ce').value = S.preset.ceiling; $('#leveldlg').showModal();
};
$('#leveldlg form').onsubmit = (e) => { e.preventDefault(); $('#leveldlg').close(); act('level', { level: +$('#lv').value, ceiling: +$('#ce').value }); };
export const openMic = () => { $('#reading').value = ''; $('#micdlg').showModal(); if (S) drawMic(S); };
$('#micnow').onclick = openMic;
document.addEventListener('open-mic', openMic);
$('#micch').onchange = (e) => act('mic', { channel: e.target.value ? +e.target.value : null });
$('#cal').onsubmit = (e) => { e.preventDefault(); act('calibrate', { reading: +$('#reading').value }); };
function drawMic(d) {
  if (!$('#micdlg').open) return;
  const sel = $('#micch'), key = JSON.stringify(d.mic.spare);
  if (sel.dataset.key !== key) {
    sel.dataset.key = key;
    sel.replaceChildren(new Option('None', ''), ...d.mic.spare.map((c) => new Option(`${c.channel}  ${c.name}`, c.channel)));
  }
  if (document.activeElement !== sel) sel.value = d.mic.channel ?? '';
  put($('#miclive'), !d.mic.channel ? '' : d.mic.raw === null ? 'No meters yet' : d.mic.db !== null ? `Now ${d.mic.db.toFixed(1)} dB in the room` : `Desk meter ${num(d.mic.raw)} dB`);
  put($('#micbad'), error || (d.mic.channel ? d.mic.problem : '')); $('#micbad').hidden = !$('#micbad').textContent; $('#cal').hidden = !d.mic.channel;
}

const U = $('#updates');
function drawUpdate(u) {
  const ready = !!u.found && u.can_install, busy = u.state !== 'idle';
  U.hidden = !u.can_install; U.classList.toggle('go', ready); put(U, ready ? 'Update to ' + u.found : 'Updates');
  put($('#upver'), u.version); put($('#uptext'), u.text);
  $('#upask').hidden = $('#upgo').hidden = !ready; put($('#upgo'), 'Update to ' + u.found);
  $('#upgo').disabled = $('#upcheck').disabled = busy;
}
U.onclick = () => $('#updlg').showModal();
$('#upcheck').onclick = () => act('update_check');
$('#upgo').onclick = () => act('update');

// The tablet's own copy of this screen gets no `tablet`, so it can't add another or turn itself on.
let tabs = '';
function drawTablet(t) {
  $('#tablet').hidden = !t;
  if (!t || !$('#tabdlg').open) return;
  const on = $('#tabon'), pin = t.pin;
  on.setAttribute('aria-pressed', t.on); put(on, t.on ? 'Tablet is on' : 'Tablet is off'); $('#tabadd').disabled = !t.on;
  put($('#tabbad'), error || t.problem); $('#tabbad').hidden = !$('#tabbad').textContent;
  put($('#tabpin'), pin ? `PIN ${pin.slice(0, 3)} ${pin.slice(3)}` : '');
  put($('#tabwhere'), pin ? `Type it on the tablet in the next ${Math.ceil(t.pin_left / 60)} min. It works once. If the tablet can't find this PC, type ${t.addresses[0] ?? 'its address'}.`
    : t.on && t.addresses[0] ? 'This PC is ' + t.addresses[0] : '');
  const key = JSON.stringify(t.tablets);
  if (tabs !== key) {
    tabs = key;
    $('#tablist').replaceChildren(...t.tablets.map((x) => { const li = el('li', '', `${x.name}, added ${when(x.at)} `); li.append(btn('Forget', () => act('tablet', { what: 'forget', tablet: x.id }), 'small')); return li; }));
  }
  $('#tabtry').hidden = !t.to_try.length; put($('#tableft'), t.to_try.join(', '));
  $('#tabgo').disabled = !!S.busy; put($('#tabgo'), t.trying ? 'Trying ' + t.trying : 'Try them on the desk');
}
$('#tablet').onclick = () => { $('#tabdlg').showModal(); if (S) drawTablet(S.tablet); };
$('#tabon').onclick = () => act('tablet', { what: S.tablet.on ? 'off' : 'on' });
$('#tabadd').onclick = () => act('tablet', { what: 'pin' });
$('#tabgo').onclick = async () => { await act('tablet', { what: 'try' }); if (!error) $('#tabdlg').close(); };

// The Plugin Host's racks: which channels are on their plugins, and what the safety net did. The tablet's copy gets none.
let plugKey = '';
function drawPlugs(p) {
  const B = $('#plugs'), bad = $('#plugbad');
  B.hidden = !p || (!p.found && !p.racks.length);
  if (!p) { bad.hidden = true; return; }
  const fell = p.racks.filter((r) => r.fell);
  const alarm = p.alarm || fell.map((r) => `${r.name} went back to dry at ${clock(r.fell.at)}: ${r.fell.why}.`).join(' ');
  bad.hidden = !alarm; put(bad, alarm); bad.className = p.alarm && p.down ? 'bad' : '';
  put(B, p.on.length ? `Plugins: ${p.on.length} on` : 'Plugins'); B.classList.toggle('warned', !!alarm); B.classList.toggle('armed', p.armed);
  if (!$('#plugdlg').open) return;
  put($('#plughost'), !p.found ? 'The Plugin Host isn\u2019t open on this PC.' : p.down ? `Not ready: ${p.down}.`
    : `Plugin Host ${p.version} is running with its sound on.` + (p.armed ? ' The safety net is watching.' : ''));
  put($('#plugwarn'), error || p.alarm); $('#plugwarn').hidden = !$('#plugwarn').textContent;
  const key = JSON.stringify(p.racks);
  if (plugKey === key) return;
  plugKey = key;
  $('#pluglist').replaceChildren(...(p.racks.length ? p.racks : [null]).map((r) => {
    if (!r) return el('li', '', 'No racks yet. Add them in the Plugin Host.');
    const li = el('li', 'plug'), on = r.where === 'plugins';
    const say = r.problem || (r.fell ? `Went back to dry at ${clock(r.fell.at)}: ${r.fell.why}.`
      : { plugins: 'On its plugins', dry: 'Dry', both: 'Both are in Main. Pick one.', none: 'Neither is in Main. Pick one.' }[r.where] ?? '')
      + (r.faults.length ? ` Switched off in the rack: ${r.faults.join(', ')}.` : '');
    const text = el('div', 'grow'); text.append(el('b', '', r.name), el('br'), el('span', '', `${r.mix.length ? 'Mix ' + r.mix.join(' + ') + ' (the whole PA)' : 'Channel ' + (r.from.join(' + ') || '?')}, back on ${r.back.join(' + ') || '?'}. ${say}`));
    const a = btn('Plugins', () => act('plugins', { rack: r.id, on: true }), 'small'), b = btn('Dry', () => act('plugins', { rack: r.id, on: false }), 'small');
    a.setAttribute('aria-pressed', on); b.setAttribute('aria-pressed', r.where === 'dry'); a.disabled = b.disabled = !!r.problem;
    li.append(text, a, b);
    return li;
  }));
}
$('#plugs').onclick = () => { plugKey = ''; $('#plugdlg').showModal(); if (S) drawPlugs(S.plugins); };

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

requestAnimationFrame(meterFrame);
const ms = new EventSource('/api/meters');
ms.onmessage = (e) => { live = JSON.parse(e.data); };
ms.onerror = () => { live = null; };
const es = new EventSource('/api/events');
es.onmessage = (e) => draw(JSON.parse(e.data));
show('mix');
es.onerror = () => { playNoise(false); const b = $('#lost'); b.hidden = false; put(b, 'The app has stopped. Start 0.05 AUTO MIX again.'); };
