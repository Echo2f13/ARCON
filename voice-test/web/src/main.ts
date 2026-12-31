import { NeuralOrb } from './neuralOrb';
import { asApp } from './notify';
import { Spoken } from './spoken';
import { OrbParams, resolveOrbState, type HudPhase, type OrbState } from './orbStates';

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const canvas = $<HTMLCanvasElement>('orb');
const button = $<HTMLButtonElement>('talk');
const voice = $<HTMLSelectElement>('voice');
const mute = $<HTMLButtonElement>('mute');
const sound = $<HTMLButtonElement>('sound');
const text = $<HTMLInputElement>('text');
const status = $('status');
const log = $('log');
const speaker = $<HTMLAudioElement>('speaker');

let pc: RTCPeerConnection | null = null;
let mic: MediaStream | null = null;
let room: MediaStream | null = null; // the microphone without the filters that take music for noise, while ARCON listens to a song
let audio: AudioContext | null = null;
let micLevel: AnalyserNode | null = null;
let botLevel: AnalyserNode | null = null;
let ping = 0;
let phase: HudPhase = 'idle';
let wakeAt = -Infinity;
let doneAt = -Infinity;
let errorAt = -Infinity;
let reply: HTMLElement | null = null;
let channel: RTCDataChannel | null = null;
let spoken = localStorage.getItem('arcon-voice') !== 'off';
/** How ARCON listens: to everything, only after its name, or asleep. */
let attention = 'open';
let onServer = false; // or on the PC this window is on
let held = ''; // heard, but maybe not meant for ARCON
const byName = $<HTMLInputElement>('byname');
const onlyMe = $<HTMLInputElement>('onlyme');
const page = new URLSearchParams(location.search);
const delays: number[] = [];

const LABEL: Record<HudPhase, string> = {
  idle: 'Not connected', listening: 'Listening', thinking: 'Thinking', speaking: 'Speaking',
};

function setPhase(next: HudPhase) {
  phase = next;
  const waits = { asleep: 'Asleep. Say "ARCON" to wake it', name: 'Listening for its name' }[attention];
  status.textContent = next !== 'listening' ? LABEL[next] : !hearing() ? 'Ready' : waits ?? LABEL[next];
}

const hearing = () => !!mic && mic.getAudioTracks()[0].enabled;

type Line = { who: string; text: string; at: number };
const KEPT = 'arcon-conversation';
let lines: Line[] = [];
try { lines = JSON.parse(localStorage.getItem(KEPT) ?? '[]'); } catch { /* start with an empty one */ }
let saving = 0;
function save() {
  clearTimeout(saving);
  saving = window.setTimeout(() => localStorage.setItem(KEPT, JSON.stringify(lines.slice(-200))), 300);
}

/** Shows text, with web addresses as links. Never as HTML: some of it comes from the web. */
function fill(body: HTMLElement, content: string) {
  body.replaceChildren(...content.split(/(https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,!?;:])/).map((part, i) => {
    if (i % 2 === 0) return document.createTextNode(part);
    const a = document.createElement('a');
    Object.assign(a, { href: part, textContent: part, target: '_blank', rel: 'noopener noreferrer' });
    return a;
  }));
}

function drawLine(item: Line): HTMLElement {
  $('empty')?.remove();
  const p = document.createElement('p');
  p.className = item.who === 'You' ? 'you' : 'arcon';
  const name = document.createElement('b');
  const when = new Date(item.at);
  const today = when.toDateString() === new Date().toDateString();
  name.textContent = `${item.who}, ${when.toLocaleString([], today ? { hour: 'numeric', minute: '2-digit' } : { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}`;
  const body = document.createElement('span');
  fill(body, item.text);
  p.append(name, body);
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  log.append(p);
  if (atEnd || item.who === 'You') log.scrollTop = log.scrollHeight;
  return body;
}

function line(who: string, content: string): HTMLElement {
  const item = { who, text: content, at: Date.now() };
  lines.push(item);
  save();
  return drawLine(item);
}

function answer(content: string) {
  if (!reply) {
    if (!content.trim()) return;
    reply = line('ARCON', '');
  }
  const item = lines[lines.length - 1];
  item.text = (item.text + content).trimStart();
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  fill(reply, item.text);
  if (atEnd) log.scrollTop = log.scrollHeight;
  save();
}

function fail(message: string) {
  errorAt = performance.now();
  disconnect();
  status.textContent = message;
}

const voiced = new Spoken(answer, () => spoken && !!mic);

