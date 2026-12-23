// The Tune PA screen: what the mic hears from each speaker, and the GEQ to fix it.
import { $, act, btn, el, num, page, put } from './common.js';

const W = 900, H = 380, L = 44, R = 12, T = 14, B = 30, LO = -18, HI = 12;
const NS = 'http://www.w3.org/2000/svg';
let ui = null, picked = null, looking = null, drawn = '';

const x = (i) => L + (i + 0.5) * (W - L - R) / 31;
const y = (v) => T + (HI - Math.max(LO, Math.min(HI, v))) / (HI - LO) * (H - T - B);
const svg = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); if (text !== undefined) e.textContent = text; return e; };
const hz = (f) => f >= 1000 ? f / 1000 + 'k' : String(f);
const path = (a) => a.map((v, i) => v === null ? null : [x(i), y(v)]).reduce((s, p, i, all) => p ? s + (i && all[i - 1] ? 'L' : 'M') + p.map((n) => n.toFixed(1)).join(' ') : s, '');

function graph(s, bands) {
  const g = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', class: 'graph' });
  g.setAttribute('aria-label', s.curve ? `${s.name}: ${s.off_before} dB away from the target on average${s.off_after === null ? '' : `, now ${s.off_after}`}` : `${s.name}: not measured`);
  for (let v = LO; v <= HI; v += 6) { g.append(svg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: v ? 'gl' : 'gl zero' }), svg('text', { x: L - 8, y: y(v) + 4, class: 'ax', 'text-anchor': 'end' }, num(v).replace('.0', ''))); }
  bands.forEach((f, i) => { if ([31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000].includes(f)) g.append(svg('text', { x: x(i), y: H - 9, class: 'ax', 'text-anchor': 'middle' }, hz(f))); });
  const w = (W - L - R) / 31 * 0.62, bars = s.gains ?? s.now;
  bars.forEach((v, i) => { if (v) { const r = svg('rect', { x: x(i) - w / 2, y: Math.min(y(0), y(v)), width: w, height: Math.abs(y(v) - y(0)), rx: 2, class: s.gains ? 'gq' : 'gq now' }); r.append(svg('title', {}, `${hz(bands[i])} Hz: ${num(v)} dB`)); g.append(r); } });
  if (s.target) g.append(svg('path', { d: path(s.target), class: 'ln tgt' }));
  if (s.curve) g.append(svg('path', { d: path(s.curve), class: s.after ? 'ln old' : 'ln cur' }));
  if (s.after) g.append(svg('path', { d: path(s.after), class: 'ln aft' }));
  if (!s.curve) g.append(svg('text', { x: (W + L) / 2, y: H / 2 - 8, class: 'none', 'text-anchor': 'middle' }, 'Not measured yet'));
  return g;
}

function build(root) {
  const cards = el('div', 'spcards'), panel = el('section', 'panel tunemain'), side = el('div', 'tuneside');
  cards.setAttribute('role', 'group'); cards.setAttribute('aria-label', 'Speakers');
  const say = el('div', 'tsay'); say.append(el('h1'), el('p'), el('div', 'bar')); $('.bar', say).append(el('i')); say.setAttribute('role', 'status');
  const wrap = el('div', 'gwrap'), key = el('div', 'gkey'), go = el('div', 'scbtns');
  const b = { measure: btn('', () => act('tune', { what: 'measure', speakers: [...picked], page }), 'go'), apply: btn('Set the GEQs', () => act('tune', { what: 'apply' })),
     again: btn('Start again', () => act('tune', { what: 'again' })), stop: btn('STOP', () => act('stop'), 'bigstop') };
  go.append(...Object.values(b));
  panel.append(say, wrap, key, go);
  const match = el('section', 'panel tunematch');
  match.append(el('h2', '', 'Match the speakers'), el('p', 'quiet'), el('div', 'mrows'), el('div', 'row mbtns'));
  const m = { match: btn('Set sub and cab level', () => act('tune', { what: 'match' })), cross: btn('Check crossover', () => act('tune', { what: 'cross', page })), usual: btn('Save as usual', () => act('tune', { what: 'usual' })) };
  $('.mbtns', match).append(...Object.values(m));
  const main = el('div', 'tunecol'); main.append(panel, match);
  const venues = el('div', 'panel'), mic = el('div', 'panel');
  const name = el('input'); name.maxLength = 30; name.placeholder = 'Venue'; name.setAttribute('aria-label', 'Name for these GEQ settings'); name.autocomplete = 'off';
  const form = el('form', 'row'), save = el('button', '', 'Save'); form.append(name, save);
  form.onsubmit = (e) => { e.preventDefault(); act('tune', { what: 'save', name: name.value }); name.value = ''; };
  venues.append(el('h2', '', 'Saved GEQs'), el('div', 'vlist'), form);
  const file = el('input'); file.type = 'file'; file.accept = '.txt,.cal,.csv'; file.hidden = true;
  file.onchange = async () => { if (file.files[0]) await act('tune', { what: 'mic_file', text: await file.files[0].text() }); file.value = ''; };
  mic.append(el('h2', '', 'Mic calibration file'), el('p', 'quiet'), file, el('div', 'row'));
  $('.row', mic).append(btn('Load file', () => file.click()), btn('Remove', () => act('tune', { what: 'mic_file', text: '' })));
  side.append(venues, mic);
  root.replaceChildren(cards, main, side);
  return { cards, panel, match, m, say, wrap, key, b, venues, mic };
}

