// Shared by every screen.
export const $ = (q, el = document) => el.querySelector(q);
export const LO = -20, HI = 5;
export const page = String(Math.random()).slice(2); // this window, so only one of them plays the speaker check noise
export const pos = (v, lo = LO, hi = HI) => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100)) + '%';
export const num = (v) => { const t = Math.abs(v).toFixed(1); return (t === '0.0' ? '' : v > 0 ? '+' : '\u2212') + t; };
export const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
export const put = (e, t) => { if (e.textContent !== t) e.textContent = t; };
export const btn = (text, click, cls = '') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = click; return b; };

// The scroll wheel over something: calls move with how many clicks, up is positive. A scroll that started somewhere
// else carries on scrolling, so running down a page doesn't move what it passes.
let over = null, at = 0, part = 0;
document.addEventListener('wheel', (e) => { const t = performance.now(); if (t - at > 250) { over = null; part = 0; } else if (over === null) over = document; at = t; }, { capture: true, passive: true });
export const wheel = (box, move) => box.addEventListener('wheel', (e) => {
  if (over === document || e.ctrlKey) return;
  if (over !== box) { over = box; part = 0; }
  e.preventDefault();
  part += Math.max(-3, Math.min(3, -(e.deltaY || (e.shiftKey ? e.deltaX : 0)) / (e.deltaMode === 1 ? 3 : e.deltaMode === 2 ? 1 : 100)));
  const n = Math.trunc(part + Math.sign(part) * 0.01);
  part -= n;
  if (n) move(n);
}, { passive: false });

let draw = () => {};
export const onDraw = (f) => { draw = f; };
export async function act(name, body = {}) {
  try {
    const r = await fetch('/api/do/' + name, { method: 'POST', headers: { 'X-Auto-Mix': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await r.json();
    if (r.ok) draw(d); else draw(null, d.error);
  } catch { draw(null, 'The app isn\u2019t answering.'); }
}

export function buttons(box, list, pressed, click) {
  const key = JSON.stringify(list);
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren(...list.map((x) => { const b = btn(x.name, () => click(x.id)); b.dataset.id = x.id; return b; }));
  }
  for (const b of box.children) b.setAttribute('aria-pressed', b.dataset.id === pressed);
}
