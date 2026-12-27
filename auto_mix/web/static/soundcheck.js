// The Soundcheck screen: big enough to read from the stage with a bass on.
import { $, act, btn, buttons, el, num, page, put } from './common.js';

const WORD = { skipped: 'Skipped', 'by hand': 'By hand', set: 'Set', moving: 'Moving', 'fader down': 'Fader down', hiss: 'Mic off?', heard: 'Heard', listening: 'Listening', 'not heard': 'Not heard' };
let mode = 'fly', monitors = true, ui = null, last = null;

function build(root) {
  const top = el('div', 'sctop'), toggle = el('div', 'toggle'), note = el('span', 'quiet');
  toggle.setAttribute('role', 'group'); toggle.setAttribute('aria-label', 'How to soundcheck');
  top.append(toggle, note);
  const need = el('section', 'need'), words = el('div', 'words');
  words.append(el('span', 'over'), el('h1'), el('span', 'under'), el('div', 'bar'));
  $('.bar', words).append(el('i'));
  const count = el('div', 'count'); count.append(el('b'), el('span'));
  need.append(words, count);
  const body = el('div', 'scbody'), steps = el('ol', 'steps'), right = el('div', 'scright'), cards = el('section', 'cards'), facts = el('div', 'facts'), foh = el('div', 'fohline'), mons = el('section', 'mons');
  mons.setAttribute('aria-label', 'Monitors');
  cards.setAttribute('aria-label', 'What it has heard');
  right.append(need, facts, cards, mons, foh); body.append(steps, right);
  const idle = el('section', 'idle');
  const speakers = el('div', 'panel'), mic = el('div', 'panel');
  speakers.append(el('h2', '', 'Speaker check'), el('p', '', 'Noise out of one speaker at a time, heard by the FOH mic. 0.05 FOH only, in a quiet room.'), el('ul', 'spk'), el('p', 'gap quiet'), el('p', 'warn'), el('div', 'row'));
  $('.row', speakers).append(btn('Check speakers', () => act('speakers', { page })), btn('Save as usual', () => act('speakers_usual')));
  mic.append(el('h2', '', 'FOH mic'), el('p'), el('div', 'row'));
  $('.row', mic).append(btn('Set up mic', () => document.dispatchEvent(new Event('open-mic'))));
  const mix = el('div', 'panel');
  mix.append(el('h2', '', 'Monitor mixes'), el('p'), el('div', 'row'));
  $('.row', mix).append(btn('Set the monitors too', () => { monitors = !monitors; drawSoundcheck(...last); }), btn('See what\u2019s learned', () => $('[data-view=learned]').click()));
  idle.append(mix, speakers, mic);
  const msg = el('p', 'scmsg'); msg.setAttribute('role', 'status');
  const bar = el('div', 'scbtns');
  const b = {
    start: btn('START', () => act('soundcheck', { mode, monitors }), 'go start'),
    lock: btn('Lock what\u2019s set', () => act('check', { what: 'lock' })),
    redo: btn('Redo step', () => act('check', { what: 'redo_step' })),
    skip: btn('Skip', () => act('check', { what: 'skip_step' })),
    undo: btn('Undo', () => act('undo')),
    stop: btn('STOP', () => act('stop'), 'bigstop'),
  };
  bar.append(...Object.values(b));
  root.replaceChildren(top, body, idle, msg, bar);
  return { toggle, note, need, count, steps, cards, facts, foh, mons, idle, mix, speakers, mic, msg, b, body };
}

function card(id) {
  const c = btn('', null, 'card');
  c.append(el('span', 'name'), el('b'), el('span', 'bar'), el('small')); $('.bar', c).append(el('i')); c.dataset.id = id;
  return c;
}

