// Pink noise for the speaker check, played by this PC into the desk's PC music channels. About -30 dBFS.
let ctx = null, gain = null, pan = null, src = null;

function start() {
  ctx = new AudioContext();
  const n = ctx.sampleRate * 4, buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0), b = [0, 0, 0, 0, 0, 0];
  let sum = 0;
  for (let i = 0; i < n; i++) { // Paul Kellet's pink filter
    const w = Math.random() * 2 - 1;
    b[0] = 0.99765 * b[0] + w * 0.0990460; b[1] = 0.96300 * b[1] + w * 0.2965164; b[2] = 0.57000 * b[2] + w * 1.0526913;
    d[i] = b[0] + b[1] + b[2] + w * 0.1848; sum += d[i] * d[i];
  }
  const k = 10 ** (-30 / 20) / Math.sqrt(sum / n);
  for (let i = 0; i < n; i++) d[i] *= k;
  gain = ctx.createGain(); gain.gain.value = 0;
  pan = ctx.createStereoPanner();
  src = new AudioBufferSourceNode(ctx, { buffer: buf, loop: true });
  src.connect(gain).connect(pan).connect(ctx.destination); src.start();
}

let was = false;
export function playNoise(on, side = 'both') {
  if (!on && !was) return;
  if (on && !ctx) start();
  if (on) { ctx.resume(); pan.pan.value = side === 'left' ? -1 : side === 'right' ? 1 : 0; }
  if (on !== was) { gain.gain.cancelScheduledValues(ctx.currentTime); gain.gain.setTargetAtTime(on ? 1 : 0, ctx.currentTime, on ? 0.3 : 0.03); }
  was = on;
}
