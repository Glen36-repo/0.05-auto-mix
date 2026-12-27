// The Learned screen: everything Learn saved, next to what it was, and buttons to touch it up. Nothing here moves the desk.
import { $, act, btn, buttons, el, num } from './common.js';

let mix = 'foh', drawn = '';
const OFF = -83;
const db = (v) => v <= OFF ? 'Off' : num(v);
const pan = (v) => v === 0 ? 'C' : `${v < 0 ? 'L' : 'R'} ${Math.abs(v)}`;
const when = (s) => new Date(s * 1000).toLocaleString('en-AU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: 'numeric', minute: '2-digit' });

// One number with - and +. was: what Learn heard; when it's different, tapping it goes back.
function cell(p, label, what, v, was, step, show, extra = {}) {
  const c = el('div', 'lcell'), row = el('div', 'lstep');
  if (v === null || v === undefined) { c.append(el('span', 'quiet', '\u2013')); return c; }
  const go = (to) => act('touch_up', { what, part: p.id, to, ...extra });
  const less = btn('\u2212', () => go(v - step)), more = btn('+', () => go(v + step)), n = el('b', '', show(v));
  less.setAttribute('aria-label', `${p.name} ${label} down`); more.setAttribute('aria-label', `${p.name} ${label} up`);
  less.dataset.key = `${mix}:${p.id}:${what}:-`; more.dataset.key = `${mix}:${p.id}:${what}:+`;
  row.append(less, n, more); c.append(row);
  if (was !== null && was !== undefined && Math.abs(v - was) > 0.04) {
    const back = btn(`Learned ${show(was)}. Go back`, () => go(null), 'lback'); back.setAttribute('aria-label', `${p.name} ${label}: go back to ${show(was)}`); c.append(back); n.className = 'touched';
  }
  return c;
}

const table = (heads, rows) => {
  const t = el('div', 'ltable'); t.style.setProperty('--cols', heads.length - 1);
  t.append(...heads.map((h) => el('div', 'lhead', h)), ...rows.flat()); return t;
};
const who = (p, note) => { const w = el('div', 'lname ' + p.kind); w.append(el('b', '', p.name), el('small', '', note)); return w; };

export function drawLearned(root, d, shown) {
  if (!shown) return;
  const L = d.learned, mixes = L.monitors;
  if (mix !== 'foh' && !mixes.some((m) => m.id === mix)) mix = 'foh';
  const key = JSON.stringify([L, mix, d.preset.id, d.pa.in_use, d.busy, d.parts.map((p) => p.name)]);
  if (key === drawn) return;
  drawn = key;
  const focus = document.activeElement?.dataset?.key;
  const top = el('div', 'ltop'), tabs = el('div', 'toggle'), body = el('section', 'panel lbody');
  tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Which mix');
  buttons(tabs, [{ id: 'foh', name: 'FOH' }, ...mixes.map((m) => ({ id: m.id, name: m.name }))], mix, (m) => { mix = m; drawLearned(root, d, true); });
  top.append(tabs, el('span', 'quiet', 'Changing a number here changes what\u2019s saved. The desk doesn\u2019t move.'));
  if (mix === 'foh') {
    const head = el('div', 'row'); head.append(el('h2', '', `${d.preset.name}, ${d.pa.names[d.pa.in_use]}`), el('span', '', L.at ? 'Learned ' + when(L.at) : 'Not learned yet')); body.append(head);
    if (!L.at) body.append(el('p', 'quiet', 'Get a mix you like with the band playing, then press Learn. What it saved shows up here.'));
    else {
      const names = Object.fromEntries(d.parts.map((p) => [p.id, p]));
      body.append(el('p', 'quiet', 'Target: how loud against the band, what a soundcheck aims for. Fader and pan: what the desk goes to when you pick the preset.'));
      body.append(table(['', 'Target', 'Fader', 'Pan'], L.rows.map((r) => { const p = names[r.id];
        return [who(p, r.muted ? 'Muted in this preset' : r.heard ? 'Heard' : 'Not heard, target kept'),
          cell(p, 'target', 'target', r.target, r.target_was, 0.5, num), cell(p, 'fader', 'fader', r.fader, r.fader_was, 0.5, db), cell(p, 'pan', 'pan', r.pan, r.pan_was, 5, pan)]; })));
    }
  } else {
    const m = mixes.find((x) => x.id === mix), head = el('div', 'row');
    head.append(el('h2', '', `${m.name} in ${d.preset.name}`), el('span', '', m.at ? 'Learned ' + when(m.at) : 'Not learned yet')); body.append(head);
    if (!m.pre1) body.append(el('p', 'warn', 'This mix isn\u2019t set to Pre 1 on the desk, so a soundcheck leaves it alone.'));
    else if (!m.at) body.append(el('p', 'quiet', 'Get this monitor right with the band playing, then press Learn. Until then a soundcheck leaves it alone.'));
    else {
      body.append(el('p', 'quiet', 'How much of each part goes to this monitor. At a soundcheck, someone quieter or louder than when you learned it is turned up or down to match.'));
      body.append(table(['', 'Send', 'On the desk now'], d.parts.filter((p) => m.sends[p.id] || p.id in m.now).map((p) => { const s = m.sends[p.id];
        return [who(p, !s ? 'Not learned' : s.heard ? 'Heard' : 'Not heard, so it\u2019s left alone'), cell(p, 'send', 'send', s?.send, s?.was, 0.5, db, { mix: m.id }), el('div', 'lcell lnow', p.id in m.now ? db(m.now[p.id]) : 'Off')]; })));
      body.append(btn('Forget this monitor', () => act('forget_monitor', { mix: m.id }), 'small lforget'));
    }
  }
  root.replaceChildren(top, body);
  if (focus) $(`[data-key="${CSS.escape(focus)}"]`, root)?.focus();
}