function onMessage(raw: string) {
  let m: { label?: string; type?: string; data?: any };
  try { m = JSON.parse(raw); } catch { return; }
  if (m.label !== 'rtvi-ai') return;
  switch (m.type) {
    case 'user-started-speaking':
      voiced.drop();
      if (attention === 'open') wakeAt = performance.now();
      setPhase('listening');
      break;
    case 'user-stopped-speaking': if (attention === 'open') setPhase('thinking'); break;
    case 'user-transcription': if (m.data?.final) held = `${held} ${m.data.text.trim()}`.trim(); break;
    case 'bot-llm-text':
      voiced.write(m.data?.text ?? '');
      break;
    case 'bot-llm-stopped': voiced.ended(); if (!spoken) { doneAt = performance.now(); setPhase('listening'); } break;
    case 'bot-started-speaking': setPhase('speaking'); break;
    case 'bot-stopped-speaking': voiced.flush(); doneAt = performance.now(); setPhase('listening'); break;
    case 'error': errorAt = performance.now(); line('ARCON', m.data?.error ?? 'Something went wrong.'); break;
    case 'server-message':
      if (m.data?.captions) voiced.able = true;
      if (m.data?.words) { voiced.words(m.data.words); break; }
      if (typeof m.data?.meant === 'boolean') {
        // Shown only once it is clear that it was said to ARCON.
        if (m.data.meant) voiced.begin();
        if (m.data.meant && held) { reply = null; line('You', held); setPhase('thinking'); }
        else setPhase('listening');
        if (m.data.stranger) status.textContent = 'Heard a voice I don\'t know';
        held = '';
      }
      if (m.data?.attention) {
        attention = m.data.attention;
        byName.checked = attention === 'name';
        if (phase === 'listening') setPhase('listening');
      }
      if (typeof m.data?.learning === 'number') status.textContent = `Learning your voice: ${Math.round(m.data.learning * 100)}%`;
      if (m.data?.voice) showOnlyMe(m.data.voice);
      if (typeof m.data?.room === 'boolean') void hearRoom(m.data.room);
      if (m.data?.bye) disconnect();
      if (m.data?.said) { line('ARCON', m.data.said); reply = null; }
      if (typeof m.data?.latency === 'number') {
        delays.push(m.data.latency);
        const avg = delays.reduce((a, b) => a + b, 0) / delays.length;
        $('delay').textContent = `Reply delay ${m.data.latency.toFixed(1)} s, average ${avg.toFixed(1)} s`;
      }
  }
}

function meter(stream: MediaStream): AnalyserNode {
  const node = audio!.createAnalyser();
  node.fftSize = 512;
  audio!.createMediaStreamSource(stream).connect(node);
  return node;
}

const samples = new Uint8Array(512);
function level(node: AnalyserNode | null): number {
  if (!node) return 0;
  node.getByteTimeDomainData(samples);
  let sum = 0;
  for (const s of samples) sum += ((s - 128) / 128) ** 2;
  return Math.min(1, Math.sqrt(sum / samples.length) * 5);
}

function send(type: string, data: object) {
  channel?.send(JSON.stringify({ label: 'rtvi-ai', id: crypto.randomUUID(), type, data }));
}

/** Opens the line to ARCON. Without the microphone it is for typing only. */
async function connect(withMic = true) {
  button.disabled = true;
  status.textContent = 'Connecting';
  audio = new AudioContext();
  if (withMic) try {
    mic = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch {
    disconnect();
    status.textContent = 'Microphone blocked. You can still type.';
    return;
  }
  try {
    const input = mic ?? audio.createMediaStreamDestination().stream; // silence when only typing
    if (mic) micLevel = meter(mic);
    const peer = (pc = new RTCPeerConnection());
    peer.addTransceiver(input.getAudioTracks()[0], { direction: 'sendrecv', streams: [input] });
    peer.ontrack = (e) => {
      const stream = e.streams[0] ?? new MediaStream([e.track]);
      speaker.srcObject = stream;
      speaker.play().catch(() => { status.textContent = 'Click anywhere to hear ARCON'; });
      botLevel = meter(stream);
    };
    const dataLine = (channel = peer.createDataChannel('chat', { ordered: true }));
    dataLine.onmessage = (e) => onMessage(e.data);
    const opened = new Promise<void>((done) => { dataLine.onopen = () => done(); });
    peer.onconnectionstatechange = () => {
      if (peer === pc && ['failed', 'closed'].includes(peer.connectionState)) fail('Connection lost');
    };
    await peer.setLocalDescription(await peer.createOffer());
    if (peer.iceGatheringState !== 'complete') {
      await new Promise<void>((done) => {
        peer.onicegatheringstatechange = () => peer.iceGatheringState === 'complete' && done();
        setTimeout(done, 2000);
      });
    }
    const r = await fetch('/api/offer', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sdp: peer.localDescription!.sdp, type: 'offer', request_data: { voice: voice.value, quiet: !spoken || !mic, ...(page.has('test') && { test: 'page' }) } }),
    });
    if (!r.ok) throw new Error(`Server answered ${r.status}`);
    await peer.setRemoteDescription(await r.json());
    await Promise.race([opened, new Promise((_, no) => setTimeout(() => no(new Error('No answer')), 15000))]);
    ping = window.setInterval(() => dataLine.readyState === 'open' && dataLine.send(`ping: ${Date.now()}`), 1000);
    setPhase('listening');
    button.disabled = false;
    button.textContent = mic ? 'End' : 'Talk';
    mute.hidden = !mic;
    if (spoken && !mic) send('client-message', { t: 'quiet', d: false });
    sendAttention();
  } catch (e) {
    if (!pc) return; // ended meanwhile
    console.error(e);
    fail('Could not connect. Is ARCON running?');
  }
}

