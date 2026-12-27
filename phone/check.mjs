// Tests the page's logic without a phone, a browser, a sound or ARCON:  node check.mjs
// The clock is a pretend one, so minutes pass at once.
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const here = dirname(fileURLToPath(import.meta.url)), modules = join(here, '../voice-test/brain/node_modules');
const { parseHTML } = createRequire(join(modules, 'x.js'))('linkedom');
const out = join(mkdtempSync(join(tmpdir(), 'arcon-')), 'app.js');
execFileSync('node', [join(modules, 'esbuild/bin/esbuild'), join(here, 'ui/src/app.ts'), '--bundle', '--format=iife', '--target=node22', `--outfile=${out}`, '--log-level=error']);
const code = readFileSync(out, 'utf8');
rmSync(dirname(out), { recursive: true });
const html = readFileSync(join(here, 'ui/index.html'), 'utf8');

/** A phone with ARCON's page on it. */
function phone(allowed = {}, { home = true, store = {} } = {}) {
  let time = 1000, id = 0;
  const jobs = new Map(), did = [], sent = [], lines = [];
  const { window: w, document } = parseHTML(html);
  const info = { x: 196, y: 32, corner: 40, mic: true, notes: true, over: true, assistant: true, battery: true, name: false, xiaomi: true, popup: true, silent: false, vpn: true, light: true, quiet: true, notices: true, contacts: true, ...allowed };
  const say = (name) => (...a) => { did.push([name, ...a]); if (name === 'place') { g.innerWidth = a[0] === 'ring' ? a[1] : 393; for (const f of on.resize ?? []) f(); } return ''; };
  const on = {};
  const track = () => ({ enabled: true, kind: 'audio', stop() {} });
  const stream = () => { const t = [track()]; return { getTracks: () => t, getAudioTracks: () => t }; };
  const node = () => ({ connect: (x) => x, disconnect() {}, fftSize: 0, getByteTimeDomainData: (b) => b.fill(128) });
  const pen = () => new Proxy({ canvas: null }, { get: (t, k) => (k in t ? t[k] : /Gradient/.test(k) ? () => ({ addColorStop() {} }) : () => {}), set: () => true });
  const make = document.createElement.bind(document);
  document.createElement = (tag) => {
    const e = make(tag);
    if (tag === 'canvas') e.getContext = (kind) => (kind === '2d' ? pen() : null);
    if (tag === 'select') e.add = (o) => e.append(o);
    if (tag === 'input') e.focus = () => did.push(['focus']);
    return e;
  };
  document.getElementById('light').getContext = () => pen();
  Object.assign(document.getElementById('speaker'), { play: async () => {}, muted: false });
  Object.defineProperty(document.getElementById('chip'), 'scrollWidth', { get: () => 180 });
  class Channel { readyState = 'connecting'; send(t) { if (!t.startsWith('ping')) sent.push(JSON.parse(t)); } }
  class Peer {
    iceGatheringState = 'complete'; connectionState = 'new';
    constructor() { lines.push(this); }
    addTransceiver() {} getSenders() { return []; }
    async getStats() { return new Map([['a', { type: 'remote-inbound-rtp', kind: 'audio', packetsLost: 3, roundTripTime: 0.08 }], ['b', { type: 'outbound-rtp', kind: 'audio', packetsSent: 1500 }]]); }
    createDataChannel() { return (this.channel = new Channel()); }
    async createOffer() { return {}; } async setLocalDescription() { this.localDescription = { sdp: 'x' }; }
    async setRemoteDescription() { this.channel.readyState = 'open'; this.channel.onopen(); }
    close() { this.channel.readyState = 'closed'; this.closed = true; }
  }
  const g = {
    document, window: null, console: { ...console, warn() {} }, URL, JSON, Math, Date, Promise, Uint8Array, Float32Array, Map, Set, AbortSignal: { timeout: () => undefined }, crypto: { randomUUID: () => String(++id) }, atob, encodeURIComponent,
    innerWidth: 393, innerHeight: 873, screen: { width: 393, height: 873 }, devicePixelRatio: 2.75, location: { search: '?test' }, matchMedia: () => ({ matches: true }),
    performance: { now: () => time }, requestAnimationFrame: (f) => { g.frame = f; }, CSS: {}, MediaStream: class {}, RTCPeerConnection: Peer, Option: function (t, v) { const o = make('option'); o.textContent = t; o.value = v; return o; },
    setTimeout: (f, ms = 0) => { jobs.set(++id, { f, at: time + ms }); return id; }, setInterval: (f, ms) => { jobs.set(++id, { f, at: time + ms, every: ms }); return id; },
    clearTimeout: (i) => jobs.delete(i), clearInterval: (i) => jobs.delete(i), addEventListener: (n, f) => (on[n] ??= []).push(f),
    localStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); } },
    navigator: { mediaDevices: { getUserMedia: async () => { if (!info.mic) throw new Error('no'); did.push(['mic on']); return stream(); } } },
    AudioContext: class { state = 'running'; sampleRate = 48000; destination = {}; audioWorklet = { addModule: async () => {} }; createAnalyser() { return node(); } createMediaStreamSource() { return node(); } createMediaStreamDestination() { return { stream: stream() }; } async resume() {} async suspend() { did.push(['sound off']); } async close() {} },
    AudioWorkletNode: class { port = { postMessage: (m) => did.push(['hold', m]) }; connect(x) { return x; } disconnect() {} }, GainNode: class { connect(x) { return x; } },
    fetch: async (to, how) => { did.push(['fetch', to, how]); if (!g.home) throw new Error('away'); return { ok: true, json: async () => (to === '/api/voices' ? { voices: ['George', 'Emma'], default: 'George', voice: { known: true, only: false }, app: 1 } : to === '/api/conversation' ? { lines: [{ who: 'You', text: 'Hello from the PC', at: Date.now() }] } : {}) }; },
    phone: { ...Object.fromEntries(['ready', 'place', 'blur', 'micLive', 'clear', 'micFree', 'busy', 'notify', 'tick', 'openLink', 'byName', 'learn', 'ask', 'unlock'].map((n) => [n, say(n)])), info: () => JSON.stringify(info) },
    home,
  };
  g.window = g; g.globalThis = g;
  vm.runInNewContext(code, vm.createContext(g));
  const flush = () => new Promise((r) => setImmediate(r));
  const p = {
    g, info, did, sent, lines, store, a: g.arcon,
    async wait(ms) {
      for (const end = time + ms; time < end;) {
        time = Math.min(end, time + 50);
        for (const [i, j] of [...jobs]) while (jobs.has(i) && j.at <= time) { if (j.every) j.at += j.every; else jobs.delete(i); j.f(); if (!j.every) break; }
        g.frame?.(time);
        await flush();
      }
    },
    news: (data) => g.arcon.hear({ type: 'server-message', data }), hear: (type, data = {}) => g.arcon.hear({ type, data }),
    async talk(text) { p.hear('user-started-speaking'); await p.wait(1200); p.hear('user-stopped-speaking'); p.hear('user-transcription', { final: true, text }); p.news({ meant: true }); await p.wait(300); },
    async answers(text, ms = 3000) { p.hear('bot-llm-text', { text }); p.hear('bot-llm-stopped'); await p.wait(400); p.hear('bot-started-speaking'); await p.wait(ms); p.hear('bot-stopped-speaking'); },
    place: () => did.filter((d) => d[0] === 'place').at(-1)?.[1], text: () => document.getElementById('ui').textContent, state: () => g.arcon.state(),
    press(name) { const b = [...document.querySelectorAll('button')].find((x) => x.textContent === name || x.getAttribute('aria-label') === name); if (!b) throw new Error(`No button "${name}" in: ${p.text()}`); b.onclick(); },
    async touch(x, y, x2 = x, y2 = y, ms = 80) { const t = { closest: () => null }; for (const f of on.pointerdown) f({ clientX: x, clientY: y, target: t }); await p.wait(ms); for (const f of on.pointerup) f({ clientX: x2, clientY: y2, target: t }); await p.wait(60); },
    count: (name) => did.filter((d) => d[0] === name).length,
  };
  return p;
}
const task = (o = {}) => ({ id: 't1', name: 'E-ink tablets', did: ['Searched'], count: 1, now: 'Reads a test', state: 'run', note: '', ...o });

