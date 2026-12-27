// The sound's way through the phone page (ui/hold.js and ui/src/ears.ts), without a phone: node hold_check.mjs
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import vm from 'node:vm';
let right = 0, wrong = 0;
const is = (what, ok, info = '') => { ok ? right++ : (wrong++, console.log('WRONG', what, info)); };
const here = new URL('.', import.meta.url).pathname.replace(/^\/(\w:)/, '$1');
const code = execFileSync('node', [here + '../voice-test/brain/node_modules/esbuild/bin/esbuild', here + 'ui/src/ears.ts', '--bundle', '--format=iife', '--global-name=made', '--target=chrome120'], { encoding: 'utf8' });

/** A phone whose microphone hears f(t). clearly: whether the app gives the clear sound; hiccup: how late it may come, in ms. */
async function phone({ f, cleaned = () => 0, clearly = () => true, hiccup = 0, arcon = () => 0, stored = {}, first = 0 }) {
  let Hold, time = 0, taken = 0;
  vm.runInNewContext(readFileSync(here + 'ui/hold.js', 'utf8'), { registerProcessor: (_, c) => { Hold = c; }, AudioWorkletProcessor: class { port = { postMessage: (m) => later.push([time + 1 + Math.random() * hiccup, () => node.onmessage({ data: m })]) }; }, sampleRate: 48000, Float32Array, Math, Array });
  const later = [], node = {};
  const hold = new Hold();
  const text = (from, to) => { const b = []; for (let i = from; i < to; i++) { const s = Math.round(f(i / 16000) * 32767); b.push(s & 255, (s >> 8) & 255); } return Buffer.from(b).toString('base64'); };
  const g = { console, Math, Float32Array, Uint8Array, atob, performance: { now: () => time }, localStorage: { getItem: (k) => stored[k] ?? null },
    phone: { micLive: () => { taken = Math.floor((time / 1000 + first) * 16000); return text(0, taken); }, clear: () => { const from = taken; taken = Math.floor((time / 1000 + first) * 50) * 320; return clearly(time) ? text(from, taken) : ''; }, micFree() {} },
    navigator: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) } }, GainNode: class { connect(x) { return x; } },
    AudioContext: class { sampleRate = 48000; state = 'running'; destination = {}; audioWorklet = { addModule: async () => {} }; createAnalyser() { return { getByteTimeDomainData: (a) => a.fill(128) }; } createMediaStreamSource() { return { connect() {}, disconnect() {} }; } createMediaStreamDestination() { return { stream: 1 }; } suspend() {} },
    AudioWorkletNode: class { constructor() { this.port = { postMessage: (m) => hold.port.onmessage({ data: m }), set onmessage(x) { node.onmessage = x; } }; } connect(x) { return x; } disconnect() {} } };
  g.window = g;
  vm.runInNewContext(code + ';this.Ears = made.Ears;', g);
  const ears = new g.Ears(() => arcon(time)); await ears.open(); ears.go();
  const out = [];
  return { ears, hold, out, run(ms) {
    for (const end = time + ms; time < end; time += 128 / 48) {
      for (let i = 0; i < later.length; i++) if (later[i][0] <= time) { later.splice(i, 1)[0][1](); i--; }
      const a = new Float32Array(128), b = new Float32Array(128);
      for (let i = 0; i < 128; i++) a[i] = cleaned(time / 1000 + i / 48000);
      hold.process([[a]], [[b]]); out.push(...b);
    }
    return out;
  } };
}
const rms = (x) => Math.sqrt(x.reduce((s, v) => s + v * v, 0) / Math.max(1, x.length));
const holes = (x) => { let n = 0; for (let i = 0; i + 128 <= x.length; i += 128) n += x.slice(i, i + 128).every((v) => v === 0) ? 1 : 0; return n; };
const pure = (x, hz) => { let a = 0, b = 0; x.forEach((v, i) => { a += v * Math.cos(2 * Math.PI * hz * i / 48000); b += v * Math.sin(2 * Math.PI * hz * i / 48000); }); return Math.sqrt(2) * Math.hypot(a, b) / x.length / rms(x); };
const tone = (t) => 0.02 * Math.sin(2 * Math.PI * 440 * t), other = (t) => 0.05 * Math.sin(2 * Math.PI * 1000 * t);
const sec = (x, a, b) => x.slice(a * 48000, b * 48000);
{
  const p = await phone({ f: tone, cleaned: other, hiccup: 12 }); const x = p.run(6000);
  is('the clear sound is used', pure(sec(x, 2, 2.5), 440) > 0.98, pure(sec(x, 2, 2.5), 440)); is('made louder', rms(sec(x, 3, 5)) > 0.05 && rms(sec(x, 3, 5)) < 0.1, rms(sec(x, 3, 5)));
  is('only numbers', x.every(Number.isFinite)); is('without holes', holes(sec(x, 1, 6)) <= 2, holes(sec(x, 1, 6))); is('it stays near', p.hold.kept.length < 60, p.hold.kept.length); is('it says so', p.ears.clear > 85, p.ears.clear);
}
{
  const p = await phone({ f: tone, cleaned: other, clearly: () => false }); const x = p.run(3000);
  is('without it the cleaned one', pure(sec(x, 1, 1.5), 1000) > 0.98 && holes(sec(x, 0.5, 3)) === 0, holes(sec(x, 0.5, 3))); is('it says so 2', p.ears.clear === 0);
}
{
  const p = await phone({ f: tone, cleaned: other, arcon: (t) => (t > 2000 && t < 4000 ? 0.4 : 0) }); const x = p.run(7000);
  is('before ARCON talks: clear', pure(sec(x, 1, 1.5), 440) > 0.98); is('while it talks: cleaned', pure(sec(x, 2.4, 2.9), 1000) > 0.98); is('its last word too', pure(sec(x, 4.2, 4.5), 1000) > 0.98); is('then clear again', pure(sec(x, 5.5, 6), 440) > 0.98);
}
{
  const p = await phone({ f: tone, cleaned: other, clearly: (t) => t < 2000 || t > 4000 }); const x = p.run(6000);
  is('music begins: cleaned', pure(sec(x, 2.8, 3.3), 1000) > 0.98, pure(sec(x, 2.8, 3.3), 1000)); is('music ends: clear', pure(sec(x, 5, 5.5), 440) > 0.98); is('hardly a hole', holes(sec(x, 1, 6)) < 90, holes(sec(x, 1, 6)));
}
{
  const p = await phone({ f: tone, cleaned: other, stored: { 'arcon-ears': 'cleaned' } }); const x = p.run(2000);
  is('switched off from home', pure(sec(x, 1, 1.5), 1000) > 0.98);
}
{ // called by name: 2 seconds were kept, then talk, and room noise after it. It catches up in the quiet part.
  const talk = (t) => (t < 4 ? tone(t) : 0.0015 * (Math.random() - 0.5) * 3.4); const p = await phone({ f: talk, cleaned: other, first: 2 }); const x = p.run(9000); if (process.argv[2]) console.log(p.hold.floor, p.hold.quiet, p.hold.first.length, p.hold.kept.length, rms(sec(x, 6, 7)), rms(sec(x, 8, 9)), rms(sec(x, 3, 3.5)));
  is('what was said before', pure(sec(x, 0.2, 0.7), 440) > 0.97, pure(sec(x, 0.2, 0.7), 440)); is('only numbers 2', x.every(Number.isFinite)); is('it catches up', p.hold.first.length + p.hold.kept.length < 45, p.hold.first.length + p.hold.kept.length);
}
{ // loud and soft
  const p = await phone({ f: (t) => 15 * tone(t), cleaned: other }); const x = p.run(2000); is('a loud voice is not made louder', Math.max(...sec(x, 1, 2).slice(0, 20000)) < 0.35, Math.max(...sec(x, 1, 1.3)));
}
console.log(`${right} right, ${wrong} wrong`);
process.exit(wrong ? 1 : 0);
