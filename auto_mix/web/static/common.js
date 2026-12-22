// Shared by every screen.
export const $ = (q, el = document) => el.querySelector(q);
export const LO = -20, HI = 5;
export const page = crypto.randomUUID(); // this window, so only one of them plays the speaker check noise
export const pos = (v, lo = LO, hi = HI) => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100)) + '%';
export const num = (v) => { const t = Math.abs(v).toFixed(1); return (t === '0.0' ? '' : v > 0 ? '+' : '\u2212') + t; };
export const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
export const put = (e, t) => { if (e.textContent !== t) e.textContent = t; };
export const btn = (text, click, cls = '') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = click; return b; };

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
