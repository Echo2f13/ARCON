/**
 * ARCON on the phone. Held power button or "Hey ARCON": it comes over whatever is on the screen, listens and answers.
 * While it works, it is only a small ring round the camera, and the screen is the user's again.
 *
 * scene() decides what is shown, gather.ts draws it, and native.ts asks the phone for the rest.
 */
import { resolveOrbState, type HudPhase, type OrbState } from '../../../voice-test/web/src/orbStates';
import { Spoken } from '../../../voice-test/web/src/spoken';
import { Line, type Message } from '../../../app/ui/src/line';
import { Ears } from './ears';
import { Gather, clamp, type Arc, type Scene } from './gather';
import { info, native, type Info, type Place } from './native';

type Task = { id: string; name: string; did: string[]; count: number; now: string; state: 'run' | 'wait' | 'done' | 'failed' | 'stopped'; note: string };
type Shown = Task & { ended: number };
type Button = [string, () => void];
type Caption = { who: 'you' | 'arcon' | 'note'; text: string; from: number; rate: number; until: number; buttons: Button[]; calm: boolean; alone: boolean };
type Said = { who: string; text: string; at: number };
type Show = Scene & { place: Place; soft: '' | 'half' | 'full'; card: '' | 'words' | 'list' };

const TEST = location.search === '?test';
const $ = (id: string) => document.getElementById(id)!;
const now = () => performance.now();
const speaker = $('speaker') as HTMLAudioElement;
const web = new Gather($('light') as HTMLCanvasElement);
const ears: Ears = new Ears(() => line.arcon);
const line: Line = new Line(speaker, hear, () => { phase = 'idle'; talking = false; retryAt = now() + 1500; if (cap?.who === 'arcon') cap.until = now() + 4000; }, TEST, () => ears.track());
line.device = 'phone';
line.clear = () => ears.clear;

// ARCON believes only its own page: this header says so.
const plainFetch = window.fetch.bind(window);
window.fetch = (to, how = {}) => plainFetch(to, { ...how, headers: { 'x-arcon': '1', 'content-type': 'application/json', ...how.headers } });

let phone: Info = info();
let about: { voices?: string[]; default?: string; voice?: { known: boolean; only: boolean } } = kept('arcon-about', {});
let phase: HudPhase = 'idle';
let opened = false; // the user called: it is over everything, and it listens
let stayUntil = 0;
let calledAt = 0, spokeAt = 0; // when the user called, and last said something to ARCON
let talking = false; // the user, right now
let thinkingUntil = 0;
let wakeAt = -Infinity, doneAt = -Infinity, errorAt = -Infinity;
let held = ''; // heard, but maybe not meant for ARCON
let asked = ''; // the user's newest request
let fresh = true; // the next words of ARCON begin a new answer
let reply = '';
let cap: Caption | null = null;
const shown = new Map<string, Shown>();
let choices: string[] = []; // the answers to a question that waits
let choicesAt = 0;
let listUntil = 0; // until when all tasks are listed
let chip = '', chipUntil = 0;
let ringing = 0;
let ended: { note: string; at: number } | null = null; // the task that was finished last
let mode: '' | 'keys' | 'type' | 'talk' | 'settings' | 'answer' = '';
let away = false; // home does not answer
let leavingUntil = 0; // ARCON itself opens something: its window goes, and it speaks on
let forLater = '', forLaterAt = 0; // what they asked for on the lock screen, and what comes once they have unlocked the phone
let lastBoard: { tasks: Task[]; ask: string[] } | null = null;

function kept<T>(name: string, otherwise: T): T {
  try { return JSON.parse(localStorage.getItem(name) ?? '') ?? otherwise; } catch { return otherwise; }
}

// -- words ---------------------------------------------------------------------------------------------

const count = (text: string) => text.split(/\s+/).filter(Boolean).length;
const short = (text: string, most: number) => (text.length > most ? `${text.slice(0, most).replace(/\s+\S*$/, '')}...` : text);

function caption(who: Caption['who'], text: string, more: Partial<Caption> = {}) {
  cap = { who, text, from: now(), rate: 14, until: now() + 2500 + count(text) * 300, buttons: [], calm: true, alone: false, ...more };
}

const aloud = () => line.spoken && !speaker.muted;
/** When its voice must be through with a text, even if nobody tells that it is. */
const atMost = (text: string) => now() + 20000 + count(text) * 700;

