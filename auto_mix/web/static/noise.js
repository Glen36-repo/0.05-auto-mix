// Noise for the speaker check and Tune PA, played by this PC into the desk's PC music channels. About -30 dBFS.
// band 0 is pink noise. Any other band is noise a third of an octave wide around that many Hz.

const told = (n) => fetch('/api/do/noise_playing', { method: 'POST', headers: { 'X-Auto-Mix': '1' }, body: JSON.stringify({ n }) });
let ctx = null, live = null, playing = 0;
const LEVEL = 10 ** (-30 / 20), made = new Map();

function pink(rate) {
  const n = rate * 4, d = new Float32Array(n), b = [0, 0, 0];
  for (let i = 0; i < n; i++) { // Paul Kellet's pink filter
    const w = Math.random() * 2 - 1;
    b[0] = 0.99765 * b[0] + w * 0.0990460; b[1] = 0.96300 * b[1] + w * 0.2965164; b[2] = 0.57000 * b[2] + w * 1.0526913;
    d[i] = b[0] + b[1] + b[2] + w * 0.1848;
  }
  return d;
}

// Every frequency inside the band, equally loud, with random timing: exact edges, and it loops without a click.
function third(rate, f) {
  const n = 2 ** 17, re = new Float64Array(n), im = new Float64Array(n);
  const lo = Math.ceil(f / 2 ** (1 / 6) * n / rate), hi = Math.min(n / 2 - 1, Math.floor(f * 2 ** (1 / 6) * n / rate));
  for (let k = lo; k <= hi; k++) { const p = Math.random() * 2 * Math.PI; re[k] = Math.cos(p); im[k] = Math.sin(p); }
  for (let i = 1, j = 0; i < n; i++) { let bit = n >> 1; for (; j & bit; bit >>= 1) j ^= bit; j ^= bit; if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; } }
  for (let len = 2; len <= n; len <<= 1) {
    const a = 2 * Math.PI / len, half = len >> 1;
    for (let k = 0; k < half; k++) {
      const c = Math.cos(a * k), s = Math.sin(a * k);
      for (let i = k; i < n; i += len) {
        const j = i + half, x = re[j] * c - im[j] * s, y = re[j] * s + im[j] * c;
        re[j] = re[i] - x; im[j] = im[i] - y; re[i] += x; im[i] += y;
      }
    }
  }
  return Float32Array.from(re);
}

function buffer(band) {
  if (!made.has(band)) {
    const d = band ? third(ctx.sampleRate, band) : pink(ctx.sampleRate);
    let sum = 0; for (const v of d) sum += v * v;
    const k = LEVEL / Math.sqrt(sum / d.length); for (let i = 0; i < d.length; i++) d[i] *= k;
    const b = ctx.createBuffer(1, d.length, ctx.sampleRate); b.copyToChannel(d, 0); made.set(band, b);
  }
  return made.get(band);
}

function hush() {
  if (!live) return;
  const { src, gain } = live; live = null;
  gain.gain.cancelScheduledValues(ctx.currentTime); gain.gain.setTargetAtTime(0, ctx.currentTime, 0.015);
  src.stop(ctx.currentTime + 0.15);
}

export function playNoise(on, noise = {}) {
  if (!on) { hush(); playing = 0; return; }
  if (noise.n === playing) return;
  playing = noise.n;
  ctx ??= new AudioContext();
  ctx.resume();
  hush();
  const src = new AudioBufferSourceNode(ctx, { buffer: buffer(noise.band ?? 0), loop: true }), gain = ctx.createGain(), pan = ctx.createStereoPanner();
  pan.pan.value = noise.side === 'left' ? -1 : noise.side === 'right' ? 1 : 0;
  gain.gain.value = 0; gain.gain.setTargetAtTime(1, ctx.currentTime, noise.band ? 0.03 : 0.3);
  src.connect(gain).connect(pan).connect(ctx.destination); src.start();
  live = { src, gain };
  if (ctx.state === 'running') told(noise.n); else ctx.resume().then(() => told(noise.n));
}
