// The Analyse screen: vocals and guitars compared, and what to do about each finding.
import { $, act, btn, el, num, put } from './common.js';

const x = (v) => Math.max(0, Math.min(100, (v + 12) / 20 * 100));
let ui = null, picks = {}, at = 0, drawn = '';

export function drawAnalyse(root, d, shown) {
  if (!shown) return;
  if (!ui) {
    const left = el('div', 'anleft'), right = el('section', 'finds');
    root.replaceChildren(left, right); ui = { left, right };
  }
  const a = d.analysis;
  if ((a?.at ?? 0) !== at) { at = a?.at ?? 0; picks = {}; }
  const key = JSON.stringify([a, picks, d.link.status, d.control, d.busy]);
  if (key === drawn) return;
  drawn = key;
  const again = btn(a ? 'Analyse again' : 'Analyse', () => act('analyse'), 'go');
  again.disabled = d.link.status !== 'live';
  if (!a || !a.enough) {
    ui.left.replaceChildren();
    ui.right.replaceChildren(el('h1', '', a ? 'Not enough playing yet' : 'Nothing analysed'), el('p', 'quiet', 'Play a song, then press Analyse. It looks back over the last 5 minutes and changes nothing by itself.'), again);
    return;
  }
  const V = el('section', 'panel'), G = el('section', 'panel');
  const head = (h, s) => { const r = el('div', 'row'); r.append(el('h2', '', h), el('span', '', s)); return r; };
  V.append(head('Vocals', 'dB against the band, quiet to loud lines'));
  for (const v of a.vocals) {
    const r = el('div', 'vrow'), g = el('div', 'range'), band = el('i', 'span'), avg = el('i', 'avg'), t = el('i', 'tgt'), n = el('div', 'val');
    band.style.left = x(v.quiet) + '%'; band.style.width = x(v.loud) - x(v.quiet) + '%'; avg.style.left = x(v.level) + '%'; t.style.left = x(v.target) + '%';
    g.append(band, avg, t); g.setAttribute('role', 'img'); g.setAttribute('aria-label', `${v.name} averages ${num(v.level)} dB, target ${num(v.target)}, spread ${v.spread.toFixed(0)} dB`);
    n.append(el('b', '', num(v.level)), el('small', '', `spread ${v.spread.toFixed(0)} dB`)); r.append(el('b', '', v.name), g, n); V.append(r);
  }
  if (!a.vocals.length) V.append(el('p', 'quiet', 'No singing heard over the band.'));
  else { const k = el('div', 'keyline'); k.append(el('span', 'k-avg', 'Average'), el('span', 'k-span', 'Quiet to loud'), el('span', 'k-tgt', 'Target')); V.append(k); }
  G.append(head('Guitars, left and right', 'rhythm level, solos left out'));
  if (a.guitars.length === 2) {
    const [l, r] = a.guitars, row = el('div', 'gtrs'), side = (g, c) => { const s = el('div', c); s.append(el('b', '', g.name), el('strong', '', num(g.level)), el('small', '', [g.side, g.solo ? `solos +${g.solo.toFixed(0)} dB` : ''].filter(Boolean).join(', '))); return s; };
    const bars = el('div', 'bars'); for (const g of [l, r]) { const b = el('div'), i = el('i'); i.style.width = Math.max(4, Math.min(100, (g.level + 20) / 20 * 100)) + '%'; b.append(i); bars.append(b); }
    row.append(side(l, 'gl'), bars, side(r, 'gr')); G.append(row);
    const gap = Math.abs((l.level - l.target) - (r.level - r.target)), good = !a.finds.some((f) => f.id === 'guitars');
    G.append(el('p', good ? 'okline' : 'warn', `${gap.toFixed(1)} dB apart, against their targets.${good ? ' Balanced.' : ''}`));
  } else G.append(el('p', 'quiet', 'Didn\u2019t hear both guitars.'));
  ui.left.replaceChildren(V, G);

  const left = a.finds.filter((f) => !picks[f.id]).length, fix = Object.keys(picks).filter((i) => picks[i] === 'fix'), keep = Object.keys(picks).filter((i) => picks[i] === 'keep');
  const top = el('div', 'row'); top.append(el('h1', '', !a.finds.length ? 'Nothing to fix' : left ? `${left} ${left === 1 ? 'thing' : 'things'} to check` : 'All checked'), el('span', '', `${a.seconds} s of the band`));
  const cards = a.finds.map((f) => {
    const c = el('article', picks[f.id] ? 'find done' : 'find'), w = el('div'), bs = el('div', 'pick'); w.append(el('b', '', f.title), el('span', '', f.fix));
    const pick = (v) => btn({ fix: picks[f.id] === 'fix' ? 'Fixing' : 'Fix', keep: picks[f.id] === 'keep' ? 'Kept' : 'Keep' }[v], () => { if (picks[f.id] === v) delete picks[f.id]; else picks[f.id] = v; drawAnalyse(root, d, true); }, v);
    const bf = pick('fix'), bk = pick('keep'); bf.setAttribute('aria-pressed', picks[f.id] === 'fix'); bk.setAttribute('aria-pressed', picks[f.id] === 'keep');
    if (Object.keys(f.moves).length) bs.append(bf); bs.append(bk); c.append(w, bs); return c;
  });
  const go = btn(left ? `Pick for ${left} more, or apply these` : fix.length ? `Apply ${fix.length} ${fix.length === 1 ? 'fix' : 'fixes'}` : 'Save', () => act('fixes', { fix, keep }), 'go apply');
  go.disabled = !(fix.length + keep.length) || (fix.length && !d.control) || !!d.busy;
  const parts = [top, ...cards];
  if (a.finds.length) parts.push(go);
  if (fix.length && !d.control) parts.push(el('p', 'warn', 'Turn Control on to apply fixes.'));
  again.className = ''; parts.push(again);
  ui.right.replaceChildren(...parts);
}