/** ARCON says something. Aloud, the words come with its voice. */
function says(text: string, more: Partial<Caption> = {}) {
  caption('arcon', text, aloud() ? { from: phase === 'speaking' ? now() : now() + 4000, rate: 2.9, until: atMost(text), ...more } : more);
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
/** Builds what is written on the screen, but only if it is something else than before. */
function put(key: string, build: () => HTMLElement[]) {
  if (drawn === key) return;
  drawn = key;
  $('ui').replaceChildren(...build());
}

/** The words of the caption that are due, above the orb. */
function drawWords(c: Caption) {
  const parts = pieces(c.text);
  let due = web.still ? Infinity : Math.floor((now() - c.from) * c.rate / 1000) + 1, part = 0;
  while (part < parts.length - 1 && due > count(parts[part]) + 1) due -= count(parts[part++]);
  const words = (parts[part] ?? '').split(/\s+/).filter(Boolean).slice(0, Math.max(0, due));
  put(JSON.stringify(['say', c.who, part, c.buttons.map((b) => b[0])]), () => {
    const box = element('div', c.who === 'note' ? 'say small' : 'say');
    box.append(element('p'), ...(c.buttons.length ? [buttons(c.buttons, c.calm)] : []));
    return [box];
  });
  const p = $('ui').querySelector('p')!;
  while (p.childElementCount > words.length) p.lastElementChild!.remove();
  words.forEach((word, i) => {
    const w = p.children[i] ?? p.appendChild(element('span', 'w'));
    if (w.textContent !== `${word} `) w.textContent = `${word} `;
  });
}

function element<K extends keyof HTMLElementTagNameMap>(tag: K, name = '', text = ''): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (name) e.className = name;
  if (text) e.textContent = text;
  return e;
}

function buttons(all: Button[], calm: boolean): HTMLElement {
  const row = element('div', calm ? 'yn calm' : 'yn');
  for (const [name, job] of all) {
    const b = element('button', '', name);
    b.type = 'button'; b.onclick = job;
    row.append(b);
  }
  return row;
}

// -- the conversation ----------------------------------------------------------------------------------

let lines: Said[] = kept('arcon-conversation', []);
function keepLines() {
  lines = lines.slice(-200);
  localStorage.setItem('arcon-conversation', JSON.stringify(lines));
}
function note(who: string, text: string) {
  lines.push({ who, text, at: Date.now() });
  keepLines();
  if (mode === 'talk') { log()!.append(drawLine(lines[lines.length - 1])); toEnd(); }
}
const log = () => $('ui').querySelector<HTMLElement>('.talk');
function toEnd() { const l = log(); if (l) l.scrollTop = l.scrollHeight; }

/** Text with web addresses as links. Never as HTML: some of it comes from the web. */
function fill(body: HTMLElement, content: string) {
  body.replaceChildren(...content.split(/(https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,!?;:])/).map((part, i) => {
    if (i % 2 === 0) return document.createTextNode(part);
    const a = element('a', '', part);
    a.href = part;
    a.onclick = (e) => { e.preventDefault(); native.openLink(part); };
    return a;
  }));
}
function drawLine(item: Said): HTMLElement {
  const p = element('p', item.who === 'You' ? 'you' : ''), body = element('span');
  fill(body, item.text);
  if (item.who !== 'You') {
    const when = new Date(item.at), today = when.toDateString() === new Date().toDateString();
    p.append(element('b', '', `ARCON, ${when.toLocaleString([], today ? { hour: 'numeric', minute: '2-digit' } : { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}`));
  }
  p.append(body);
  return p;
}

// -- what ARCON tells ------------------------------------------------------------------------------------

function you(text: string, again = false) {
  if (again && lines[lines.length - 1]?.who === 'You') { // the whole sentence, after its first half
    lines.pop();
    if (mode === 'talk') log()!.lastElementChild?.remove();
  }
  asked = text;
  fresh = true;
  reply = '';
  spokeAt = now();
  choices = [];
  ringing = 0;
  listUntil = 0;
  speaker.muted = false;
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
    if (!opened) { phone = info(); speaker.muted = phone.silent; }
    says('', { alone: !opened });
  }
  reply = (reply + text).trimStart();
  lines[lines.length - 1].text = reply;
  keepLines();
  if (mode === 'talk') { fill(log()!.lastElementChild!.lastElementChild as HTMLElement, reply); toEnd(); }
  if (mode === 'answer') fill($('ui').querySelector('.text p')!, reply);
  else if (reply.length > 420 && !mode && opened) openAnswer();
  if (cap?.who === 'arcon') {
    cap.text = reply;
    cap.until = aloud() ? atMost(reply) : now() + 2500 + count(reply) * 300;
  }
}

/** The words as they are heard. The caption then needs no guess of its own. */
const voiced = new Spoken((text) => {
  answer(text);
  if (aloud() && cap?.who === 'arcon') { cap.rate = 1e6; if (cap.from > now()) cap.from = now(); }
}, () => aloud());

