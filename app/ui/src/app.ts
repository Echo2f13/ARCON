/**
 * What the orb on the screen shows, and what can be done with it.
 *
 * ARCON tells over its line who is talking, what it answers, and what is on its board (board.py): its tasks with their
 * finished steps, and a question that waits. From that, view() decides what is drawn; web.ts draws it.
 */
import { resolveOrbState, type HudPhase } from '../../../voice-test/web/src/orbStates';
import { Spoken } from '../../../voice-test/web/src/spoken';
import { Line, type Message } from './line';
import { Web, clamp, type Nerve, type View } from './web';

type Settings = { x: number; y: number; size: number; shade: number; games: boolean; named: boolean; key: string; captured: boolean };
declare const app: {
  solid(on: boolean): void; focus(on: boolean): void; away(on: boolean): void; quit(): void; start(): void; dropped(): void;
  settings(changes?: Partial<Settings>): Promise<Settings>; on(what: 'key' | 'opened' | 'moved' | 'leaving', job: (value: any) => void): void;
};
type Task = { id: string; name: string; did: string[]; count: number; now: string; state: 'run' | 'wait' | 'done' | 'failed' | 'stopped'; note: string };
type Shown = Task & { slot: 'r1' | 'l1' | 'r2' | 'l2' | ''; ended: number };
type Button = [string, () => void];
type Caption = { who: 'you' | 'arcon' | 'note'; text: string; from: number; rate: number; until: number; buttons: Button[]; calm: boolean; small: boolean };
type Said = { who: string; text: string; at: number };

const TEST = location.search === '?test';
const $ = (id: string) => document.getElementById(id)!;
const now = () => performance.now();
const web = new Web();
const line = new Line($('speaker') as HTMLAudioElement, hear, () => { phase = 'idle'; retryAt = now() + 1500; }, TEST);

let settings = {} as Settings;
let about: { voices?: string[]; default?: string; attention?: string; voice?: { known: boolean; only: boolean }; leads?: string; app?: number } = {};
let phase: HudPhase = 'idle';
let attention = 'open'; // to everything, only after its name, or asleep
let muted = false;
let talking = false; // the user, right now
let bigUntil = 0; // until when the orb stays large by itself
let thinkingUntil = 0;
let wakeAt = -Infinity, doneAt = -Infinity, errorAt = -Infinity;
let held = ''; // heard, but maybe not meant for ARCON
let asked = ''; // the user's newest request
let fresh = true; // the next words of ARCON begin a new answer
let reply = '';
let cap: Caption | null = null;
let shown = new Map<string, Shown>();
let choices: string[] = []; // the answers to a question that waits
let choicesAt = 0;
let unfoldUntil = 0; // until when the tasks have their names
let listUntil = 0; // and all their finished steps
let ringing = 0;
let ended: { note: string; at: number } | null = null; // the task that was finished last
let mode: '' | 'keys' | 'type' | 'talk' | 'settings' | 'answer' = '';
let touched = false; // the user looked at the long answer, so it stays
let gauges: Record<string, any> = {};

// -- words ---------------------------------------------------------------------------------------------

const count = (text: string) => text.split(/\s+/).filter(Boolean).length;
const short = (text: string, most: number) => (text.length > most ? `${text.slice(0, most).replace(/\s+\S*$/, '')}...` : text);

function caption(who: Caption['who'], text: string, more: Partial<Caption> = {}) {
  cap = { who, text, from: now(), rate: 14, until: now() + 2500 + count(text) * 300, buttons: [], calm: true, small: false, ...more };
}

/** ARCON says something. Aloud, the words come with its voice. */
function says(text: string, more: Partial<Caption> = {}) {
  caption('arcon', text, line.spoken ? { from: phase === 'speaking' ? now() : now() + 4000, rate: 2.9, until: Infinity, ...more } : more);
}