/** "What song is this?": send the plain sound of the room for a few seconds. */
async function hearRoom(on: boolean) {
  const line = pc?.getSenders().find((s) => s.track?.kind === 'audio');
  const usual = mic?.getAudioTracks()[0];
  if (!line || !usual) return;
  try {
    if (on && !room && usual.enabled) {
      room = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
      await line.replaceTrack(room.getAudioTracks()[0]);
    } else if (!on && room) {
      await line.replaceTrack(usual);
      room.getTracks().forEach((t) => t.stop());
      room = null;
    }
  } catch {
    room = null; // then it listens with the filters
  }
}

function disconnect() {
  clearInterval(ping);
  room?.getTracks().forEach((t) => t.stop());
  room = null;
  const old = pc;
  pc = channel = null;
  old?.close();
  mic?.getTracks().forEach((t) => t.stop());
  void audio?.close();
  mic = audio = micLevel = botLevel = null;
  button.disabled = false;
  button.textContent = 'Talk';
  mute.hidden = true;
  mute.textContent = 'Mute mic';
  mute.ariaPressed = 'false';
  setPhase('idle');
}

button.onclick = () => {
  const talking = !!mic;
  if (pc) disconnect();
  if (!talking) void connect();
};
voice.onchange = () => {
  if (!pc) return;
  const talking = !!mic;
  disconnect();
  void connect(talking);
};
mute.onclick = () => {
  const track = mic?.getAudioTracks()[0];
  if (!track) return;
  track.enabled = !track.enabled;
  if (!track.enabled) void hearRoom(false);
  mute.ariaPressed = String(!track.enabled);
  mute.textContent = track.enabled ? 'Mute mic' : 'Unmute mic';
  if (phase === 'listening') setPhase('listening');
};
function showSound() {
  sound.ariaPressed = String(spoken);
  sound.textContent = spoken ? 'Voice on' : 'Voice off';
}
sound.onclick = () => {
  spoken = !spoken;
  localStorage.setItem('arcon-voice', spoken ? 'on' : 'off');
  showSound();
  if (pc) send('client-message', { t: 'quiet', d: !spoken });
};
showSound();
document.addEventListener('click', () => { if (speaker.srcObject && speaker.paused) void speaker.play().then(() => setPhase(phase)); });

$<HTMLFormElement>('form').onsubmit = async (e) => {
  e.preventDefault();
  const content = text.value.trim();
  if (!content || button.disabled) return;
  text.value = '';
  line('You', content);
  reply = null;
  if (!pc) await connect(false);
  if (!pc) { text.value = content; return; }
  setPhase('thinking');
  send('send-text', { content, options: { run_immediately: true, audio_response: true } });
};

const settings = $<HTMLDialogElement>('settings');
$('more').onclick = () => {
  settings.showModal();
  if (!onServer) void fetch('/api/voices').then((r) => r.json()).then((d: { leads?: string }) => showWhere(d.leads)).catch(console.error);
};
$('clear').onclick = () => {
  lines = [];
  reply = null;
  save();
  log.replaceChildren();
};
$('stop').onclick = async () => {
  try {
    await fetch('/api/stop', { method: 'POST', headers: { 'x-arcon': '1' } });
  } finally {
    disconnect();
    settings.close();
    status.textContent = onServer ? 'ARCON is starting again. That takes about 10 seconds.' : 'ARCON was stopped. Start it again with its icon.';
  }
};
for (const item of lines) drawLine(item);
log.scrollTop = log.scrollHeight;