function hear({ type, data }: Message) {
  const at = now();
  switch (type) {
    case 'user-started-speaking':
      talking = true;
      voiced.drop();
      if (phase !== 'listening') wakeAt = at;
      phase = 'listening';
      if (cap?.who === 'arcon' && !cap.buttons.length) cap = null;
      break;
    case 'user-stopped-speaking': talking = false; phase = 'thinking'; thinkingUntil = at + 3000; break; // a cough gets no answer
    case 'user-transcription':
      if (data.final) held = `${held} ${data.text.trim()}`.trim();
      else caption('you', data.text.trim(), { until: now() + 6000 }); // the words as they are being heard
      break;
    case 'bot-llm-text': voiced.write(data.text ?? ''); break;
    case 'bot-llm-stopped':
      voiced.ended();
      if (!aloud()) { doneAt = at; phase = 'listening'; }
      if (!fresh && !opened && (phone.silent || !phone.over)) native.notify(reply);
      break;
    case 'bot-started-speaking':
      if (speaker.muted) break;
      phase = 'speaking';
      if (cap?.who === 'arcon' && cap.from > at) cap.from = at;
      break;
    case 'bot-stopped-speaking':
      voiced.flush();
      if (fresh && at < thinkingUntil && cap?.who === 'you') { phase = 'thinking'; break; } // that was only "One moment"
      if (phase === 'speaking') doneAt = at;
      phase = 'listening';
      stayUntil = at + (shown.size ? 3000 : 7000);
      if (cap?.who === 'arcon') { cap.rate = 1e6; cap.until = at + (cap.buttons.length ? 15000 : 2600); }
      if (listUntil) listUntil = at + 5000;
      break;
    case 'error': errorAt = at; caption('note', data.error ?? 'Something went wrong.'); break;
    case 'server-message': news(data); break;
  }
}

function news(data: any) {
  const at = now();
  if (data.captions) voiced.able = true;
  if (data.words) { voiced.words(data.words); return; }
  if (typeof data.meant === 'boolean') {
    if (data.meant) { voiced.begin(); if (held) you(held, data.again); } else { if (cap?.who === 'you') cap = null; phase = 'listening'; }
    if (data.stranger) caption('note', "I heard a voice I don't know.");
    held = '';
  }
  if (typeof data.learning === 'number') { caption('note', `Learning your voice: ${Math.round(data.learning * 100)}%`, { until: at + 6000 }); stayUntil = at + 8000; }
  if (data.voice) about.voice = data.voice;
  if (typeof data.room === 'boolean') void line.hearRoom(data.room);
  if (typeof data.clear === 'boolean') { ears.plain = data.clear; localStorage.setItem('arcon-ears', data.clear ? 'clear' : 'cleaned'); }
  if (data.bye) leave();
  if (typeof data.unlock === 'string') { forLater = data.unlock; forLaterAt = at; stayUntil = at + 15000; native.unlock(); }
  if (data.board) { lastBoard = data.board; if (!phone.locked) onBoard(data.board); } // what they work on is not for the lock screen
  if (data.show === 'tasks') listUntil = at + 12000;
  if (data.said) said(data.said, !!data.ring);
}

/** Something ARCON says by itself: a reminder, or that a task is done. */
function said(text: string, ring: boolean) {
  const at = now(), task = ended && at - ended.at < 60000 ? ended : null, failed = [...shown.values()].find((s) => s.state === 'failed');
  phone = info();
  note('ARCON', text);
  fresh = true;
  listUntil = 0; // what it says or asks is more important than an open list
  const silent = phone.silent && !opened;
  speaker.muted = silent;
  if (silent || (!phone.over && !opened)) native.notify(text);
  let all: Button[] = [];
  const later = () => { cap = null; };
  if (ring) { ringing = at; all = [['Stop', stopRinging], ['5 more minutes', () => { ringing = 0; typed('Snooze for 5 minutes'); }]]; }
  else if (failed) all = [['Try again', () => { shown.delete(failed.id); typed(`Try this again: ${failed.name}`); }], ['Leave it', () => { shown.delete(failed.id); cap = null; }]];
  else if (task?.note) all = [['Show it', () => { cap = null; openAnswer(text, task.note); }], ['Later', later]];
  else if (text.length > 220) all = [['Show it', () => { cap = null; openAnswer(text); }], ['Later', later]];
  if (task) ended = null;
  says(text, { alone: true, buttons: all, calm: !ring, ...(all.length && (!line.spoken || silent) && { until: at + 20000 }) });
}

function stopRinging() {
  ringing = 0;
  cap = null;
  speaker.muted = true;
}

function onBoard(board: { tasks: Task[]; ask: string[] }) {
  const at = now(), there = new Set(board.tasks.map((t) => t.id));
  for (const t of board.tasks) {
    const old = shown.get(t.id);
    if (!old && ['done', 'stopped'].includes(t.state)) continue; // it was over before this line was open
    if (t.state === 'run' && t.now && t.now !== old?.now) { chip = t.now; chipUntil = at + 5000; }
    if (t.state === 'done' && old?.state !== 'done') ended = { note: t.note, at };
    shown.set(t.id, { ...t, ended: ['done', 'failed'].includes(t.state) ? old?.ended || at : 0 });
    if (t.state === 'stopped') shown.delete(t.id);
  }
  for (const [id, t] of shown) if (!there.has(id) && !t.ended) shown.delete(id);
  if (board.ask.join() !== choices.join()) {
    choices = board.ask;
    choicesAt = at;
    if (!choices.length && cap?.who === 'arcon') { cap.buttons = []; cap.until = Math.min(cap.until, at + 2600); }
    if (choices.length && !opened) void ears.open(); // yes and no can also be said
  }
}