export function drawSoundcheck(root, d, shown, message, bad) {
  if (!shown) return;
  last = [root, d, shown, message, bad];
  ui ??= build(root);
  const c = d.soundcheck, on = c?.state === 'running', live = d.link.status === 'live';
  if (c && on) mode = c.mode;
  buttons(ui.toggle, [{ id: 'fly', name: 'On the fly' }, { id: 'steps', name: 'Step by step' }], mode, (m) => { mode = m; if (last[1].soundcheck?.state === 'running') act('check', { what: 'mode', mode: m }); else drawSoundcheck(...last); });
  put(ui.note, mode === 'fly' ? 'Play anything, in any order. It slowly corrects the mix while you play, then locks once it settles.' : 'It tells each person when to play.');
  const p = c?.prompt ?? { over: `${d.preset.name}, ${d.pa.names[d.pa.in_use]}`, big: 'SOUNDCHECK', under: d.control ? 'Press START when the band is ready' : 'Turn Control on, then press START', kind: 'all' };
  ui.need.className = 'need ' + p.kind + (on ? '' : ' small');
  put($('.over', ui.need), p.over); put($('h1', ui.need), p.big); put($('.under', ui.need), p.under);
  const mm = c ? `${Math.floor(c.elapsed / 60)}:${String(c.elapsed % 60).padStart(2, '0')}` : '';
  ui.count.hidden = !c; put($('b', ui.count), mm); put($('span', ui.count), c ? `${c.set} of ${c.of} parts set` : '');

  const stepping = on && c.mode === 'steps';
  ui.steps.hidden = !stepping; ui.facts.hidden = !stepping; ui.cards.hidden = !c || stepping; ui.body.classList.toggle('rest', !on);
  const cur = stepping && c.part ? c.cards.find((x) => x.id === c.part) : null, bar = $('.words .bar', ui.need);
  bar.hidden = !cur; if (cur) $('i', bar).style.width = cur.heard * 100 + '%';
  if (stepping) {
    if (ui.steps.children.length !== c.steps.length) ui.steps.replaceChildren(...c.steps.map((_, i) => { const li = el('li'), b = btn('', () => act('check', { what: 'go_to', step: i })); b.append(el('i'), el('span')); $('span', b).append(el('b'), el('small')); li.append(b); return li; }));
    c.steps.forEach((s, i) => { const li = ui.steps.children[i]; li.className = s.state; put($('i', li), s.state === 'done' ? '\u2713' : String(i + 1)); put($('b', li), s.name); put($('small', li), s.note); $('button', li).disabled = s.name === 'Lock'; if (s.state === 'now') $('button', li).setAttribute('aria-current', 'step'); else $('button', li).removeAttribute('aria-current'); });
    const part = cur && d.parts.find((x) => x.id === cur.id);
    const rows = part ? [['Target against the band', num(part.target)], ['Now', part.now === null ? '\u2013' : num(part.now)], ['Desk fader', cur.goal !== cur.fader ? `${num(cur.fader)} \u2192 ${num(cur.goal)}` : num(cur.fader)]]
      : c.foh ? [['FOH target', c.foh.target.toFixed(0) + ' dB'], ['At the mic', d.mic.db === null ? '\u2013' : d.mic.db.toFixed(1) + ' dB'], ['Overall moved', num(c.foh.offset) + ' dB']] : [];
    if (ui.facts.children.length !== rows.length) ui.facts.replaceChildren(...rows.map(() => { const f = el('div'); f.append(el('span'), el('b')); return f; }));
    rows.forEach(([k, v], i) => { put($('span', ui.facts.children[i]), k); put($('b', ui.facts.children[i]), v); });
  }
  if (c && !stepping) {
    const key = c.cards.map((x) => x.id).join();
    if (ui.cards.dataset.key !== key) { ui.cards.dataset.key = key; ui.cards.replaceChildren(...c.cards.map((x) => card(x.id))); }
    c.cards.forEach((x, i) => {
      const k = ui.cards.children[i], again = ['set', 'moving', 'by hand'].includes(x.state);
      k.className = `card ${x.kind} s-${x.state.replace(' ', '-')}`; k.disabled = !on;
      k.onclick = () => act('check', { what: again ? 'redo' : 'skip', part: x.id });
      put($('.name', k), x.name); put($('b', k), WORD[x.state]); put($('small', k), on ? x.note : x.state === 'skipped' ? '' : `${num(x.start)} \u2192 ${num(x.fader)} dB${x.note.includes('limit') ? ', limit' : ''}`); $('i', k).style.width = x.heard * 100 + '%';
      k.setAttribute('aria-label', `${x.name}, ${WORD[x.state]}. ${x.note}`);
    });
  }
  ui.foh.hidden = !c?.foh || stepping;
  if (c?.foh) put(ui.foh, `FOH level: target ${c.foh.target.toFixed(0)} dB, now ${d.mic.db === null ? '\u2013' : d.mic.db.toFixed(1)}, overall moved ${num(c.foh.offset)} dB. ${c.foh.note}`);

  ui.mons.hidden = !c?.monitors.length;
  if (c?.monitors.length) {
    const names = Object.fromEntries(d.parts.map((p) => [p.id, p.name]));
    const key = JSON.stringify(c.monitors);
    if (ui.mons.dataset.key !== key) {
      ui.mons.dataset.key = key;
      ui.mons.replaceChildren(...c.monitors.map((m) => {
        const x = el('div', 'mon m-' + m.state), moved = m.sends.filter((s) => Math.abs(s.now - s.start) >= 0.45), odd = m.sends.filter((s) => s.note);
        x.append(el('b', '', m.name), el('span', '', { waiting: 'After the faders', moving: 'Setting\u2026', set: moved.length ? `${moved.length} changed` : 'Already right', skipped: 'Skipped' }[m.state]));
        if (m.state !== 'waiting') for (const s of moved) x.append(el('small', '', `${names[s.part]} ${num(s.start)} \u2192 ${num(s.now)}`));
        for (const s of odd) x.append(el('small', 'odd', `${names[s.part]}: ${s.note}`));
        return x;
      }));
    }
  }

  ui.idle.hidden = on;
  if (!on) {
    const ready = d.learned.monitors.filter((m) => m.at && m.pre1), [flip] = $('.row', ui.mix).children;
    flip.setAttribute('aria-pressed', monitors); put(flip, monitors ? 'Set the monitors too: on' : 'Set the monitors too: off');
    put($('p', ui.mix), ready.length ? `Puts ${ready.map((m) => m.name).join(', ')} back to how you learned ${ready.length > 1 ? 'them' : 'it'}, while the band plays.` : 'None learned in this preset yet. Get everyone\u2019s monitor right once, with the band playing, then press Learn.');
    const s = d.speakers, busy = d.busy === 'speaker check';
    $('.spk', ui.speakers).replaceChildren(...(s?.results ?? []).map((r) => { const li = el('li', 'r-' + r.state.replace(' ', '-')); li.append(el('b', '', r.name), el('span', '', { ok: 'Good', odd: r.note, 'not heard': 'Not heard. ' + r.note, skipped: r.note }[r.state])); return li; }), ...(busy && s.running ? [el('li', 'r-now', s.running + '\u2026')] : []));
    const w = $('.warn', ui.speakers), gap = $('.gap', ui.speakers); put(w, s?.note ?? ''); put(gap, s?.gap ?? ''); gap.hidden = !s?.gap || s.note?.startsWith(s.gap); w.hidden = !s?.note;
    const [go, save] = $('.row', ui.speakers).children; go.disabled = !live || !!d.busy; save.hidden = !(s?.measured && Object.keys(s.measured).length);
    put(save, d.has_usual ? 'Replace usual' : 'Save as usual');
    put($('p', ui.mic), d.mic.problem || (d.mic.db === null ? 'Ready.' : `Ready. ${d.mic.db.toFixed(1)} dB now.`));
  }
  put(ui.msg, message); ui.msg.classList.toggle('bad', bad);
  const B = ui.b;
  B.start.hidden = on; B.start.disabled = !live || !!d.busy; put(B.start, c && !on ? 'START AGAIN' : 'START');
  B.lock.hidden = !on; B.redo.hidden = B.skip.hidden = !stepping; B.undo.hidden = on; B.undo.disabled = !d.can_undo || !!d.busy;
}