/** Sentences together, as much as can be read at a glance. */
function pieces(text: string): string[] {
  const out = [''];
  for (const sentence of text.split(/(?<=[.!?]["')]?)\s+|\n+/)) {
    if (out[out.length - 1] && (out[out.length - 1] + sentence).length > 130) out.push('');
    out[out.length - 1] += ` ${sentence}`;
  }
  return out.map((p) => p.trim()).filter(Boolean);
}

/** A question of ARCON's waits for one of a few answers. */
const waiting = () => choices.length > 0 && now() - choicesAt < 60000;

let drawn = '';
/** Shows the words of the caption that are due, and its buttons. */
function drawCaption() {
  const box = $('cap');
  if (mode === 'type') return;
  const asks = waiting() && cap?.who === 'arcon';
  if (asks) { cap!.buttons = choices.map((c): Button => [c, () => typed(c)]); cap!.calm = false; }
  if (cap && now() > cap.until && phase !== 'speaking' && !asks) cap = null;
  const hide = !cap || mode === 'talk' || mode === 'settings' || mode === 'answer' || (now() < listUntil && !cap.buttons.length);
  if (hide) {
    if (drawn) { drawn = ''; box.replaceChildren(); }
    return;
  }
  const c = cap!, parts = pieces(c.text);
  let due = web.still ? Infinity : Math.floor((now() - c.from) * c.rate / 1000) + 1;
  let part = 0;
  while (part < parts.length - 1 && due > count(parts[part]) + 1) due -= count(parts[part++]);
  const words = (parts[part] ?? '').split(/\s+/).filter(Boolean).slice(0, Math.max(0, due));
  const key = JSON.stringify([c.who, part, c.buttons.map((b) => b[0])]);
  if (drawn !== key || !box.firstElementChild) {
    drawn = key;
    const p = document.createElement('p');
    box.replaceChildren(p, ...(c.buttons.length ? [buttons(c.buttons, c.calm)] : []));
    box.classList.toggle('small', c.small);
  }
  const p = box.firstElementChild!;
  while (p.childElementCount > words.length) p.lastElementChild!.remove();
  words.forEach((word, i) => {
    let w = p.children[i];
    if (!w) { w = document.createElement('span'); w.className = 'w'; p.append(w); }
    if (w.textContent !== `${word} `) w.textContent = `${word} `;
  });
  if (!words.length && !c.buttons.length) { drawn = ''; box.replaceChildren(); }
}

function buttons(all: Button[], calm: boolean): HTMLElement {
  const row = document.createElement('div');
  row.className = calm ? 'yn calm' : 'yn';
  for (const [name, job] of all) {
    const b = document.createElement('button');
    b.type = 'button'; b.textContent = name; b.onclick = job;
    row.append(b);
  }
  return row;
}

// -- the conversation ----------------------------------------------------------------------------------

let lines: Said[] = [];
try { lines = JSON.parse(localStorage.getItem('arcon-conversation') ?? '[]'); } catch { /* start with an empty one */ }
function keepLines() {
  lines = lines.slice(-200);
  localStorage.setItem('arcon-conversation', JSON.stringify(lines));
}
function note(who: string, text: string) {
  lines.push({ who, text, at: Date.now() });
  keepLines();
  if (mode === 'talk') $('more').querySelector('.talk')!.append(drawLine(lines[lines.length - 1]));
  toEnd();
}
function toEnd() { const log = $('more').querySelector('.talk'); if (log) log.scrollTop = log.scrollHeight; }

/** Text with web addresses as links. Never as HTML: some of it comes from the web. */
function fill(body: HTMLElement, content: string) {
  body.replaceChildren(...content.split(/(https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,!?;:])/).map((part, i) => {
    if (i % 2 === 0) return document.createTextNode(part);
    const a = document.createElement('a');
    Object.assign(a, { href: part, textContent: part, target: '_blank', rel: 'noopener noreferrer' });
    return a;
  }));
}
function drawLine(item: Said): HTMLElement {
  const p = document.createElement('p'), body = document.createElement('span');
  fill(body, item.text);
  if (item.who === 'You') p.className = 'you';
  else {
    const when = new Date(item.at), today = when.toDateString() === new Date().toDateString(), name = document.createElement('b');
    name.textContent = `ARCON, ${when.toLocaleString([], today ? { hour: 'numeric', minute: '2-digit' } : { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}`;
    p.append(name);
  }
  p.append(body);
  return p;
}

// -- what ARCON tells ------------------------------------------------------------------------------------

/** Whether it takes no notice of what is said now, because its name is missing. */
const deaf = () => attention !== 'open' && now() > followUntil;
let followUntil = 0; // after an answer the name is not needed for a moment
let talked = 0; // when the user and ARCON last talked in this call

function you(text: string, again = false) {
  if (again && lines[lines.length - 1]?.who === 'You') { // the whole sentence, after its first half
    lines.pop();
    if (mode === 'talk') $('more').querySelector('.talk')!.lastElementChild?.remove();
  }
  asked = text;
  fresh = true;
  reply = '';
  talked = now();
  choices = [];
  ringing = 0;
  listUntil = 0;
  note('You', text);
  caption('you', text, { until: now() + 45000 });
  phase = 'thinking';
  thinkingUntil = now() + 60000;
}

function answer(text: string) {
  if (fresh) {
    if (!text.trim()) return;
    fresh = false;
    reply = '';
    note('ARCON', '');
    says('');
  }
  reply = (reply + text).trimStart();
  const item = lines[lines.length - 1];
  item.text = reply;
  keepLines();
  if (mode === 'talk') { fill($('more').querySelector('.talk')!.lastElementChild!.lastElementChild as HTMLElement, reply); toEnd(); }
  if (mode === 'answer') fill($('more').querySelector('.text p')!, reply);
  else if (reply.length > 420 && !mode) openAnswer();
  if (cap?.who === 'arcon') {
    cap.text = reply;
    if (!line.spoken) cap.until = now() + 2500 + count(reply) * 300;
  }
}

/** The words as they are heard. The caption then needs no guess of its own. */
const voiced = new Spoken((text) => {
  answer(text);
  if (line.spoken && cap?.who === 'arcon') { cap.rate = 1e6; if (cap.from > now()) cap.from = now(); }
}, () => line.spoken);

function hear({ type, data }: Message) {
  const at = now();
  switch (type) {
    case 'user-started-speaking':
      talking = true;
      if (!deaf()) voiced.drop();
      if (!deaf()) { if (phase !== 'listening' || at > bigUntil) wakeAt = at; phase = 'listening'; if (cap?.who === 'arcon' && !cap.buttons.length) cap = null; }
      break;
    case 'user-stopped-speaking':
      talking = false;
      if (!deaf()) { phase = 'thinking'; thinkingUntil = at + 3000; } // a cough gets no answer
      break;
    case 'user-transcription':
      if (data.final) held = `${held} ${data.text.trim()}`.trim();
      else if (!deaf()) caption('you', data.text.trim(), { until: now() + 6000 }); // the words as they are being heard
      break;
    case 'bot-llm-text': voiced.write(data.text ?? ''); break;
    case 'bot-llm-stopped': voiced.ended(); if (!line.spoken) { doneAt = at; phase = 'listening'; } break;
    case 'bot-started-speaking':
      phase = 'speaking';
      if (cap?.who === 'arcon' && cap.from > at) cap.from = at;
      break;
    case 'bot-stopped-speaking':
      voiced.flush();
      if (fresh && at < thinkingUntil && cap?.who === 'you') { phase = 'thinking'; break; } // that was only "One moment"
      phase = 'listening';
      doneAt = talked = at;
      followUntil = at + 24000;
      if (cap?.who === 'arcon') { cap.rate = 1e6; cap.until = at + (cap.buttons.length ? 15000 : 2600); }
      if (listUntil) listUntil = at + 5000;
      break;
    case 'error': errorAt = at; caption('note', data.error ?? 'Something went wrong.', { small: true }); break;
    case 'server-message': news(data); break;
  }
}

function news(data: any) {
  const at = now();
  if (data.captions) voiced.able = true;
  if (data.words) { voiced.words(data.words); return; }
  if (typeof data.meant === 'boolean') {
    if (data.meant) { voiced.begin(); if (held) you(held, data.again); } else { if (cap?.who === 'you') cap = null; phase = 'listening'; bigUntil = 0; }
    if (data.stranger) caption('note', "I heard a voice I don't know.", { small: true });
    held = '';
  }
  if (data.attention) {
    if (data.attention === 'asleep' && attention !== 'asleep' && !cap?.text.startsWith('Goodbye. Say')) caption('note', 'Asleep. Say "Okay ARCON" to wake me.', { small: true, until: at + 4000 });
    attention = data.attention;
    if (about.app && attention !== 'asleep' && settings.named !== (attention === 'name')) void app.settings({ named: attention === 'name' }).then((s) => { settings = s; });
  }
  if (typeof data.learning === 'number') caption('note', `Learning your voice: ${Math.round(data.learning * 100)}%`, { small: true, until: at + 6000 });
  if (data.voice) about.voice = data.voice;
  if (typeof data.room === 'boolean') void line.hearRoom(data.room);
  if (data.bye) bye();
  if (data.board) onBoard(data.board);
  if (data.show === 'tasks') listUntil = at + 12000;
  if (data.said) {
    note('ARCON', data.said);
    fresh = true;
    talked = at;
    const task = ended && at - ended.at < 60000 ? ended : null, failed = [...shown.values()].find((s) => s.state === 'failed');
    let all: Button[] = [];
    if (data.ring) { ringing = at; all = [['Stop', stopRinging], ['5 more minutes', () => { ringing = 0; typed('Snooze for 5 minutes'); }]]; }
    else if (failed) all = [['Try again', () => { shown.delete(failed.id); typed(`Try this again: ${failed.name}`); }], ['Leave it', () => { shown.delete(failed.id); cap = null; }]];
    else if (task?.note) all = [['Open the note', () => { void api('/api/open-note', { note: task.note }); cap = null; }], ['Thanks', () => { cap = null; }]];
    if (task) ended = null;
    says(data.said, { buttons: all, calm: !data.ring, ...(all.length && !line.spoken && { until: at + 20000 }) });
    if (data.said.length > 420 && !mode && !all.length) openAnswer(data.said);
  }
}

function stopRinging() {
  ringing = 0;
  cap = null;
  bigUntil = 0;
}

function onBoard(board: { tasks: Task[]; ask: string[] }) {
  const at = now(), there = new Set(board.tasks.map((t) => t.id));
  for (const t of board.tasks) {
    const old = shown.get(t.id);
    if (!old && ['done', 'stopped'].includes(t.state)) continue; // it was over before this line was open
    const isNew = !old || old.state !== t.state;
    shown.set(t.id, { ...t, slot: old?.slot ?? '', ended: ['done', 'failed'].includes(t.state) ? old?.ended || at : 0 });
    if (isNew) unfoldUntil = Math.max(unfoldUntil, at + 7000);
    if (isNew && t.state === 'done') ended = { note: t.note, at };
    if (t.state === 'stopped') shown.delete(t.id);
  }
  for (const [id, t] of shown) if (!there.has(id) && !t.ended) shown.delete(id);
  if (board.ask.join() !== choices.join()) {
    choices = board.ask;
    choicesAt = at;
    if (!choices.length && cap?.who === 'arcon') { cap.buttons = []; cap.until = Math.min(cap.until, at + 2600); }
  }
}

const SLOTS = ['r1', 'l1', 'r2', 'l2'] as const;
/** One nerve for each task. A place is kept as long as the task goes on. */
function nerves(): Nerve[] {
  const at = now();
  for (const [id, t] of shown) if (t.ended && at - t.ended > (t.state === 'failed' ? 20000 : 2400)) shown.delete(id);
  const all = [...shown.values()].sort((a, b) => Number(a.state === 'wait') - Number(b.state === 'wait'));
  const used = new Set(all.map((t) => t.slot).filter(Boolean));
  for (const t of all) if (!t.slot) { const free = SLOTS.find((s) => !used.has(s)); if (free) { shown.get(t.id)!.slot = t.slot = free; used.add(free); } }
  const kinds = { run: 'live', wait: 'wait', done: 'done', failed: 'broken', stopped: 'done' } as const;
  const drawn = all.filter((t) => t.slot).map((t): Nerve => ({
    id: t.id, slot: t.slot as Nerve['slot'], name: t.name, count: t.count, steps: t.did, kind: kinds[t.state],
    now: t.state === 'wait' ? 'Waits for its turn' : t.state === 'done' ? 'Done' : t.state === 'failed' ? 'Stopped here' : t.now,
  }));
  // a quick look-up is called what it does: say that once, but whole
  for (const n of drawn) if (n.kind === 'live' && n.now.startsWith(n.name.replace(/\W*$/, ''))) { n.name = n.now; n.now = ''; }
  const more = all.length - drawn.length, last = drawn.find((n) => n.kind === 'wait');
  if (more && last) { last.name = `${more + 1} more tasks`; last.now = 'Wait for their turn'; }
  return drawn;
}

// -- what is on the screen -------------------------------------------------------------------------------

function view(): View {
  const at = now(), tasks = nerves(), working = tasks.length > 0;
  if (phase === 'thinking' && at > thinkingUntil) { phase = 'listening'; bigUntil = 0; if (cap?.who === 'you') cap = null; }
  if (ringing && at - ringing > 60000) ringing = 0;
  const active = phase === 'thinking' || phase === 'speaking' || (talking && !deaf()) || at < bigUntil || !!cap && !(cap.small && cap.who === 'note');
  const look = resolveOrbState({ phase: phase === 'listening' && !active && !mode && !ringing ? 'idle' : phase, effort: 'normal', tools: 0, wakeAt, doneAt, errorAt, now: at });
  if (mode === 'talk' || mode === 'settings' || mode === 'answer') return { look, R: mode === 'answer' ? 0.115 : 0.1, panel: true, nerves: [{ id: 'panel', slot: 'panel', name: '', now: '', count: 0, kind: 'done' }] };
  if (mode === 'type') return { look: look === 'idle' ? 'listen' : look, R: 0.11, nerves: [] };
  if (mode === 'keys') return { look: look === 'idle' ? 'listen' : look, R: 0.1, keys: true, nerves: keyNerves() };
  if (ringing) return { look: at % 2400 < 700 ? 'wake' : 'listen', R: 0.13, ring: true, nerves: [] };
  if (waiting() && cap?.who === 'arcon') {
    const slot = tasks.some((t) => t.slot === 'l1') ? (tasks.some((t) => t.slot === 'l2') ? 'r2' : 'l2') : 'l1';
    return { look, R: 0.115, dim: true, capAt: 'ask', nerves: [...tasks.filter((t) => t.slot !== slot), { id: 'ask', slot, name: short(asked, 34) || 'A question', now: 'Needs your answer', count: 0, kind: 'ask' }] };
  }
  if (at < listUntil && working) return { look, R: 0.105, list: true, nerves: tasks };
  const failed = tasks.find((t) => t.kind === 'broken');
  if (failed && cap?.buttons.length) return { look, R: 0.115, capAt: failed.id, dim: true, nerves: tasks };
  if (active) return { look, R: phase === 'speaking' ? 0.135 : phase === 'listening' ? 0.145 : 0.12, dim: at > unfoldUntil, nerves: tasks };
  if (working) return at < unfoldUntil ? { look: 'normal', R: 0.112, nerves: tasks } : { look: 'normal', R: 0.052, tuck: true, nerves: tasks };
  return { look: attention === 'asleep' ? 'idle' : look, R: 0.044, small: true, nerves: [], alpha: attention === 'asleep' || !line.up ? 0.4 : muted ? 0.6 : 0.88 };
}

// -- by hand -----------------------------------------------------------------------------------------------

const DRAW = {
  type: 'M4 7h16v10H4zM8 14h8M7.5 10.500h.1M12 10.500h.1M16.500 10.500h.1', mic: 'M12 4a2.500 2.500 0 0 1 2.500 2.500v5a2.500 2.500 0 0 1-5 0v-5A2.500 2.500 0 0 1 12 4M6 11a6 6 0 0 0 12 0M12 17v3',
  voice: 'M5 10v4h3l4 4V6L8 10zM16 9a4 4 0 0 1 0 6M18.500 6.500a8 8 0 0 1 0 11', talk: 'M5 5h14v10H11l-4 4v-4H5z', set: 'M5 8h8M17 8h2M5 16h2M11 16h8M15 6v4M9 14v4',
  send: 'M12 19V5M6 11l6-6 6 6', x: 'M6 6l12 12M18 6L6 18',
};
function picture(name: keyof typeof DRAW): SVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS(svg.namespaceURI, 'path') as SVGPathElement;
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  p.setAttribute('d', DRAW[name]); svg.append(p);
  return svg;
}

const KEYS = 5;
function keyNerves(): Nerve[] {
  return Array.from({ length: KEYS }, (_, i): Nerve => {
    const w = -Math.PI + Math.PI * (i + 0.5) / KEYS + (i - 2) * 0.1;
    return { id: `key-${i}`, slot: 'key', name: '', now: '', count: 0, kind: 'done', xy: [Math.cos(w) * web.u * 0.31, Math.sin(w) * web.u * 0.27] };
  });
}

function openKeys() {
  close();
  mode = 'keys';
  const all: [keyof typeof DRAW, string, boolean, () => void][] = [
    ['type', 'Type', false, openType],
    ['mic', muted ? 'Mic is off' : 'Mute mic', muted, () => { muted = !muted; line.mute(muted); caption('note', muted ? 'I hear nothing until you switch the microphone on.' : 'I can hear you again.', { small: true }); openKeys(); }],
    ['voice', line.spoken ? 'Voice off' : 'Voice is off', !line.spoken, () => { line.speak(!line.spoken); openKeys(); }],
    ['talk', 'Conversation', false, () => void openTalk()],
    ['set', 'Settings', false, () => void openSettings()],
  ];
  $('more').replaceChildren(...all.map(([icon, name, on, job], i) => {
    const b = document.createElement('button'), round = document.createElement('i'), text = document.createElement('b');
    b.type = 'button'; b.className = 'key'; b.dataset.key = String(i); b.style.opacity = '0';
    if (icon === 'mic' || icon === 'voice') b.setAttribute('aria-pressed', String(on));
    round.append(picture(icon)); text.textContent = name; b.append(round, text); b.onclick = job;
    return b;
  }));
  if (!cap && phase !== 'speaking' && gauges.cpu !== undefined) {
    const parts = [`processor ${gauges.cpu}%`, `memory ${gauges.ram}%`, gauges.gpu != null && `graphics ${gauges.gpu}%`, gauges.battery != null && `battery ${gauges.battery}%`];
    caption('note', `This PC: ${parts.filter(Boolean).join(', ')}`, { small: true, until: Infinity });
  }
}

function close() {
  if (mode === 'keys' && cap?.who === 'note') cap = null;
  if (mode === 'type') { drawn = ''; $('cap').replaceChildren(); }
  mode = '';
  $('more').replaceChildren();
  app.focus(false);
}

function field(send: (text: string) => void): HTMLFormElement {
  const form = document.createElement('form'), input = document.createElement('input'), go = document.createElement('button');
  form.className = 'field';
  Object.assign(input, { type: 'text', placeholder: 'Type a message', autocomplete: 'off', maxLength: 4000 });
  input.setAttribute('aria-label', 'Message to ARCON'); go.setAttribute('aria-label', 'Send');
  go.append(picture('send'));
  form.append(input, go);
  form.onsubmit = (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    send(text);
  };
  return form;
}

function openType() {
  close();
  mode = 'type';
  cap = null;
  drawn = 'type';
  $('cap').classList.remove('small');
  $('cap').replaceChildren(field((text) => { close(); typed(text); }));
  app.focus(true);
  $('cap').querySelector('input')!.focus();
}

function typed(text: string) {
  you(text);
  if (line.up) return line.say(text);
  void connect(true).then((up) => { if (up) line.say(text); else { cap = null; phase = 'idle'; caption('note', 'ARCON does not answer. Your message was not sent.', { small: true }); } });
}

function panel(title: string, ...inside: HTMLElement[]) {
  const box = document.createElement('section'), head = document.createElement('header'), h = document.createElement('h2'), x = document.createElement('button');
  box.className = 'panel'; h.textContent = title;
  x.type = 'button'; x.className = 'x'; x.setAttribute('aria-label', 'Close'); x.append(picture('x')); x.onclick = close;
  head.append(h, x);
  box.append(head, ...inside);
  $('more').replaceChildren(box);
}

function openAnswer(text = reply) {
  close();
  mode = 'answer';
  touched = false;
  const body = document.createElement('div'), p = document.createElement('p');
  body.className = 'text';
  fill(p, text);
  body.append(p);
  panel(short(asked, 60) || 'ARCON', body);
}

async function openTalk() {
  close();
  mode = 'talk';
  const log = document.createElement('div');
  log.className = 'text talk';
  log.tabIndex = 0;
  const all = () => { log.replaceChildren(...lines.map(drawLine)); if (!lines.length) log.textContent = 'Nothing has been said yet.'; log.scrollTop = log.scrollHeight; };
  panel('Conversation', log, field(typed));
  all();
  app.focus(true);
  $('more').querySelector('input')!.focus();
  const there = await api('/api/conversation'); // also what was said on the phone
  if (there?.lines && log.isConnected) { lines = there.lines; keepLines(); all(); }
}

const chord = (key: string) => key.replace('Control', 'Ctrl').replace('Super', 'Win').split('+').join(' + ');
async function openSettings() {
  close();
  mode = 'settings';
  about = (await whoAnswers()) ?? about;
  if (mode !== 'settings') return;
  const list = document.createElement('div');
  list.className = 'set';
  const row = (name: string, control: HTMLElement) => { const l = document.createElement('label'); l.append(name, control); list.append(l); return control; };
  const tick = (name: string, on: boolean, job: (on: boolean) => void, off = false) => {
    const i = document.createElement('input');
    Object.assign(i, { type: 'checkbox', checked: on, disabled: off, onchange: () => job(i.checked) });
    row(name, i);
  };
  const slide = (name: string, value: number, job: (v: number) => void) => {
    const i = document.createElement('input');
    Object.assign(i, { type: 'range', min: '0', max: '100', oninput: () => job(+i.value) });
    i.value = String(value);
    row(name, i);
  };
  const change = async (c: Partial<Settings>) => { settings = await app.settings(c); use(); };
  const voice = document.createElement('select');
  for (const v of about.voices ?? []) voice.add(new Option(v, v, false, v === voiceName()));
  voice.onchange = () => { localStorage.setItem('arcon-voice-name', voice.value); void connect(true); };
  row('Voice', voice);
  tick('Answer only to its name', settings.named, (on) => { void change({ named: on }); line.tell('named', on); });
  tick(about.voice?.known ? 'Answer only my voice' : 'Answer only my voice (say "learn my voice" first)', !!about.voice?.only, (on) => void api('/api/only-me', on), !about.voice?.known);
  tick('Hide in full-screen games', settings.games, (on) => void change({ games: on }));
  slide('Size', settings.size, (v) => void change({ size: v }));
  slide('Shade behind it', settings.shade, (v) => void change({ shade: v }));
  const key = document.createElement('button');
  key.type = 'button'; key.className = 'chord'; key.textContent = chord(settings.key);
  key.onclick = () => {
    key.textContent = 'Press the keys';
    key.onkeydown = async (e) => {
      e.preventDefault(); e.stopPropagation();
      if (e.key === 'Escape') { key.onkeydown = null; key.textContent = chord(settings.key); return; }
      if (['Control', 'Alt', 'Shift', 'Meta'].includes(e.key)) return;
      const name = /^Key[A-Z]$/.test(e.code) ? e.code[3] : /^Digit\d$/.test(e.code) ? e.code[5] : /^F\d+$/.test(e.code) || e.code === 'Space' ? e.code : '';
      const with_ = [e.ctrlKey && 'Control', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Super'].filter(Boolean);
      if (!name || (!with_.length && !name.startsWith('F'))) { key.textContent = 'With Ctrl or Alt'; return; }
      const wanted = [...with_, name].join('+');
      key.onkeydown = null;
      await change({ key: wanted });
      key.textContent = settings.key === wanted ? chord(wanted) : 'Another program has it';
    };
  };
  row('Key to call it', key);
  tick('Visible in screenshots and recordings', settings.captured, (on) => void change({ captured: on }));
  const end = buttons([
    ['Clear the conversation', async () => { lines = []; keepLines(); await api('/api/forget-conversation', {}); close(); caption('note', 'The conversation is cleared.', { small: true }); }],
    ['Stop ARCON on this PC', async () => { await api('/api/stop', {}); app.quit(); }],
  ], true);
  end.classList.add('plain');
  panel('Settings', list, end);
  app.focus(true);
}

/** The key, or a click on the orb: it listens, also without its name. */
function call() {
  if (ringing) return stopRinging();
  if (mode) return close();
  wakeAt = now();
  bigUntil = now() + 6000;
  followUntil = now() + 24000;
  if (muted) return caption('note', 'The microphone is off. Rest the mouse on me to switch it on.', { small: true });
  if (line.up) { line.tell('wake'); phase = 'listening'; } else { resting = false; void connect(true).then((up) => { if (up) line.tell('wake'); }); }
}

// The window lets every click through, except where something can be clicked.
let solid = false, dwell = 0, leave = 0, drag: { x: number; y: number; moved: boolean } | null = null;
function near(x: number, y: number) { return Math.hypot(x - web.x, y - web.y); }
let mouse: [number, number] = [-1e4, -1e4];
function feel(x: number, y: number, moved = true) {
  mouse = [x, y];
  const at = document.elementFromPoint(x, y)?.closest('button,a,.panel,.field'), onOrb = near(x, y) < Math.max(web.R * 1.05, 24);
  if (at?.closest('.panel') && mode === 'answer') touched = true;
  if (onOrb && !mode && !drag) { if (moved) dwell ||= window.setTimeout(() => { if (!mode && !ringing && !choices.length) openKeys(); }, 350); }
  else { clearTimeout(dwell); dwell = 0; }
  if (mode === 'keys') {
    if (near(x, y) > web.u * 0.31 + 90) leave ||= window.setTimeout(() => { if (mode === 'keys') close(); leave = 0; }, 500);
    else { clearTimeout(leave); leave = 0; }
  }
  const want = !!at || !!drag || (onOrb && (!!mode || web.R > web.u * 0.07)); // the small orb lets a quick click through
  if (want !== solid) app.solid((solid = want));
}
addEventListener('mousemove', (e) => {
  if (drag) {
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) return;
    drag.moved = true;
    web.held = [clamp(e.clientX, 20, web.W - 20), clamp(e.clientY, 20, web.H - 20)];
    return;
  }
  feel(e.clientX, e.clientY);
});
addEventListener('mousedown', (e) => { if (e.button === 0 && near(e.clientX, e.clientY) < Math.max(web.R * 1.05, 24) && !(e.target as Element).closest('button,.panel')) { drag = { x: e.clientX, y: e.clientY, moved: false }; e.preventDefault(); } });
addEventListener('mouseup', async (e) => {
  if (!drag) return;
  const { moved } = drag;
  drag = null;
  if (moved) {
    const [x, y] = web.held!;
    web.held = null;
    web.home = { x: x / web.W, y: y / web.H };
    settings = await app.settings(web.home);
    if (mode === 'keys') close();
    if (x < 30 || y < 30 || x > web.W - 30 || y > web.H - 30) app.dropped();
  } else if (mode === 'keys' && shown.size) { close(); listUntil = now() + 9000; } else if (mode === 'keys') { close(); call(); } else if (shown.size && !mode) listUntil = now() < listUntil ? 0 : now() + 9000;
  else call();
  feel(e.clientX, e.clientY);
});
document.documentElement.addEventListener('mouseleave', () => { if (!drag) feel(-1e4, -1e4); });
addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

// -- the line to ARCON -----------------------------------------------------------------------------------------

async function api(address: string, send?: unknown): Promise<any> {
  try {
    const r = await fetch(address, send === undefined ? {} : { method: 'POST', body: JSON.stringify(send) });
    return r.ok ? await r.json() : null;
  } catch { return null; }
}
async function whoAnswers(): Promise<any> {
  const there = await api('/api/voices');
  if (there && TEST) there.app = 1; // a test always talks to this PC's own ARCON
  return there;
}
const voiceName = () => localStorage.getItem('arcon-voice-name') ?? about.default ?? '';

let joining: Promise<boolean> | null = null;
let retryAt = 0, tries = 0;
let resting = false; // after "bye", with an ARCON that cannot sleep in an open call
let greeted = false, answers = ''; // which of the two answers: the home server, or this PC
let offered = false;
function connect(quiet: boolean): Promise<boolean> {
  return (joining ??= (async () => {
    const asleep = attention === 'asleep';
    const there = await whoAnswers();
    let result = 'down';
    if (there) {
      about = there;
      result = await line.open(voiceName(), quiet || greeted, muted, settings.named);
    }
    if (result === 'down') {
      phase = 'idle';
      retryAt = now() + Math.min(15000, 2000 * 2 ** tries++);
      if (!there && tries === 4 && !offered) {
        offered = true;
        caption('note', 'ARCON is not running on this PC.', { until: now() + 30000, buttons: [['Start ARCON', () => { cap = null; app.start(); }], ['Not now', () => { cap = null; }]] });
      }
      return false;
    }
    tries = 0;
    phase = 'listening';
    talked = 0;
    if (asleep) line.tell('sleep');
    if (!there.app) resting = true; // it would answer whatever it hears, so the line is open only for a talk
    if (answers && about.leads && answers !== about.leads) caption('note', about.leads === 'pc' ? "I can't reach the home server. This PC answers until it is back." : 'The home server is back.', { until: now() + 6000 });
    else if (!answers && about.leads === 'pc') caption('note', "I can't reach the home server. This PC answers until it is back.", { until: now() + 6000 });
    else if (result === 'no mic') caption('note', "I can't use the microphone. You can still type.", { until: now() + 6000 });
    answers = about.leads ?? '';
    greeted = true;
    return true;
  })().finally(() => { joining = null; }));
}

function bye() {
  if (about.app) { attention = 'asleep'; void connect(true); } else { resting = true; line.close(); phase = 'idle'; }
  caption('note', about.app ? 'Goodbye. Say "Okay ARCON" when you need me.' : 'Goodbye. Click me or press the key when you need me.', { small: true });
}

const RENEW = 5 * 60000;
/** Keeps the line open, and renews it after a talk: ARCON learns from a call only once it has ended. */
async function keepLine() {
  const at = now(), idle = !joining && phase !== 'thinking' && phase !== 'speaking' && !talking && !mode && !ringing && !choices.length;
  if (!line.up) { if (!joining && !resting && at > retryAt) { about = (await whoAnswers()) ?? about; if (!about.app && about.voices) resting = true; else void connect(false); } return; }
  if (idle && !about.app && at - Math.max(talked, wakeAt) > 180000) { line.close(); phase = 'idle'; return; }
  if (idle && about.app && talked && at - talked > RENEW) return void connect(true);
  if (idle && at - Math.max(talked, 0) > 20000 && answers === 'pc' && (await whoAnswers())?.leads === 'server') void connect(true);
}

/** The PC's numbers, and whether a game or a film fills the screen. */
async function look() {
  const g = await api('/api/pc');
  if (!g) return;
  gauges = g;
  const quiet = !cap && !mode && !ringing && phase !== 'speaking' && phase !== 'thinking';
  app.away((g.full === 'game' && settings.games) || (g.full === 'film' && quiet));
}

// -- go ----------------------------------------------------------------------------------------------------------

function use() {
  web.size = 0.7 + 0.6 * settings.size / 100;
  web.shade = settings.shade / 100;
  web.home = { x: settings.x, y: settings.y };
}

let last = now();
function frame(ms: number) {
  requestAnimationFrame(frame);
  const v = view(), fps = v.small || (v.tuck && web.R < web.u * 0.06) ? web.fine.slow : web.fine.fps; // a 240 Hz screen would keep the graphics chip busy for nothing
  if (ms - last < 1000 / fps - 2) return;
  const dt = clamp((ms - last) / 1000, 0, 0.1);
  last = ms;
  web.draw(ms, dt, v, line.user, line.arcon);
}

void (async () => {
  settings = await app.settings();
  use();
  web.fit();
  addEventListener('resize', () => web.fit());
  app.on('key', call);
  app.on('opened', () => { resting = false; bigUntil = now() + 3000; wakeAt = now(); });
  app.on('leaving', () => { resting = true; line.close(); });
  app.on('moved', (s: Settings) => { settings = s; use(); web.fit(); });
  setInterval(() => {
    drawCaption();
    feel(...mouse, false); // buttons also come and go under a mouse that rests
    if (mode === 'answer' && !touched && phase === 'listening' && now() - doneAt > 25000) close();
  }, 60);
  setInterval(() => void keepLine(), 1000);
  setInterval(() => void look(), 3000);
  void look();
  requestAnimationFrame(frame);
  if (TEST) (window as any).arcon = { hear, view, web, state: () => ({ phase, mode, cap, shown: [...shown.values()], choices, solid, attention, up: line.up, answers }), connect, line, typed, close, openKeys, openType, openTalk, openSettings, openAnswer, call, feel, pause: () => { resting = true; } };
})();