const CROSS = { add: 'Adding up', cancel: 'Cancelling', mixed: 'Bit of both', apart: 'Barely overlap' };
const by = (v) => Math.abs(v) < 0.05 ? 'Level' : `${Math.abs(v).toFixed(1)} dB ${v < 0 ? 'quieter' : 'louder'}`;

function matchRows(m) {
  const row = (name, big, small, warn) => { const r = el('div', 'mrow' + (warn ? ' off' : '')); r.append(el('b', '', name), el('span', 'mbig', big), el('span', 'msay', small)); return r; };
  const rows = [];
  if (m.sides) {
    const p = ['low', 'mid', 'high'].filter((k) => k in m.sides).map((k) => `${k} ${num(m.sides[k])}`).join('   ');
    rows.push(row('RIGHT against LEFT', by(m.sides.all), m.sides_note || p, !!m.sides_note));
  }
  for (const s of m.low) rows.push(row(`${s.name} against the tops`, `${num(s.now)} dB`, s.want === null ? 'No usual saved yet' : `Usual ${num(s.want)}. ${Math.abs(s.off) < 1 ? 'Matched' : `${Math.abs(s.off).toFixed(1)} dB too ${s.off > 0 ? 'loud' : 'quiet'}`}`, s.off !== null && Math.abs(s.off) >= 1));
  for (const c of m.cross) rows.push(row(c.name, CROSS[c.state], c.state === 'cancel' ? `Worst at ${hz(c.worst)} Hz. Swap the polarity (\u00d8) on one of them, or move it, then check again.` : c.state === 'mixed' ? `Worst at ${hz(c.worst)} Hz. Moving one a little may help.` : '', c.state === 'cancel'));
  return rows;
}