// -- what is on the screen -------------------------------------------------------------------------------

const KINDS = { run: 'live', wait: 'wait', done: 'done', failed: 'broken', stopped: 'done' } as const;
function arcs(): Arc[] {
  const all = [...shown.values()].map((t): Arc => ({ count: t.count, kind: KINDS[t.state] }));
  if (waiting()) { const i = all.findIndex((a) => a.kind === 'live'); if (i < 0) all.push({ count: 0, kind: 'ask' }); else all[i].kind = 'ask'; }
  return all.slice(0, 6);
}

function scene(): Show {
  const at = now(), list = arcs(), words = !!cap && (cap.who !== 'you' || opened);
  let look: OrbState = resolveOrbState({ phase, effort: 'normal', tools: 0, wakeAt, doneAt, errorAt, now: at });
  const awake: OrbState = look === 'idle' ? 'listen' : look;
  const s: Show = { look: awake, at: 'low', arcs: list, place: 'big', soft: 'half', card: '' };
  if (mode === 'talk' || mode === 'settings' || mode === 'answer') return { ...s, at: 'sheet', arcs: [], soft: 'full' };
  if (mode === 'type') return { ...s, at: 'mid' };
  if (mode === 'keys') return s;
  if (ringing) return { ...s, look: at % 2400 < 700 ? 'wake' : 'listen', pulse: true };
  if (opened) return away ? { ...s, look: 'idle', alpha: 0.6 } : s;
  // the user has the screen
  const busy = list.length > 0 || phase === 'thinking' || phase === 'speaking' || waiting();
  const card = at < listUntil && shown.size ? 'list' : words && (cap!.alone || waiting()) ? 'words' : '';
  if (!busy && !card) return { ...s, look: 'idle', at: 'off', arcs: [], place: 'gone', soft: '' };
  look = phase === 'thinking' || phase === 'speaking' || waiting() ? awake : 'normal';
  return { ...s, look, at: 'cam', place: phone.over ? (card ? 'card' : 'ring') : 'gone', soft: '', card };
}

function draw(s: Show) {
  if (waiting() && cap?.who === 'arcon') { cap.buttons = choices.map((c): Button => [c, () => typed(c)]); cap.calm = false; }
  if (cap && now() > cap.until && phase !== 'speaking' && !waiting()) cap = null;
  $('chip').hidden = !(s.at === 'cam' && !s.card && now() < chipUntil && !opened && !mode);
  if ($('chip').textContent !== chip) $('chip').textContent = chip;
  if (mode) return; // that is built by hand
  if (s.card === 'list') {
    const all = [...shown.values()];
    put(JSON.stringify(['list', all.map((t) => [t.name, t.now, t.state])]), () => {
      const card = element('div', 'card'), list = element('div', 'list');
      for (const t of all) {
        const row = element('div');
        row.append(element('b', '', t.name), element('span', '', t.state === 'wait' ? 'Waits for its turn' : t.state === 'done' ? 'Done' : t.state === 'failed' ? 'It stopped here' : t.now));
        list.append(row);
      }
      card.append(list, buttons([['Open conversation', () => void openTalk()], ['Close', () => { listUntil = 0; }]], true));
      return [card];
    });
  } else if (s.card === 'words' && cap) {
    const c = cap;
    put(JSON.stringify(['card', short(c.text, 220), c.buttons.map((b) => b[0])]), () => {
      const card = element('div', 'card');
      card.append(element('p', '', short(c.text, 220)), ...(c.buttons.length ? [buttons(c.buttons, c.calm)] : []));
      return [card];
    });
  } else if (s.at === 'low' && away && opened) {
    const no = !phone.vpn;
    put(`away${no}`, () => {
      const box = element('div', 'say small');
      box.append(element('p', '', no ? "Tailscale is off on this phone, so I can't reach home." : "I can't reach home right now. I'll keep trying."),
        buttons([no ? ['Open Tailscale', () => native.ask('tailscale')] : ['Try now', () => { retryAt = 0; }], ['Close', () => leave()]], true));
      return [box];
    });
  } else if (s.at === 'low' && cap) drawWords(cap);
  else put('', () => []);
}

let placed = '', wanted: Place = 'gone', wantedAt = 0, soft = '';
/** Moves the page to where it belongs. Leaving the whole screen waits until the orb has got to its place. */
function settle(s: Show) {
  const at = now();
  if (s.soft !== soft) { soft = s.soft; $('veil').className = soft; native.blur(soft === 'full' ? 34 : soft ? 22 : 0); }
  if (s.place !== wanted) { wanted = s.place; wantedAt = at; }
  if (placed.startsWith('big') && wanted !== 'big' && at - wantedAt < 650) return;
  let w = 0, h = 0;
  if (wanted === 'ring') {
    const c = $('chip');
    w = c.hidden ? 100 : Math.min(screen.width, Math.max(100, c.scrollWidth + 24)); h = web.cam.y + web.ring + (c.hidden ? 14 : 48);
    if (!c.hidden && !placed.startsWith('ring')) w = Math.min(screen.width, 300);
  } else if (wanted === 'card') {
    const c = $('ui').querySelector<HTMLElement>('.card');
    h = c && placed.startsWith('card') && innerWidth > 300 ? Math.ceil(c.offsetTop + c.offsetHeight + 10) : 460;
  }
  const next = `${wanted} ${Math.round(w)} ${Math.round(h)}`;
  if (next === placed) return;
  placed = next;
  native.place(wanted, Math.round(w), Math.round(h));
}

