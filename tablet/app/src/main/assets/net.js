// How the tablet reaches the programs. On the tablet the Android side does it (window.Tablet), because a page can't by itself.
// On a PC, dev.py stands in for it.
const net = (() => {
  const waiting = {}, streams = {};
  let n = 0;
  const native = window.Tablet;
  // The Android side answers here
  window.netDone = (id, answer) => { waiting[id]?.(answer); delete waiting[id]; };
  window.netLine = (id, text) => streams[id]?.line(JSON.parse(text));
  window.netEnd = (id, status) => { const s = streams[id]; delete streams[id]; s?.end(status); };
  const ask = (what, body) => new Promise((done) => {
    if (native) { const id = String(++n); waiting[id] = done; native[what](id, JSON.stringify(body)); return; }
    fetch('/net/' + what, { method: 'POST', body: JSON.stringify(body) }).then((r) => r.json()).then(done, () => done(what === 'scan' ? [] : { status: 0 }));
  });
  return {
    // {url, method, headers, body, pick} -> {status, text, cookie, server}. Status 0: nothing answered. pick: only these parts of a big answer
    fetch: (q) => ask('fetch', q),
    // which of these ports answer on the home network: ["192.168.1.5:8766"]
    scan: (ports) => ask('scan', { ports }),
    stream: (url, headers, line, end) => {
      const id = String(++n);
      streams[id] = { line, end };
      if (native) native.open(id, JSON.stringify({ url, headers }));
      else {
        const stop = new AbortController();
        streams[id].stop = stop;
        (async () => {
          try {
            const r = await fetch('/net/stream', { method: 'POST', body: JSON.stringify({ url, headers }), signal: stop.signal });
            const read = r.body.pipeThrough(new TextDecoderStream()).getReader();
            for (let rest = ''; ;) {
              const { value, done } = await read.read();
              if (done) break;
              const parts = (rest + value).split('\n');
              rest = parts.pop();
              for (const p of parts) if (p.startsWith('data: ')) window.netLine(id, p.slice(6)); else if (p.startsWith('status: ')) window.netEnd(id, +p.slice(8));
            }
          } catch { /* closed */ }
          window.netEnd(id, 0);
        })();
      }
      return () => { const s = streams[id]; delete streams[id]; if (native) native.close(id); else s?.stop.abort(); };
    },
    // a program's own screen, under our tabs. It can't reach any of this
    guest: (url, cookie, top) => native ? native.guest(url, cookie, top) : (window.guestAt = { url, cookie, top }),
    guestHide: () => native ? native.guestHide() : (window.guestAt = null),
    ucSurface: () => native ? native.ucSurface() : false,
  };
})();