export function drawTune(root, d, shown, message, bad) {
  if (!shown) return;
  ui ??= build(root);
  const t = d.tune, live = d.link.status === 'live', run = !!t?.running;
  if (!t) { put($('h1', ui.say), 'Waiting for the desk'); return; }
  const can = t.speakers.filter((s) => !s.problem).map((s) => s.id);
  picked = new Set([...(picked ?? can)].filter((id) => can.includes(id))); if (!picked.size) picked = new Set(can);
  looking ??= t.speakers[0].id;
  if (run) { const at = t.speakers.find((s) => t.running.startsWith(s.name)); if (at) looking = at.id; }
  const what = t.applied ? 'Check it' : `Measure place ${t.places + 1}`;
  put($('h1', ui.say), run ? t.running : bad ? message : t.applied ? (t.speakers.some((s) => s.after) ? 'Checked' : 'GEQs set') : t.places ? `${t.places} ${t.places === 1 ? 'place' : 'places'} measured` : 'Tune the PA');
  put($('p', ui.say), run ? 'Quiet please. The band is muted until it finishes.' : d.busy ? 'Working\u2026' : t.note || 'Put the mic where the crowd stands, at ear height. Do this before the soundcheck, in a quiet room.');
  const bar = $('.tsay .bar', ui.panel); bar.hidden = !run; $('i', bar).style.width = t.progress * 100 + '%';
  const B = ui.b; put(B.measure, what);
  B.measure.hidden = B.again.hidden = B.apply.hidden = run; B.stop.hidden = !run;
  B.measure.disabled = !live || !!d.busy || !d.control; B.apply.disabled = !live || !!d.busy || !d.control || !t.places || t.applied;
  B.again.disabled = !t.places || !!d.busy;
  const M = ui.m, no = !live || !!d.busy || !d.control;
  M.match.disabled = no || !t.match.low.some((s) => s.want !== null); M.usual.disabled = !!d.busy || !t.match.low.length; M.cross.disabled = no || t.speakers.some((s) => s.id === 'sub' && s.problem);
  B.measure.title = d.control ? '' : 'Turn Control on first';

  const key = JSON.stringify([t.speakers, t.tunes, t.match, t.mic_file, [...picked], looking, run, d.busy, d.control]);
  if (key === drawn) return;
  drawn = key;
  ui.cards.replaceChildren(...t.speakers.map((s) => {
    const c = el('div', 'spcard' + (s.id === looking ? ' look' : '')), tick = el('input'), lab = el('label');
    tick.type = 'checkbox'; tick.checked = picked.has(s.id) && !s.problem; tick.disabled = !!s.problem || run;
    tick.onchange = () => { if (tick.checked) picked.add(s.id); else picked.delete(s.id); if (!picked.size) picked.add(s.id); drawn = ''; drawTune(root, d, shown, message, bad); };
    lab.append(tick, el('span', '', 'Measure'));
    const b = btn('', () => { looking = s.id; drawn = ''; drawTune(root, d, shown, message, bad); }, 'spname');
    b.setAttribute('aria-pressed', s.id === looking); b.append(el('b', '', s.name), el('small', '', s.problem || (s.off_after !== null ? `${s.off_before} \u2192 ${s.off_after} dB off target` : s.off_before !== null ? `${s.off_before} dB off target` : s.geq ? `GEQ ${s.geq}` : '')));
    c.append(b, lab); return c;
  }));
  const s = t.speakers.find((q) => q.id === looking);
  ui.wrap.replaceChildren(graph(s, t.bands));
  const k = (cls, text) => el('span', cls, text);
  ui.key.replaceChildren(...[s.curve && k(s.after ? 'k-old' : 'k-cur', s.after ? 'Before' : 'What the mic hears'), s.after && k('k-aft', 'Now'), s.target && k('k-tgt2', 'Target'), s.gains ? k('k-bar', t.applied ? 'GEQ set' : 'GEQ suggested') : s.now.some((v) => v) && k('k-now', 'GEQ now')].filter(Boolean));
  if (t.together && ['left', 'right'].includes(s.id)) ui.key.append(el('span', 'quiet', 'Left and right share one GEQ on the desk'));
  const rows = matchRows(t.match);
  $('.mrows', ui.match).replaceChildren(...rows);
  put($('p', ui.match), rows.length ? 'On a night that sounds right, press Save as usual. After that it matches every venue to it.' : 'Measure the tops, sub and bass cab from the same place, with the mic in the middle. This then shows how they compare.');
  $('.vlist', ui.venues).replaceChildren(...[...t.tunes, { name: 'Flat' }].map((v) => { const r = el('div', 'row'), a = btn(v.name, () => act('tune', { what: 'load', name: v.name })); a.disabled = !live || !d.control || !!d.busy; r.append(a); if (v.at) { const rm = btn('\u00d7', () => act('tune', { what: 'forget', name: v.name }), 'x'); rm.setAttribute('aria-label', 'Remove ' + v.name); r.append(rm); } return r; }));
  put($('p', ui.mic), t.mic_file ? 'Loaded. It corrects for this mic.' : 'Optional. The file that came with your Sonarworks mic makes the top end more accurate.');
  $('.row', ui.mic).children[1].hidden = !t.mic_file;
}