// -- by hand -----------------------------------------------------------------------------------------------

const DRAW = {
  type: 'M4 7h16v10H4zM8 14h8M7.5 10.5h.1M12 10.5h.1M16.5 10.5h.1', voice: 'M5 10v4h3l4 4V6L8 10zM16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11',
  talk: 'M5 5h14v10H11l-4 4v-4H5z', set: 'M5 8h8M17 8h2M5 16h2M11 16h8M15 6v4M9 14v4', send: 'M12 19V5M6 11l6-6 6 6', x: 'M6 6l12 12M18 6L6 18',
};
function picture(name: keyof typeof DRAW): SVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  p.setAttribute('d', DRAW[name]); svg.append(p);
  return svg;
}

function openKeys() {
  if (info().locked) return native.unlock(); // the talk, the settings and the keys are only for the user
  close();
  mode = 'keys';
  native.tick();
  const all: [keyof typeof DRAW, string, boolean, () => void][] = [
    ['type', 'Type', false, openType], ['voice', line.spoken ? 'Voice off' : 'Voice is off', !line.spoken, () => { line.speak(!line.spoken); openKeys(); }],
    ['talk', 'Conversation', false, () => void openTalk()], ['set', 'Settings', false, () => void openSettings()],
  ];
  const row = element('div', 'keys in');
  for (const [icon, name, on, job] of all) {
    const b = element('button', 'key'), round = element('i');
    b.type = 'button'; b.onclick = job;
    if (icon === 'voice') b.setAttribute('aria-pressed', String(on));
    round.append(picture(icon)); b.append(round, element('b', '', name));
    row.append(b);
  }
  put(`keys${line.spoken}`, () => [row]);
}

function close() {
  if (lesson) { lesson = null; native.learn(false); }
  mode = '';
  put('', () => []);
  stayUntil = Math.max(stayUntil, now() + 4000);
}

function field(send: (text: string) => void): HTMLFormElement {
  const form = element('form', 'field'), input = element('input'), go = element('button');
  Object.assign(input, { type: 'text', placeholder: 'Type a message', autocomplete: 'off', maxLength: 4000, enterKeyHint: 'send' });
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
  ears.close(); // whoever types does not want to talk
  const box = element('div', 'typing in');
  box.append(field((text) => { close(); opened = true; typed(text); }));
  put('type', () => [box]);
  box.querySelector('input')!.focus();
}

function typed(text: string) {
  you(text);
  if (line.up) return line.say(text);
  void connect().then((up) => { if (up) line.say(text); });
}

function sheet(title: string, ...inside: HTMLElement[]) {
  const box = element('section', 'sheet in'), head = element('header'), x = element('button', 'x');
  x.type = 'button'; x.setAttribute('aria-label', 'Close'); x.append(picture('x')); x.onclick = close;
  head.append(element('h2', '', title), x);
  box.append(head, ...inside);
  put(`sheet ${mode} ${now()}`, () => [box]);
}

/** A long answer, to read. */
function openAnswer(text = reply, page = '') {
  close();
  mode = 'answer';
  const body = element('div', 'text'), p = element('p');
  fill(p, text);
  body.append(p);
  sheet(short(asked, 60) || 'ARCON', body, ...(page ? [buttons([['Open the note', () => native.openLink(`obsidian://open?file=${encodeURIComponent(page)}`)]], true)] : []));
}

async function openTalk() {
  close();
  mode = 'talk';
  listUntil = 0;
  const all = element('div', 'text talk');
  const fillAll = () => { all.replaceChildren(...lines.map(drawLine)); if (!lines.length) all.textContent = 'Nothing has been said yet.'; all.scrollTop = all.scrollHeight; };
  sheet('Conversation', all, field(typed));
  fillAll();
  const there = await api('/api/conversation'); // also what was said on the PC
  if (there?.lines && all.isConnected) { lines = there.lines; keepLines(); fillAll(); }
}