let good = 0, bad = 0;
const is = (name, ok, more = '') => { if (ok) good++; else { bad++; console.log(`WRONG  ${name}  ${more}`); } };
const tests = {
  async 'a question and its answer'() {
    const p = phone(); await p.wait(500);
    is('nothing at first', p.place() === 'gone' && p.count('mic on') === 0 && p.lines.length === 0);
    p.a.open('button'); await p.wait(700);
    is('comes up, soft behind', p.place() === 'big' && p.did.some((d) => d[0] === 'blur' && d[1] > 0));
    is('listens and calls home', p.count('mic on') === 1 && p.state().up && p.did.some((d) => d[0] === 'hold' && d[1] === 'go'));
    const offer = JSON.parse(p.did.find((d) => d[0] === 'fetch' && d[1] === '/api/offer')[2].body);
    is('without its name, and without a greeting', offer.request_data.named === false && offer.request_data.quiet === true && offer.request_data.test === 'app');
    is('says who it is', p.did.find((d) => d[0] === 'fetch')[2].headers['x-arcon'] === '1');
    await p.talk('How many grams are in an ounce?');
    is('shows the words', p.text().includes('How many grams'), p.text());
    await p.answers('About 28.35 grams.');
    is('shows the answer', p.text().includes('28.35'), p.text());
    await p.wait(4000); is('waits for more', p.state().opened);
    await p.wait(6000); is('then goes', !p.state().opened && p.place() === 'gone', JSON.stringify(p.state()));
    is('microphone off', !p.a.ears.on && p.count('micFree') === 1);
    await p.wait(3000); is('hangs up and rests', !p.state().up && p.did.some((d) => d[0] === 'busy' && d[1] === false) && p.count('sound off') === 1);
    p.a.open('name'); await p.wait(700); is('comes again', p.place() === 'big' && p.state().up && p.count('mic on') === 2);
  },
  async 'nothing said'() {
    const p = phone(); p.a.open('button'); await p.wait(8000); is('still there', p.state().opened); await p.wait(6000); is('gone after a while', !p.state().opened && p.place() === 'gone');
  },
  async 'a noisy room'() {
    const p = phone(); p.a.open('button'); await p.wait(1000); p.hear('user-started-speaking'); await p.wait(25000); is('stays while someone talks', p.state().opened); await p.wait(20000); is('but not for ever', !p.state().opened);
  },
  async 'work in the background'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Compare e-ink tablets for me.'); p.news({ board: { tasks: [task()], ask: [] } });
    await p.answers("I'm on it.", 1500); await p.wait(5500);
    is('goes to the camera', p.place() === 'ring' && !p.state().opened, `${p.place()} ${JSON.stringify(p.state())}`);
    is('no microphone, but a line', !p.a.ears.on && p.state().up);
    await p.wait(20000); is('stays there', p.place() === 'ring' && p.a.scene().arcs.length === 1);
    p.news({ board: { tasks: [task({ count: 2, now: 'Compares the prices' })], ask: [] } }); await p.wait(200);
    is('says the new step', !p.g.document.getElementById('chip').hidden && p.g.document.getElementById('chip').textContent === 'Compares the prices');
    await p.wait(6000); is('and folds it again', p.g.document.getElementById('chip').hidden);
    await p.touch(50, 50); await p.wait(200); is('a tap lists the tasks', p.place() === 'card' && p.text().includes('E-ink tablets') && p.text().includes('Compares the prices'), p.text());
    p.press('Close'); await p.wait(300); is('and closes', p.place() === 'ring');
    p.a.open('button'); await p.wait(600); await p.talk('How far is the moon?'); is('a question in between', p.place() === 'big' && p.a.scene().arcs.length === 1 && p.a.scene().at === 'low');
    await p.answers('384,400 kilometres.'); await p.wait(7000); is('back to the camera', p.place() === 'ring');
    p.news({ board: { tasks: [task({ state: 'done', note: 'Tasks/Tablets.md' })], ask: [] } }); await p.wait(500);
    p.news({ said: "I'm done with the tablets. Three fit." }); await p.wait(400); p.hear('bot-started-speaking'); await p.wait(3000);
    is('tells that it is done', p.place() === 'card' && p.text().includes("I'm done with the tablets") && p.count('notify') === 0, p.text());
    p.hear('bot-stopped-speaking'); await p.wait(500); p.press('Show it'); await p.wait(300);
    is('shows it large', p.place() === 'big' && p.state().mode === 'answer' && p.a.scene().soft === 'full'); p.press('Open the note');
    is('opens the note', p.did.some((d) => d[0] === 'openLink' && d[1] === 'obsidian://open?file=Tasks%2FTablets.md'));
    p.press('Close'); await p.wait(2000); is('and is gone', p.place() === 'gone', p.place()); await p.wait(25000); is('hangs up', !p.state().up);
  },
  async 'needs a yes'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Clean up my downloads.'); p.news({ board: { tasks: [task({ name: 'Downloads' })], ask: [] } }); await p.answers('One moment, I look.', 1000); await p.wait(5000);
    is('at the camera', p.place() === 'ring', p.place()); p.news({ board: { tasks: [task({ name: 'Downloads' })], ask: ['Yes, move them', 'Keep them'] } }); p.news({ said: '48 old installers. Move them to the Recycle Bin?' }); await p.wait(400); p.hear('bot-started-speaking'); await p.wait(2500); p.hear('bot-stopped-speaking'); await p.wait(300);
    is('asks in a card', p.place() === 'card' && p.text().includes('48 old installers') && p.text().includes('Keep them') && p.a.scene().arcs[0].kind === 'ask', p.text());
    is('and hears the answer', p.a.ears.on); p.press('Yes, move them'); await p.wait(200);
    is('passes it on', p.sent.some((m) => m.type === 'send-text' && m.data.content === 'Yes, move them')); is('microphone off again', !p.a.ears.on); await p.wait(300); is('and works on', p.place() === 'ring', p.place());
  },
  async 'a timer'() {
    const p = phone(); p.a.open('button'); await p.wait(700); p.news({ said: 'Your tea is ready.', ring: true }); await p.wait(400);
    is('pulses with two buttons', p.a.scene().pulse && p.text().includes('Your tea is ready') && p.text().includes('5 more minutes'), p.text()); p.press('5 more minutes'); await p.wait(200);
    is('snoozes', p.sent.some((m) => m.data.content === 'Snooze for 5 minutes') && !p.a.scene().pulse);
    p.news({ said: 'Your tea is ready.', ring: true }); await p.wait(300); p.a.back(); await p.wait(300); is('back stops it', !p.a.scene().pulse);
  },
  async 'something failed'() {
    const p = phone(); p.a.open('button'); await p.wait(700); p.news({ board: { tasks: [task({ name: 'Trains' })], ask: [] } }); await p.wait(100); p.news({ board: { tasks: [task({ name: 'Trains', state: 'failed' })], ask: [] } });
    p.news({ said: "I couldn't find the train times." }); await p.wait(300); is('offers to try again', p.text().includes('Try again') && p.a.scene().arcs[0].kind === 'broken'); p.press('Try again'); await p.wait(100); is('tries', p.sent.some((m) => m.data.content === 'Try this again: Trains'));
  },
  async 'home out of reach'() {
    const p = phone({ vpn: false }, { home: false }); p.a.open('button'); await p.wait(1000); is('says that Tailscale is off', p.text().includes('Tailscale is off') && p.a.scene().alpha === 0.6, p.text());
    p.info.vpn = true; p.a.size(); await p.wait(200); is('or that home is away', p.text().includes("can't reach home"), p.text()); const n = p.did.filter((d) => d[1] === '/api/offer').length; await p.wait(9000); is('keeps trying', p.did.filter((d) => d[1] === '/api/offer').length > n);
    p.g.home = true; p.press('Try now'); await p.wait(1500); is('and gets there', p.state().up && !p.state().away && !p.text().includes("can't reach"), JSON.stringify(p.state()));
  },
  async 'home never answers'() { const p = phone({}, { home: false }); p.a.open('button'); await p.wait(100000); is('gives up', !p.state().opened && p.place() === 'gone'); const n = p.did.filter((d) => d[1] === '/api/offer').length; await p.wait(60000); is('and stops trying', p.did.filter((d) => d[1] === '/api/offer').length === n); is('rests', p.did.filter((d) => d[0] === 'busy').at(-1)[1] === false); },
  async 'the line breaks while it works'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Compare tablets.'); p.news({ board: { tasks: [task()], ask: [] } }); await p.answers("I'm on it.", 1000); await p.wait(5000); const n = p.lines.length; p.lines.at(-1).channel.readyState = 'closed'; p.lines.at(-1).channel.onclose(); await p.wait(3500);
    is('calls again', p.lines.length > n && p.state().up && p.place() === 'ring', `${p.lines.length} ${p.place()}`); is('without the microphone', !p.a.ears.on);
  },
  async 'sent away while it speaks'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Tell me about Rome.'); p.hear('bot-llm-text', { text: 'Rome is old.' }); p.hear('bot-started-speaking'); await p.wait(500); await p.touch(200, 300, 200, 420); is('silent at once', p.state().muted && !p.state().opened); await p.wait(1500); is('gone', p.place() === 'gone', p.place());
    p.a.open('button'); await p.wait(600); await p.talk('And Athens?'); is('speaks again next time', !p.state().muted);
  },
  async 'it opens an app itself'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Open Spotify.'); p.a.leaving(); p.hear('bot-llm-text', { text: 'Opening Spotify.' }); p.hear('bot-started-speaking'); await p.wait(300); p.a.hidden(); await p.wait(2200);
    is('its window goes, but it speaks on', !p.state().opened && !p.state().muted && p.place() !== 'big', JSON.stringify(p.state())); is('and the microphone is off', !p.a.ears.on);
    p.hear('bot-stopped-speaking'); await p.wait(9000); is('then it is gone', p.place() === 'gone', p.place());
    p.a.open('button'); await p.wait(600); await p.talk('Tell me about Rome.'); await p.wait(6000); p.hear('bot-llm-text', { text: 'Rome is old.' }); p.hear('bot-started-speaking'); await p.wait(300); p.a.hidden(); await p.wait(200); is('if they leave themselves, it is quiet', p.state().muted);
  },
  async 'more that it may do'() {
    const p = phone({ notices: false, contacts: false, light: false, quiet: false }); await p.a.openSettings(); is('offers it in the settings', ['Contacts', 'Do not disturb', 'See what plays', 'Change system settings'].every((x) => p.text().includes(x)), p.text());
    p.press('Allow'); is('asks for the contacts', p.did.some((d) => d[0] === 'ask' && d[1] === 'contacts')); const q = phone(); await q.a.openSettings(); is('and only what is missing', !q.text().includes('Contacts'));
  },
  async 'learning its name'() {
    const p = phone({ name: true, starts: false, learned: false }); await p.a.openSettings(); is('offers to learn the name, and to start by itself', p.text().includes('Learn how I say') && p.text().includes('Start by itself'), p.text());
    p.a.open('button'); await p.wait(500); p.a.learnName(); is('the phone listens', p.did.some((d) => d[0] === 'learn' && d[1] === true) && p.did.findLastIndex((d) => d[0] === 'micFree') < p.did.findLastIndex((d) => d[0] === 'learn'));
    p.a.learned('say', 0, 0, 0); is('nothing yet', p.text().includes('0 of 6'), p.text()); p.a.learned('say', 3, 0, 0); is('halfway', p.text().includes('3 of 6') && p.text().includes('further away'), p.text());
    await p.wait(20000); is('stays while they speak', p.state().mode === 'settings' && p.text().includes('3 of 6'), p.text()); p.a.learned('say', 6, 0, 0); p.a.learned('done', 6, 1, 6);
    is('says what it brought', p.text().includes('Learned') && p.text().includes('heard 1 before, and 6 now'), p.text()); p.did.length = 0; p.a.back(); is('is over then', !p.did.some((d) => d[0] === 'learn'));
    p.a.learnName(); p.a.back(); is('can be left', p.did.some((d) => d[0] === 'learn' && d[1] === false)); p.a.learned('say', 2, 0, 0); is('and is quiet then', !p.text().includes('2 of 6'));
    const q = phone({ name: false }); await q.a.openSettings(); is('not without "Hey ARCON"', !q.text().includes('Learn how I say'));
  },
  async 'in the settings of the phone'() {
    const p = phone({ hands: false, starts: true }); p.a.open('button'); await p.wait(700); await p.a.openSettings(); const line = p.lines.at(-1), n = p.lines.length; is('the line is there', !line.closed);
    p.press('Open'); is('opens the page', p.did.some((d) => d[0] === 'ask' && d[1] === 'hands')); p.did.length = 0; p.a.outside(true); await p.wait(2000);
    is('hangs up', line.closed && p.did.some((d) => d[0] === 'micFree')); is('its own settings stay', p.state().mode === 'settings' && p.state().opened);
    await p.wait(120000); is('does not call again', p.lines.length === n, p.lines.length); is('nor listen', !p.did.some((d) => d[0] === 'mic on'));
    p.info.hands = true; p.a.refresh(); await p.wait(1500); is('goes on when they are back', p.lines.length === n + 1 && !p.lines.at(-1).closed && p.did.some((d) => d[0] === 'mic on')); is('and knows it', !p.text().includes('Switch and press'));
    p.a.outside(true); await p.wait(310000); is('ends when they never come back', !p.state().opened && p.lines.at(-1).closed); p.a.open('name'); await p.wait(1500); is('and can be called again', !p.lines.at(-1).closed && p.state().opened);
    const q = phone({ hands: false }); q.a.open('button'); await q.wait(700); await q.talk('Turn on location.'); const own = q.lines.at(-1); q.a.outside(false); await q.wait(2500); is('answers first', !own.closed);
    q.hear('bot-llm-text', { text: 'You have to allow that, sir.' }); q.hear('bot-started-speaking'); await q.wait(3000); is('says it to the end', !own.closed); q.hear('bot-stopped-speaking'); await q.wait(3000); is('and then hangs up', own.closed && !q.state().opened, q.state());
    const r = phone(); r.a.open('button'); r.a.outside(true); await r.wait(3000); is('hangs up while it is still calling', r.lines.every((l) => l.closed), r.lines.length); r.a.open('button'); await r.wait(1500); is('a call from there is a call', !r.lines.at(-1).closed);
  },
  async 'left while it thinks'() {
    const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('What does my note about the car say?'); p.a.hidden(); await p.wait(2200); is('thinks at the camera', p.place() === 'ring' && p.a.scene().at === 'cam', p.place());
    p.hear('bot-llm-text', { text: 'The service is due in March.' }); p.hear('bot-started-speaking'); await p.wait(800); is('answers in a card', p.place() === 'card' && p.text().includes('due in March'), p.text()); p.hear('bot-stopped-speaking'); await p.wait(4000); is('then goes', p.place() === 'gone', p.place());
  },
  async 'a silent phone'() {
    const p = phone({ silent: true }); p.a.open('button'); await p.wait(700); await p.talk('Compare tablets.'); is('speaks when called', !p.state().muted); p.news({ board: { tasks: [task()], ask: [] } }); await p.answers("I'm on it.", 1000); await p.wait(5000); p.news({ board: { tasks: [task({ state: 'done' })], ask: [] } }); p.news({ said: 'The tablets are done.' }); await p.wait(300);
    is('otherwise a notification', p.state().muted && p.did.some((d) => d[0] === 'notify' && d[1] === 'The tablets are done.'));
  },
  async 'not allowed over other apps'() {
    const p = phone({ over: false }); p.a.open('button'); await p.wait(700); await p.talk('Compare tablets.'); p.news({ board: { tasks: [task()], ask: [] } }); await p.answers("I'm on it.", 1000); await p.wait(5000); is('goes away', p.place() === 'gone'); is('keeps the line', p.state().up);
    p.news({ board: { tasks: [task({ state: 'done' })], ask: [] } }); p.news({ said: 'The tablets are done.' }); await p.wait(300); is('and notifies', p.count('notify') === 1);
  },
  async 'by hand'() {
    const p = phone(); p.a.open('button'); await p.wait(1500); const s = p.a.web; await p.touch(s.x, s.y, s.x, s.y, 600); is('holding the orb opens the keys', p.state().mode === 'keys' && p.text().includes('Conversation'), JSON.stringify(p.state()));
    p.press('Type'); await p.wait(100); is('a field, no microphone', p.state().mode === 'type' && !p.a.ears.on && p.count('focus') === 1); p.a.keyboard(300); await p.wait(400); is('above the keyboard', p.a.web.keyboard === 300 && p.a.scene().at === 'mid');
    const f = p.g.document.querySelector('form'); f.querySelector('input').value = 'Call the bank at six'; f.onsubmit({ preventDefault() {} }); await p.wait(200); is('sends it', p.sent.some((m) => m.data.content === 'Call the bank at six') && p.text().includes('Call the bank')); await p.answers('I will remind you.'); await p.wait(1000); is('answers', p.text().includes('I will remind you')); is('still no microphone', !p.a.ears.on);
    p.a.openKeys(); p.press('Voice off'); is('voice off', p.store['arcon-voice'] === 'off' && p.sent.some((m) => m.data.t === 'quiet' && m.data.d === true)); p.press('Conversation'); await p.wait(200); is('the conversation, also from the PC', p.text().includes('Hello from the PC')); p.a.back(); await p.wait(100); is('back closes only the sheet', p.state().opened && !p.state().mode);
    await p.a.openSettings(); is('settings', p.text().includes('Answer to "Hey ARCON"') && p.text().includes('George') && !p.text().includes('Digital assistant')); p.a.back(); await p.touch(200, 200); is('a tap beside it sends it away', !p.state().opened);
  },
  async 'the first time'() {
    const p = phone({ mic: false, over: false, assistant: false, notes: false, battery: false, popup: false }); p.a.open('icon'); await p.wait(500); is('sets itself up', p.state().mode === 'settings' && p.text().includes('Set up ARCON') && p.text().includes('Microphone') && p.text().includes('Digital assistant') && p.text().includes('Show over other apps') && p.text().includes('More permissions') && p.place() === 'big', p.text());
    p.press('Allow'); is('asks for the microphone first', p.did.some((d) => d[0] === 'ask' && d[1] === 'mic')); p.info.mic = true; p.a.refresh(); await p.wait(100); is('and goes on', p.text().includes('Settings') && !p.text().includes('To hear you') && p.text().includes('power button')); is('no line yet', p.lines.length === 0);
    const q = phone({ mic: false }); q.a.open('button'); await q.wait(700); is('without a microphone it says so', q.text().includes('may not use the microphone'), q.text());
  },
  async 'a long answer'() { const p = phone(); p.a.open('button'); await p.wait(700); await p.talk('Plan a weekend at the sea.'); p.hear('bot-started-speaking'); for (let i = 0; i < 12; i++) { p.hear('bot-llm-text', { text: 'On Saturday it is dry, so take the coast path first. ' }); await p.wait(50); } is('opens as a sheet', p.state().mode === 'answer' && p.a.scene().at === 'sheet' && p.text().includes('Plan a weekend')); p.press('Close'); await p.wait(100); is('and closes', !p.state().mode); },
  async 'a question while the list is open'() {
    const p = phone(); p.a.open('button'); await p.wait(700); p.news({ board: { tasks: [task()], ask: [] } }); p.a.leave(); await p.wait(1500); p.news({ show: 'tasks' }); await p.wait(1000); is('the list', p.place() === 'card' && p.text().includes('Open conversation'), p.place() + ' ' + p.text());
    p.news({ board: { tasks: [task()], ask: ['Yes, move them', 'Keep them'] } }); p.news({ said: 'Move 48 files?' }); await p.wait(400); is('the question wins', p.text().includes('Move 48 files?') && p.text().includes('Keep them') && !p.text().includes('Open conversation'), p.text());
  },
  async 'a pause in a sentence'() {
    const p = phone(); p.a.open('button'); await p.wait(700); p.hear('user-started-speaking'); p.hear('user-transcription', { final: false, text: 'Open my companies' }); await p.wait(200); is('the words show while they are spoken', p.text().includes('Open my companies') || JSON.stringify(p.state()).includes('Open my companies'), JSON.stringify(p.state()));
    await p.talk('Open my companies note.'); await p.talk('Open my companies note and add Accenture.'); const before = p.state().lines ?? JSON.parse(p.store['arcon-conversation'] ?? '[]'); is('two messages', before.length === 2, JSON.stringify(before));
    p.hear('user-transcription', { final: true, text: 'Open my companies note and add Accenture, applied today.' }); p.news({ meant: true, again: true }); await p.wait(300); const after = p.state().lines ?? JSON.parse(p.store['arcon-conversation'] ?? '[]'); is('the whole takes the place of its half', after.length === 2 && after[1].text.endsWith('today.'), JSON.stringify(after));
  },
  async 'the phone is locked'() {
    const p = phone(); p.info.locked = true; await p.wait(500); p.a.open('name'); await p.wait(700);
    const offer = JSON.parse(p.did.find((d) => d[0] === 'fetch' && d[1] === '/api/offer')[2].body); is('says that it is locked', offer.request_data.locked === true, JSON.stringify(offer.request_data));
    p.news({ board: { tasks: [task()], ask: [] } }); await p.wait(500); is('hides what they work on', !p.text().includes('E-ink'), p.text());
    await p.talk('Read my notes.'); p.news({ unlock: 'Read my notes.' }); await p.answers('Unlock your phone for that, please, sir.'); is('asks to unlock', p.count('unlock') === 1);
    const said = () => p.sent.filter((m) => m.type === 'send-text').map((m) => m.data.content), told = () => p.sent.filter((m) => m.type === 'client-message' && m.data.t === 'locked').map((m) => m.data.d);
    p.a.unlocked(); await p.wait(200); is('not unlocked yet', said().length === 0 && told().length === 0);
    p.info.locked = false; p.a.unlocked(); await p.wait(400); is('tells it, then does it', told().at(-1) === false && said().at(-1) === 'Read my notes.', JSON.stringify(p.sent.slice(-3)));
    is('shows their work again', p.sent.length > 0 && p.state().opened); p.a.unlocked(); await p.wait(200); is('only once', said().length === 1);
  },
  async 'unlocked much later'() {
    const p = phone(); p.info.locked = true; p.a.open('name'); await p.wait(700); p.news({ unlock: 'Read my notes.' }); await p.wait(70000); p.info.locked = false; p.a.unlocked(); await p.wait(400);
    is('nothing is done by then', !p.sent.some((m) => m.type === 'send-text'));
  },
  async 'how good the line is'() {
    const p = phone(); p.a.open('button'); await p.wait(700); for (let i = 0; i < 8; i++) { await p.talk('And another thing.'); await p.answers('Yes.', 2500); }
    const way = p.sent.find((m) => m.type === 'client-message' && m.data.t === 'way'); is('tells how much was lost', way?.data.d.lost === 3 && way.data.d.sent === 1500 && way.data.d.delay === 80, JSON.stringify(way));
  },
  async 'goodbye'() { const p = phone(); p.a.open('button'); await p.wait(700); p.news({ bye: true }); await p.wait(1500); is('goes', p.place() === 'gone' && !p.state().opened); await p.wait(3000); is('hangs up', !p.state().up); },
  async 'its voice never comes'() { const p = phone(); p.a.open('button'); await p.wait(700); p.a.leave(); await p.wait(200); p.news({ said: 'A note for you.' }); await p.wait(60000); is('the card does not stay for ever', p.place() === 'gone', p.place()); },
};
const only = process.argv[2];
await Promise.all(Object.entries(tests).filter(([n]) => !only || n.includes(only)).map(async ([name, test]) => { try { await test(); } catch (e) { bad++; console.log(`BROKE  ${name}: ${e.stack.split('\n').slice(0, 3).join(' ')}`); } }));
console.log(`${good} right, ${bad} wrong`);
process.exit(bad ? 1 : 0);
