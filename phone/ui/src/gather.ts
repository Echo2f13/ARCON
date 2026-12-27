/** Gather: light runs round the edges of the phone into ARCON's orb, which moves up to the camera while it works. The design is in design/hud. */
import { NeuralOrb } from '../../../voice-test/web/src/neuralOrb';
import { OrbParams, type OrbState } from '../../../voice-test/web/src/orbStates';

export type Arc = { count: number; kind: 'live' | 'ask' | 'done' | 'wait' | 'broken' };
export type Scene = {
  look: OrbState;
  at: 'off' | 'low' | 'mid' | 'cam' | 'sheet';
  arcs: Arc[]; // one for each task, round the camera
  alpha?: number;
  pulse?: boolean; // the edges, in amber, until the user answers
};

const TAU = Math.PI * 2;
const ICE = '220,239,255', BLUE = '58,168,255', SKY = '110,196,255', AMBER = '255,180,84', CORAL = '255,132,116';
const HUES = [BLUE, '120,205,255', BLUE, '112,120,255', '58,140,255', '170,225,255'];
export const clamp = (x: number, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

export class Gather {
  W = innerWidth; H = innerHeight;
  cam = { x: innerWidth / 2, y: 32 };
  corner = 46;
  ring = 25; // as large as fits between the camera and the edge of the screen
  keyboard = 0;
  still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  x = 0; y = 0; R = 0;
  private c: CanvasRenderingContext2D;
  private k = 1;
  private oc = document.createElement('canvas');
  private om = document.createElement('canvas');
  private o2: CanvasRenderingContext2D;
  private orb: NeuralOrb | null;
  private soft: CanvasGradient;
  private params = new OrbParams();
  private g: Record<string, number> = {};
  private blobs: Record<string, HTMLCanvasElement> = {};
  private arcs: Arc[] = [];
  private look: OrbState = 'idle';
  private lookAt = 0; private wakeAt = -1e9; private doneAt = -1e9; private runAt = -1e9;

  constructor(private canvas: HTMLCanvasElement) {
    this.c = canvas.getContext('2d')!;
    const s = (this.oc.width = this.oc.height = this.om.width = this.om.height = 512);
    this.o2 = this.om.getContext('2d')!;
    this.orb = NeuralOrb.create(this.oc, 60000);
    this.soft = this.o2.createRadialGradient(s / 2, s / 2, s * 0.35, s / 2, s / 2, s * 0.497);
    this.soft.addColorStop(0, '#000'); this.soft.addColorStop(1, 'transparent');
    this.fit();
  }

  fit() {
    const old = this.W;
    this.W = innerWidth; this.H = innerHeight;
    if (this.g.x !== undefined) this.g.x += (this.W - old) / 2; // a narrower window round the same camera
    this.k = Math.min(devicePixelRatio, 1.75);
    this.canvas.width = Math.round(this.W * this.k); this.canvas.height = Math.round(this.H * this.k);
  }

  /** Light runs from the power button round both sides and gathers into the orb. */
  run(ms: number) {
    this.runAt = ms;
    Object.assign(this.g, { x: this.W / 2, y: this.H + 70, R: 0, a: 1 });
  }

  private ease(key: string, to: number, dt: number, tau = 0.26) {
    const g = this.g;
    return (g[key] = g[key] === undefined ? to : g[key] + (to - g[key]) * (1 - Math.exp(-dt / tau)));
  }
  private dot(x: number, y: number, r: number, col: string, a: number) {
    const c = this.c;
    c.fillStyle = `rgba(${col},${a})`; c.beginPath(); c.arc(x, y, Math.max(0, r), 0, TAU); c.fill();
  }
  private glow(x: number, y: number, r: number, col: string, a: number) {
    if (r <= 0 || a <= 0) return;
    const blob = (this.blobs[col] ??= (() => {
      const b = document.createElement('canvas'); b.width = b.height = 64;
      const d = b.getContext('2d')!, g = d.createRadialGradient(32, 32, 0, 32, 32, 32);
      g.addColorStop(0, `rgba(${col},1)`); g.addColorStop(0.35, `rgba(${col},.42)`); g.addColorStop(1, `rgba(${col},0)`);
      d.fillStyle = g; d.fillRect(0, 0, 64, 64);
      return b;
    })());
    this.c.globalAlpha = clamp(a); this.c.drawImage(blob, x - r, y - r, r * 2, r * 2); this.c.globalAlpha = 1;
  }

  /** A point on the edge of the screen; 0 is the middle of the bottom edge, going up the right side. */
  private rim(q: number): [number, number] {
    const { W: w, H: h, corner: r } = this, arc = TAU / 4 * r;
    let d = (((q % 1) + 1) % 1) * this.per;
    if (d < w / 2 - r) return [w / 2 + d, h];
    d -= w / 2 - r;
    if (d < arc) return [w - r + Math.sin(d / r) * r, h - r + Math.cos(d / r) * r];
    d -= arc;
    if (d < h - 2 * r) return [w, h - r - d];
    d -= h - 2 * r;
    if (d < arc) return [w - r + Math.cos(d / r) * r, r - Math.sin(d / r) * r];
    d -= arc;
    if (d < w - 2 * r) return [w - r - d, 0];
    d -= w - 2 * r;
    if (d < arc) return [r - Math.sin(d / r) * r, r - Math.cos(d / r) * r];
    d -= arc;
    if (d < h - 2 * r) return [0, r + d];
    d -= h - 2 * r;
    if (d < arc) return [r - Math.cos(d / r) * r, h - r + Math.sin(d / r) * r];
    return [r + d - arc, h];
  }
  private get per() { return 2 * (this.W - 2 * this.corner) + 2 * (this.H - 2 * this.corner) + TAU * this.corner; }

  private edge(t: number, level: number, a: number, run?: number, warm = false) {
    const N = 300, c = this.c, { W, H, corner: r } = this, power = (W / 2 - r + TAU / 4 * r + H * 0.6 - r) / this.per;
    c.globalCompositeOperation = 'lighter';
    for (let i = 0; i < N; i++) {
      const q = i / N;
      let v = a;
      if (run !== undefined) {
        const up = (((q - power) % 1) + 1) % 1, f = up < 1 - power ? up / (1 - power) : (1 - up) / power;
        const head = run * 1.25, tail = head - 0.55 - (run > 0.8 ? 0 : 0.3);
        v *= clamp((head - f) * 7) * clamp((f - tail) * 3.2);
      }
      if (v < 0.01) continue;
      const [x, y] = this.rim(q), n = 0.55 + 0.45 * Math.sin(q * TAU * 3 + t * 1.6) * Math.sin(q * TAU * 2 - t * 1.1 + 1);
      this.glow(x, y, 15 + 23 * n + 34 * level * n, warm ? AMBER : HUES[Math.floor((((q * 6 + t * 0.12) % 6) + 6) % 6)], v * (0.08 + 0.12 * n));
      this.glow(x, y, 9, warm ? AMBER : SKY, v * (0.16 + 0.18 * n));
    }
    c.globalCompositeOperation = 'source-over';
  }

  /** Tasks round the camera: an arc for each, a dot for each finished step, and a pulsing one for the step it is on. */
  private camera(t: number, a: number) {
    const { c, arcs } = this, { x, y } = this.cam, n = arcs.length, r = this.ring, small = r / 25;
    this.dot(x, y, r + 6 * small, '6,12,22', 0.92 * a);
    arcs.forEach((k, i) => {
      const a0 = -TAU / 4 + i * TAU / n + 0.1, a1 = -TAU / 4 + (i + 1) * TAU / n - 0.1;
      const col = k.kind === 'ask' ? AMBER : k.kind === 'broken' ? CORAL : '';
      c.lineCap = 'round'; c.lineWidth = 1.6; c.setLineDash(k.kind === 'wait' ? [1, 5] : []);
      c.strokeStyle = `rgba(${col || BLUE},${0.55 * a})`; c.beginPath(); c.arc(x, y, r, a0, a1); c.stroke(); c.setLineDash([]);
      if (k.kind === 'wait') return;
      const most = Math.min(k.count, 9), dots = most + (k.kind === 'done' ? 0 : 1);
      for (let j = 0; j < dots; j++) {
        const w = a0 + (a1 - a0) * (j + 0.5) / Math.max(4.2, dots), X = x + Math.cos(w) * r, Y = y + Math.sin(w) * r;
        const live = j === most, pu = 0.5 + 0.5 * Math.sin(t * 4 + i);
        const s = 0.4 + 0.6 * small;
        this.glow(X, Y, (live ? 9 + 3 * pu : 7) * s, col || SKY, a); this.dot(X, Y, (live ? 2.2 + pu : 2.5) * s, col || ICE, a);
      }
    });
  }

  private drawOrb(ms: number, dt: number, look: OrbState, user: number, arcon: number) {
    if (look !== this.look) {
      if (look === 'wake') this.wakeAt = ms;
      if (look === 'success') this.doneAt = ms;
      this.look = look; this.lookAt = ms;
    }
    const s = this.om.width, o2 = this.o2;
    if (this.orb) {
      this.orb.render({
        t: ms / 1000, dt, params: this.params.step(look, dt), stateAge: (ms - this.lookAt) / 1000,
        amp: look === 'speak' ? arcon : 0, listen: look === 'listen' || look === 'wake' ? user : 0,
        sinceWake: (ms - this.wakeAt) / 1000, sinceDone: (ms - this.doneAt) / 1000, accent: '#3aa8ff',
      });
      o2.globalCompositeOperation = 'copy'; o2.drawImage(this.oc, 0, 0);
      o2.globalCompositeOperation = 'destination-in'; o2.fillStyle = this.soft; o2.fillRect(0, 0, s, s);
    } else { // without WebGL: a plain light, so that ARCON can still be seen
      const g = o2.createRadialGradient(s / 2, s / 2, s * 0.02, s / 2, s / 2, s * 0.24);
      g.addColorStop(0, '#dff'); g.addColorStop(0.5, '#3aa8ff'); g.addColorStop(1, 'transparent');
      o2.globalCompositeOperation = 'copy'; o2.fillStyle = g; o2.fillRect(0, 0, s, s);
    }
  }

  draw(ms: number, dt: number, m: Scene, user: number, arcon: number) {
    if (this.still) { ms = 4000; dt = 0.3; }
    const { c, k, W, H, g } = this, t = ms / 1000, since = (ms - this.runAt) / 1000, running = !this.still && since < 1.9;
    const late = running && since < 0.95; // the light gathers first
    const pose = {
      off: [W / 2, H + 70, 0], low: [W / 2, H - 132, late ? 0 : 60], mid: [W / 2, H - this.keyboard - 146, 38], cam: [this.cam.x, this.cam.y, this.ring * 0.72], sheet: [W / 2, this.cam.y + 66, 34],
    }[m.at];
    this.x = this.ease('x', pose[0], dt); this.y = this.ease('y', pose[1], dt); this.R = this.ease('R', pose[2], dt, running ? 0.2 : 0.26); this.ease('a', m.alpha ?? 1, dt);
    this.drawOrb(ms, dt, m.look, user, arcon);
    c.setTransform(k, 0, 0, k, 0, 0); c.clearRect(0, 0, W, H);
    if (m.arcs.length) this.arcs = m.arcs;
    this.ease('cam', m.arcs.length ? 1 : 0, dt, 0.25);
    if (g.cam > 0.03 && this.arcs.length) this.camera(t, g.cam);
    if (running) {
      this.edge(t, 0.5, clamp((1.9 - since) * 2), since < 1 ? since : 1 + (since - 1) * 0.9);
      if (since > 0.8 && since < 1.6) this.glow(W / 2, mix(H, H - 132, clamp((since - 0.8) * 2.4)), 120, BLUE, clamp(1.6 - since) * 1.2);
    }
    if (m.pulse) this.edge(t, 0.3, 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * TAU * 0.8)) ** 1.5, undefined, true);
    const a = g.a * clamp((H + 61 - g.y) / 40);
    if (g.R > 1 && a > 0.02) { const s = g.R / 0.24; c.globalAlpha = a; c.drawImage(this.om, g.x - s / 2, g.y - s / 2, s, s); c.globalAlpha = 1; }
  }

  /** Threads from the orb to the buttons above it. */
  threads(to: [number, number][]) {
    const c = this.c;
    c.strokeStyle = `rgba(${SKY},.7)`; c.lineWidth = 1.5;
    for (const [X, Y] of to) for (let j = 0; j < 3; j++) {
      c.beginPath(); c.moveTo(this.x, this.y - this.R * 0.6);
      c.bezierCurveTo(this.x + (X - this.x) * 0.3 + j * 5, this.y - this.R - 34, X + (j - 1) * 9, Y + 64, X, Y + 2);
      c.stroke();
    }
  }
}