async function openSettings() {
  close();
  mode = 'settings';
  phone = info();
  const list = element('div', 'set'), first = !phone.mic;
  const row = (name: string, why: string, control: HTMLElement, tag: 'label' | 'div' = 'label') => {
    const l = element(tag, tag === 'div' ? 'row' : ''), text = element('span', '', name);
    if (why) text.append(element('small', '', why));
    l.append(text, control); list.append(l);
  };
  const tick = (name: string, why: string, on: boolean, job: (on: boolean) => void, off = false) => {
    const i = element('input');
    Object.assign(i, { type: 'checkbox', checked: on, disabled: off, onchange: () => job(i.checked) });
    row(name, why, i);
  };
  const need = (ok: boolean, what: string, name: string, why: string, button: string) => {
    if (ok) return;
    const b = element('button', '', button);
    b.type = 'button'; b.onclick = () => native.ask(what);
    row(name, why, b, 'div');
  };
  need(phone.mic, 'mic', 'Microphone', 'To hear you', 'Allow');
  need(phone.assistant, 'assistant', 'Digital assistant', 'To come when you hold the power button', 'Choose');
  need(phone.over, 'over', 'Show over other apps', 'For the ring round the camera while I work', 'Open');
  need(phone.notes, 'notes', 'Notifications', 'For when the phone is silent', 'Allow');
  need(phone.battery, 'battery', 'Battery', 'So the phone does not stop me', 'Allow');
  if (phone.xiaomi && !phone.popup) need(false, 'xiaomi', 'More permissions', 'Allow pop-up windows in the background and the lock screen', 'Open');
  tick('Answer to "Hey ARCON"', phone.mic ? 'The phone listens for its name all the time. Nothing leaves it before that.' : 'Allow the microphone first', phone.name, (on) => native.byName(on), !phone.mic);
  if (phone.xiaomi && !phone.starts) need(false, 'starts', 'Start by itself', 'So "Hey ARCON" still works after a restart. Find ARCON in the list', 'Open');
  if (phone.mic && phone.name) {
    const b = element('button', '', phone.learned ? 'Again' : 'Start');
    b.type = 'button'; b.onclick = learnName;
    row('Learn how I say "Hey ARCON"', phone.learned ? 'Learned. Do it again if the phone misses you' : 'You say it six times. The sound is not kept', b, 'div');
  }
  if (!first) {
    need(phone.notices, 'notices', 'See what plays and what came in', 'For "what song is this" and "read my messages". It looks only when you ask', 'Open');
    need(phone.contacts, 'contacts', 'Contacts', 'To call and write to people by name', 'Allow');
    need(phone.light, 'light', 'Change system settings', 'For the brightness and auto-rotate', 'Open');
    need(phone.quiet, 'quiet', 'Do not disturb', 'To make the phone silent', 'Open');
    need(phone.hands, 'hands', 'Switch and press things for you', 'Location, mobile data, dark mode, closing apps, "go back". Under Downloaded apps, choose ARCON', 'Open');
    const voice = element('select');
    for (const v of about.voices ?? []) voice.add(new Option(v, v, false, v === voiceName()));
    voice.onchange = () => { localStorage.setItem('arcon-voice-name', voice.value); line.close(); if (opened) void connect(); };
    row('Voice', '', voice);
    tick('Answer only my voice', about.voice?.known ? '' : 'Say "learn my voice" first', !!about.voice?.only, (on) => { if (about.voice) about.voice.only = on; void api('/api/only-me', on); }, !about.voice?.known);
  }
  const clear = buttons([['Clear the conversation', async () => { lines = []; keepLines(); await api('/api/forget-conversation', {}); close(); caption('note', 'The conversation is cleared.'); }]], true);
  clear.classList.add('plain');
  sheet(first ? 'Set up ARCON on this phone' : 'Settings', list, ...(first ? [] : [clear]));
}

// -- how they say its name -----------------------------------------------------------------------------------

/** The page of learning, while it is open. */
let lesson: { title: HTMLElement; more: HTMLElement } | null = null;

function learnName() {
  close();
  ears.close(); // the phone itself listens now
  mode = 'settings';
  const text = element('div', 'learn'), title = element('strong', '', 'One moment'), more = element('small', '', 'Hold the phone the way you usually do.');
  text.append(title, more);
  lesson = { title, more };
  sheet('Say "Hey ARCON"', text);
  stayUntil = now() + 60000;
  native.learn(true);
}

/** From Teach.java. n: how often they have said it. At the end: how many of these it heard before, and hears now. */
function learned(how: 'say' | 'done' | 'few' | 'mic' | 'failed', n: number, before: number, after: number) {
  if (!lesson) return;
  const { title, more } = lesson;
  if (how === 'say') {
    title.textContent = n < 6 ? `${n} of 6` : 'Thank you';
    more.textContent = n < 6 ? (n === 3 ? 'Now from a little further away.' : 'Say "Hey ARCON", then wait a moment.') : 'I am learning it.';
    if (n) native.tick();
    return;
  }
  lesson = null;
  stayUntil = now() + 15000;
  title.textContent = how === 'done' ? (after === n ? 'Learned' : after ? `I hear ${after} of ${n} now` : 'That did not work') : how === 'few' ? 'I heard too little' : 'That did not work';
  more.textContent = how === 'done' ? `Of your ${n} calls I heard ${before} before, and ${after} now.` : how === 'few' ? `I heard ${n} of 6. Please try again where it is quieter.` : how === 'mic' ? 'I could not use the microphone.' : 'Please try again.';
}

// -- coming and going ----------------------------------------------------------------------------------------