void fetch('/api/voices').then((r) => r.json()).then((d: { voices: string[]; default: string; attention: string; voice: { known: boolean; only: boolean }; server?: boolean; leads?: string }) => {
  if (d.server) {
    onServer = true;
    $('stop').textContent = 'Restart ARCON'; // the home server starts it again by itself
    $('stop-text').textContent = 'ARCON runs on your home server.';
    void asApp().catch(console.error);
  } else {
    showWhere(d.leads);
  }
  showOnlyMe(d.voice);
  byName.checked = (localStorage.getItem('arcon-attention') ?? d.attention) === 'name';
  const last = localStorage.getItem('arcon-voice-name') ?? d.default;
  for (const v of d.voices) voice.add(new Option(v, v, v === d.default, v === last));
  if (page.has('talk')) void connect(); // opened with ARCON's icon
});
/** On a PC with a home server: which of the two answers. It can change while the window is open. */
function showWhere(leads?: string) {
  if (leads === 'server') $('stop-text').textContent = 'ARCON runs on your home server. This stops only its part on this PC.';
  if (leads === 'pc') $('stop-text').textContent = 'Your home server is not answering, so ARCON runs on this PC.';
}
/** The choice exists only once ARCON has learned the voice. */
function showOnlyMe(voice: { known: boolean; only: boolean }) {
  onlyMe.disabled = !voice.known;
  onlyMe.checked = voice.only;
  $('onlyme-text').textContent = voice.known ? 'Only answer my voice' : 'Only answer my voice (say "learn my voice" first)';
}
onlyMe.onchange = async () => {
  await fetch('/api/only-me', { method: 'POST', headers: { 'x-arcon': '1', 'content-type': 'application/json' }, body: JSON.stringify(onlyMe.checked) });
};
byName.onchange = () => {
  localStorage.setItem('arcon-attention', byName.checked ? 'name' : 'open');
  if (pc) sendAttention();
};
/** A choice made while not connected is sent with the next connection. */
function sendAttention() {
  const chosen = localStorage.getItem('arcon-attention');
  if (chosen) send('client-message', { t: 'attention', d: chosen });
  localStorage.removeItem('arcon-attention');
}
voice.addEventListener('change', () => localStorage.setItem('arcon-voice-name', voice.value));

type Gauges = { cpu: number; ram: number; gpu: number | null; battery: number | null; charging: boolean };
const gauges = $('gauges');
/** The state of the PC, refreshed only while someone can see it. */
async function showGauges() {
  if (document.hidden) return;
  let now: Gauges;
  try {
    now = await (await fetch('/api/pc')).json();
  } catch {
    gauges.hidden = true;
    return;
  }
  const rows: [string, number | null, boolean][] = [
    ['CPU', now.cpu, now.cpu >= 90],
    ['RAM', now.ram, now.ram >= 90],
    ['GPU', now.gpu, now.gpu !== null && now.gpu >= 95],
    [now.charging ? 'Charging' : 'Battery', now.battery, !now.charging && now.battery !== null && now.battery <= 20],
  ];
  gauges.replaceChildren(...rows.filter(([, value]) => value !== null).map(([name, value, high]) => {
    const row = document.createElement('div');
    row.className = high ? 'high' : '';
    row.style.setProperty('--v', `${value}%`);
    const label = document.createElement('dt');
    label.textContent = name;
    const number = document.createElement('dd');
    number.textContent = `${value}%`;
    row.append(label, number, document.createElement('i'));
    return row;
  }));
  gauges.hidden = false;
}
void showGauges();
setInterval(() => void showGauges(), 3000);
document.addEventListener('visibilitychange', () => void showGauges());

const orb = NeuralOrb.create(canvas);
if (!orb) status.textContent = 'This browser cannot draw the orb, but voice still works.';
const params = new OrbParams();
let state: OrbState = 'idle';
let changed = 0;
let last = performance.now();
function draw(now: number) {
  requestAnimationFrame(draw);
  // At full speed and sharpness a 165 Hz screen kept the laptop's Intel graphics at 99%. This takes 15-35%.
  const fps = phase === 'speaking' || phase === 'thinking' ? 60 : 30;
  if (now - last < 1000 / fps - 4) return;
  const px = Math.round(canvas.clientWidth * Math.min(devicePixelRatio, 1.5));
  if (canvas.width !== px) canvas.width = canvas.height = px;
  const next = resolveOrbState({ phase, effort: 'normal', tools: 0, wakeAt, doneAt, errorAt, now });
  if (next !== state) { state = next; changed = now; }
  const dt = (now - last) / 1000;
  last = now;
  orb?.render({
    t: now / 1000, dt, params: params.step(state, dt), stateAge: (now - changed) / 1000,
    amp: phase === 'speaking' ? level(botLevel) : 0, listen: phase === 'listening' ? level(micLevel) : 0,
    sinceWake: (now - wakeAt) / 1000, sinceDone: (now - doneAt) / 1000, accent: '#3aa8ff',
  });
}
requestAnimationFrame(draw);