/** The user called: with the power button, by name, or with the icon. */
function open(why: string) {
  phone = info();
  size();
  if (!phone.mic && why === 'icon') return void openSettings();
  if (mode) close();
  if (ringing && why !== 'icon') return stopRinging();
  opened = true;
  outside = 0;
  calledAt = spokeAt = wakeAt = now();
  stayUntil = now() + 9000;
  listUntil = 0;
  speaker.muted = phase === 'speaking'; // enough of that, it listens now
  if (cap?.who !== 'arcon' || !cap.buttons.length) cap = null;
  if (phase !== 'thinking') phase = 'listening';
  web.run(now());
  native.tick();
  if (phone.mic) void ears.open().then((ok) => { if (!ok) caption('note', "I can't use the microphone. Hold the orb to type."); });
  else caption('note', "I may not use the microphone yet. Hold the orb for the settings.", { until: now() + 8000 });
  const by = why === 'name' ? 'name' : 'button'; // a call by name is checked at home, where it is heard better
  if (line.up) { lock(); line.tell('wake', by); } else { retryAt = 0; void connect().then((up) => { if (up && by === 'name') line.tell('wake', by); }); }
}

/** The user sent it away, or nothing more was said. What it works on goes on. */
function leave(speakOn = false) {
  if (mode) close();
  opened = away = talking = false;
  outside = 0;
  ears.close();
  if (ringing) stopRinging();
  if (phase === 'speaking' && !speakOn) { speaker.muted = true; phase = 'listening'; }
  if (cap && !waiting()) cap = null;
  goneAt = now();
}

function back() { if (mode) close(); else leave(); }

/** Tell ARCON whether the phone is locked, when that has changed. */
function lock() {
  phone = info();
  if (line.up && line.locked !== phone.locked) { line.locked = phone.locked; line.tell('locked', phone.locked); }
}

/** The user has unlocked the phone: show what they work on, and do what had to wait for this. */
function unlocked() {
  lock();
  if (phone.locked) return;
  if (lastBoard) onBoard(lastBoard);
  const text = now() - forLaterAt < 60000 ? forLater : '';
  forLater = '';
  if (!text) return;
  opened = true;
  stayUntil = now() + 9000;
  phase = 'thinking';
  if (line.up) line.say(text); else void connect().then((up) => { if (up) line.say(text); });
}

function size() {
  phone = info();
  web.cam = { x: innerWidth < screen.width - 2 ? innerWidth / 2 : phone.x, y: phone.y };
  web.corner = phone.corner;
  web.ring = clamp(phone.y - 4, 14, 25);
  document.documentElement.style.setProperty('--cam', `${phone.y + web.ring}px`);
  web.fit();
}

let press: { x: number; y: number; orb: boolean; timer: number; held: boolean } | null = null;
addEventListener('pointerdown', (e) => {
  const orb = Math.hypot(e.clientX - web.x, e.clientY - web.y) < Math.max(web.R * 1.2, 34);
  if ((e.target as Element).closest('button,a,input,select,.sheet,.card,.field')) return;
  press = { x: e.clientX, y: e.clientY, orb, held: false, timer: 0 };
  if (orb && !mode && opened) press.timer = window.setTimeout(() => { if (press) { press.held = true; openKeys(); } }, 420);
});
addEventListener('pointerup', (e) => {
  const p = press;
  press = null;
  if (!p) return;
  clearTimeout(p.timer);
  if (p.held) return;
  const down = e.clientY - p.y > 60, still = Math.hypot(e.clientX - p.x, e.clientY - p.y) < 16;
  if (!opened && !mode && !ringing) { if (still) listUntil = shown.size && now() > listUntil ? now() + 9000 : 0; return; } // the ring at the camera
  if (down || (still && !p.orb)) return back();
  if (!still) return;
  if (mode) close();
  else if (ringing) stopRinging();
  else if (phase === 'speaking') { speaker.muted = true; cap = null; phase = 'listening'; stayUntil = now() + 7000; } // enough, now listen to me
  else leave();
});
addEventListener('pointercancel', () => { clearTimeout(press?.timer); press = null; });

// -- the line to ARCON -----------------------------------------------------------------------------------------

async function api(address: string, send?: unknown): Promise<any> {
  try {
    const r = await fetch(address, { signal: AbortSignal.timeout(8000), ...(send !== undefined && { method: 'POST', body: JSON.stringify(send) }) });
    return r.ok ? await r.json() : null;
  } catch { return null; }
}
const voiceName = () => localStorage.getItem('arcon-voice-name') ?? about.default ?? '';

let joining: Promise<boolean> | null = null;
let resting = true;
let joinedAt = 0, retryAt = 0, tries = 0, goneAt = 0, workedAt = 0;
function connect(): Promise<boolean> {
  return (joining ??= (async () => {
    joinedAt = now();
    resting = false;
    native.busy(true);
    ears.keep();
    void api('/api/voices').then((there) => { if (there) { about = there; localStorage.setItem('arcon-about', JSON.stringify(there)); } });
    line.locked = info().locked;
    const result = await line.open(voiceName(), true, false, false);
    if (result === 'down') {
      phone = info();
      away = true;
      retryAt = now() + Math.min(15000, 2000 * 2 ** tries++);
      if (phase === 'thinking') { phase = 'listening'; cap = null; }
      return false;
    }
    if (outside) { line.close(); return false; }
    away = false;
    tries = 0;
    lock(); // it may have been unlocked in the meantime
    ears.go();
    if (phase === 'idle') phase = 'listening';
    return true;
  })().finally(() => { joining = null; }));
}

let outside = 0, stays = false, calmAt = 0;
/**
 * The phone's own settings are open. Android refuses some of its switches while a call is on, and a talk with ARCON counts as one.
 * So it says what it has to say and hangs up. stay: ARCON's window is still there behind them, and goes on when the user is back.
 */
function goOutside(stay: boolean) {
  outside = calmAt = now();
  stays = stay;
  ears.close();
}

function keepOutside(at: number) {
  if (phase === 'thinking' || phase === 'speaking') calmAt = at;
  if (line.up && at - calmAt < 800 && at - outside < 12000) return;
  if (line.up) { line.close(); phase = 'idle'; }
  if (!stays || at - outside > 300000) leave();
}

/** Opens the line when it is needed, and hangs up when it is not: ARCON learns from a call only once it has ended. */
function keepLine() {
  if (outside) return keepOutside(now());
  const at = now(), going = opened || shown.size > 0 || ringing > 0 || waiting() || phase === 'thinking' || phase === 'speaking' || !!cap?.alone || mode === 'talk';
  if (shown.size) workedAt = at;
  if (going) goneAt = at;
  if (!line.up) {
    if (joining && opened && at - joinedAt > 7000) away = true;
    if ((opened || shown.size) && !joining && at > retryAt && (opened || tries < 9)) void connect();
    else if (!going && !joining) rest();
    return;
  }
  if (!going && at - goneAt > (workedAt && at - workedAt < 25000 ? 20000 : 1500)) { line.close(); phase = 'idle'; rest(); }
}

/** Nothing is going on: no line, no microphone, no drawing. */
function rest() {
  if (resting) return;
  resting = true;
  shown.clear();
  workedAt = 0;
  ears.rest();
  native.busy(false);
}

function step() {
  const at = now();
  if (opened || line.up) resting = false;
  if (phase === 'thinking' && at > thinkingUntil) { phase = 'listening'; if (cap?.who === 'you') cap = null; }
  if (ringing && at - ringing > 60000) ringing = 0;
  for (const [id, t] of shown) if (t.ended && at - t.ended > (t.state === 'failed' ? 20000 : 2400)) shown.delete(id);
  if (!opened && !waiting() && ears.on) ears.close();
  if (opened && !mode && !ringing) {
    const busy = phase === 'thinking' || phase === 'speaking' || waiting() || !!joining || away || (talking && at - spokeAt < 30000) || !!cap?.buttons.length;
    if (busy) stayUntil = Math.max(stayUntil, at + (phase === 'speaking' ? 7000 : 4000));
    else if (at > stayUntil && !cap) leave();
    if (away && at - calledAt > 90000) leave();
  }
  const s = scene();
  draw(s);
  settle(s);
  return s;
}

// -- go ----------------------------------------------------------------------------------------------------------

let last = now();
function frame(ms: number) {
  requestAnimationFrame(frame);
  const s = scene(), small = !placed.startsWith('big');
  if (ms - last < 1000 / (small ? 24 : 60) - 3) return;
  const dt = clamp((ms - last) / 1000, 0, 0.1);
  last = ms;
  web.draw(ms, dt, s, ears.level, line.arcon);
  if (mode === 'keys') web.threads([...$('ui').querySelectorAll('.key i')].map((k) => { const r = k.getBoundingClientRect(); return [r.x + r.width / 2, r.bottom - 2]; }));
}

const arcon = {
  open, leave, back, size,
  /** The user left for another app or the home screen. */
  hidden() { if (opened || mode) leave(now() < leavingUntil); },
  leaving() { leavingUntil = now() + 5000; },
  unlocked, learned,
  /** Back from the phone's own settings. */
  refresh() {
    if (mode === 'settings') void openSettings();
    phone = info();
    if (outside && opened && phone.mic) void ears.open();
    outside = 0;
  },
  outside: goOutside,
  keyboard(dp: number) { web.keyboard = dp; document.documentElement.style.setProperty('--keys', `${dp}px`); if (dp) toEnd(); },
};
Object.assign(window, { arcon });
if (TEST) Object.assign(arcon, { hear, scene, step, web, line, ears, connect, typed, close, openKeys, openType, openTalk, openSettings, openAnswer, learnName, state: () => ({ phase, opened, mode, cap, placed, away, up: line.up, tries, shown: [...shown.values()], choices, muted: speaker.muted }) });

addEventListener('resize', size);
size();
setInterval(step, 50);
setInterval(keepLine, 500);
requestAnimationFrame(frame);
native.ready();
