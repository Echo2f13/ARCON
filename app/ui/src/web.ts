/** The living web: ARCON's orb with one glowing nerve for each task. The drawing of the design in design/hud. */
import { NeuralOrb } from '../../../voice-test/web/src/neuralOrb';
import { OrbParams, type OrbState } from '../../../voice-test/web/src/orbStates';

export type Nerve = {
  id: string;
  slot: 'r1' | 'l1' | 'r2' | 'l2' | 'panel' | 'key';
  name: string;
  now: string;
  /** Finished steps: each is a knot. How many are still to come, nobody knows. */
  count: number;
  steps?: string[];
  kind: 'live' | 'done' | 'ask' | 'wait' | 'broken';
  xy?: [number, number];
};
export type View = {
  look: OrbState;
  R: number;
  small?: boolean; // only the orb and a little shade: out of the user's way
  alpha?: number;
  nerves: Nerve[];
  tuck?: boolean;
  dim?: boolean;
  list?: boolean;
  capAt?: string;
  ring?: boolean;
  panel?: boolean;
  keys?: boolean;
};
type Grown = {
  k: Nerve; v: number; want: boolean; el: HTMLElement; html: string; w: number; ex: number; ey: number; set: boolean;
  q: number[]; fray: number; dim: number; strands: [number, number, number][]; twigs: [number, number, number][];
};

const TAU = Math.PI * 2;
const ICE = '220,239,255', BLUE = '58,168,255', SKY = '110,196,255', AMBER = '255,180,84', CORAL = '255,132,116';
export const clamp = (x: number, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
const $ = (id: string) => document.getElementById(id)!;

export class Web {
  /** Where the orb is now, and how big. */
  x = 0; y = 0; R = 0;
  /** Where it rests, as a part of the screen. */
  home = { x: 0.5, y: 0.4 };
  size = 1;
  held: [number, number] | null = null; // while the user drags it
  shade = 0.7;
  fine = { orb: 600, quiet: 256, sharp: 1.25, fps: 60, slow: 24 }; // what the graphics chip has to do
  W = innerWidth; H = innerHeight;
  still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  private c: CanvasRenderingContext2D;
  private light = $('light') as HTMLCanvasElement;
  private oc = document.createElement('canvas');
  private om = document.createElement('canvas');
  private o2: CanvasRenderingContext2D;
  private orb: NeuralOrb | null;
  private params = new OrbParams();
  private nerves: Record<string, Grown> = {};
  private g: Record<string, number> = {};
  private box = '';
  private blobs: Record<string, HTMLCanvasElement> = {};
  private look: OrbState = 'idle';
  private lookAt = 0; private wakeAt = -1e9; private doneAt = -1e9;
  private soft: CanvasGradient | null = null;

  constructor() {
    this.c = this.light.getContext('2d')!;
    this.oc.width = this.oc.height = 256;
    this.o2 = this.om.getContext('2d')!;
    this.orb = NeuralOrb.create(this.oc);
  }

  get u() { return Math.min(this.W * 0.86, this.H * 1.02) * this.size; }
  /** How far a nerve to the side reaches. */
  get far() { return Math.min(this.u * 0.43, this.W / 2 - 250); }

  fit() {
    this.W = innerWidth; this.H = innerHeight;
    this.x = this.home.x * this.W; this.y = this.home.y * this.H;
    this.g = {};
    this.box = '';
  }

  /** Where the orb goes for a view: where the user left it, or as near to it as everything fits. */
  private goal(m: View): [number, number] {
    if (this.held) return this.held;
    const { W, H, u } = this, hx = this.home.x * W, hy = this.home.y * H;
    if (m.panel) return [W * 0.25, clamp(hy, H * 0.3, H * 0.6)];
    if (m.small || m.tuck) return [hx, hy];
    const side = m.keys ? u * 0.31 + 60 : m.nerves.length ? this.far + 240 : 290;
    const top = m.keys ? u * 0.27 + 90 : m.nerves.length ? u * 0.17 + 90 : m.R * u * 1.5 + 20;
    const bottom = Math.max(m.nerves.length ? u * 0.2 + 80 : 0, m.R * u * 1.5 + 190);
    return [side * 2 > W ? W / 2 : clamp(hx, side, W - side), top + bottom > H ? H * 0.41 : clamp(hy, top, H - bottom)];
  }

  private ease(key: string, to: number, dt: number, tau = 0.3) {
    const g = this.g;
    return (g[key] = g[key] === undefined ? to : g[key] + (to - g[key]) * (1 - Math.exp(-dt / tau)));
  }

  // -- pieces -----------------------------------------------------------------------------------------

  private dot(x: number, y: number, r: number, col: string, a: number) {
    const c = this.c;
    c.fillStyle = `rgba(${col},${a})`; c.beginPath(); c.arc(x, y, Math.max(0, r), 0, TAU); c.fill();
  }
  private blob(col: string) {
    return (this.blobs[col] ??= (() => {
      const b = document.createElement('canvas'); b.width = b.height = 64;
      const x = b.getContext('2d')!, g = x.createRadialGradient(32, 32, 0, 32, 32, 32);
      g.addColorStop(0, `rgba(${col},1)`); g.addColorStop(0.35, `rgba(${col},.42)`); g.addColorStop(1, `rgba(${col},0)`);
      x.fillStyle = g; x.fillRect(0, 0, 64, 64);
      return b;
    })());
  }
  private glow(x: number, y: number, r: number, col: string, a: number) {
    if (r <= 0 || a <= 0) return;
    this.c.globalAlpha = clamp(a); this.c.drawImage(this.blob(col), x - r, y - r, r * 2, r * 2); this.c.globalAlpha = 1;
  }

  private drawOrb(ms: number, dt: number, look: OrbState, user: number, arcon: number) {
    if (look !== this.look) {
      if (look === 'wake') this.wakeAt = ms;
      if (look === 'success') this.doneAt = ms;
      this.look = look; this.lookAt = ms;
    }
    const want = this.R > this.u * 0.07 ? this.fine.orb : this.fine.quiet;
    if (this.oc.width !== want) this.oc.width = this.oc.height = want;
    if (this.om.width !== this.oc.width || !this.soft) {
      const s = (this.om.width = this.om.height = this.oc.width);
      this.soft = this.o2.createRadialGradient(s / 2, s / 2, s * 0.35, s / 2, s / 2, s * 0.497);
      this.soft.addColorStop(0, '#000'); this.soft.addColorStop(1, 'transparent');
    }
    const s = this.om.width, o2 = this.o2;
    if (this.orb) {
      this.orb.render({
        t: ms / 1000, dt, params: this.params.step(look, dt), stateAge: (ms - this.lookAt) / 1000,
        amp: look === 'speak' ? arcon : 0, listen: look === 'listen' || look === 'idle' ? user : 0,
        sinceWake: (ms - this.wakeAt) / 1000, sinceDone: (ms - this.doneAt) / 1000, accent: '#3aa8ff',
      });
      o2.globalCompositeOperation = 'copy'; o2.drawImage(this.oc, 0, 0);
      o2.globalCompositeOperation = 'destination-in'; o2.fillStyle = this.soft; o2.fillRect(0, 0, s, s);
    } else { // no WebGL: a plain light, so that ARCON can still be seen and used
      const g = o2.createRadialGradient(s / 2, s / 2, s * 0.02, s / 2, s / 2, s * 0.24);
      g.addColorStop(0, '#dff'); g.addColorStop(0.5, '#3aa8ff'); g.addColorStop(1, 'transparent');
      o2.globalCompositeOperation = 'copy'; o2.fillStyle = g; o2.fillRect(0, 0, s, s);
    }
  }

  private grow(k: Nerve): Grown {
    const el = document.createElement('div');
    el.className = 'lab';
    $('labs').append(el);
    const r = Math.random;
    return (this.nerves[k.id] = {
      k, v: 0, want: true, el, html: '', w: 0, ex: 0, ey: 0, set: false, q: [], fray: 0, dim: 1,
      strands: Array.from({ length: 5 }, () => [r() * 6, r() * 6, (r() - 0.5) * 2]),
      twigs: Array.from({ length: 9 }, () => [0.16 + r() * 0.76, r() * TAU, 0.4 + r() * 0.6]),
    });
  }

  private nerve(n: Grown, t: number, tuck: boolean) {
    const { c, x, y, R, u } = this, { k, v, ex, ey, dim: A } = n, len = Math.hypot(ex, ey);
    const tint = k.kind === 'ask' ? AMBER : k.kind === 'broken' ? CORAL : '';
    const col = tint || BLUE, hot = tint || ICE, mid = tint || SKY;
    const way = Math.atan2(ey * 0.5, ex), sx = Math.cos(way) * R * 0.7, sy = Math.sin(way) * R * 0.7 + ey * 0.12;
    const reach = clamp(v) * (k.kind === 'broken' ? 0.66 : 1), amp = clamp(len / (u * 0.36), 0.22, 1);
    const at = (q: number): [number, number] => [x + sx + (ex - sx) * q, y + sy + (ey - sy) * (q * q * (3 - 2 * q))];
    const wob = (q: number, f: [number, number, number]): [number, number] => {
      const e = Math.sin(Math.PI * q) * amp, fr = k.kind === 'broken' ? clamp((q - 0.42) / 0.24) ** 2 * n.fray : 0;
      return [Math.sin(q * 7 + f[0] + t * 0.5) * 5 * e + f[2] * 9 * e * Math.sin(q * 4 + f[1]) + fr * f[2] * 14, Math.cos(q * 6 + f[1] + t * 0.42) * 8 * e + f[2] * 13 * e + fr * f[2] * 46];
    };
    if (k.kind === 'wait') { // it has not begun
      c.setLineDash([2, 7]); c.lineCap = 'round'; c.beginPath();
      for (let q = 0.05; q <= reach; q += 0.03) c.lineTo(...at(q));
      c.strokeStyle = `rgba(${ICE},${0.6 * A})`; c.lineWidth = 2; c.stroke(); c.setLineDash([]);
      const [px, py] = at(reach);
      this.dot(px, py, 4.6, '6,14,26', 0.9);
      c.strokeStyle = `rgba(${ICE},${0.8 * A})`; c.lineWidth = 1.5; c.beginPath(); c.arc(px, py, 4.6, 0, TAU); c.stroke();
      return;
    }
    n.strands.forEach((f, j) => {
      c.beginPath();
      for (let q = 0; q <= reach; q += 0.025) { const [px, py] = at(q), [wx, wy] = wob(q, f); c.lineTo(px + wx, py + wy); }
      c.strokeStyle = `rgba(${col},${0.1 * A})`; c.lineWidth = 7 * Math.max(0.5, amp); c.stroke();
      c.strokeStyle = `rgba(${j ? col : hot},${(j ? 0.42 : 0.8) * A})`; c.lineWidth = j ? 1 : 1.6; c.stroke();
    });
    if (!tuck) for (const [q, w, l] of n.twigs) {
      if (q > reach) continue;
      const [px, py] = at(q), L = l * u * 0.045, X = px + Math.cos(w + 0.5) * L, Y = py + Math.sin(w + 0.5) * L;
      c.beginPath(); c.moveTo(px, py); c.quadraticCurveTo(px + Math.cos(w) * L * 0.5 + 4, py + Math.sin(w) * L * 0.5, X, Y);
      c.strokeStyle = `rgba(${col},${0.34 * A})`; c.lineWidth = 1; c.stroke();
      this.dot(X, Y, 1.5, hot, 0.7 * A);
    }
    const back = k.kind === 'done', lights = tuck ? 1 : back ? 5 : 3; // once it is done, the light runs back into the orb
    if (k.kind !== 'broken') for (let m = 0; m < lights; m++) {
      let q = (t * (back ? 0.9 : 0.34) + m / lights + n.strands[0][0]) % 1;
      if (back) q = 1 - q;
      if (q > reach) continue;
      const [px, py] = at(q), [wx, wy] = wob(q, n.strands[0]), s = Math.sin(Math.PI * q);
      this.glow(px + wx, py + wy, tuck ? 8 : 13, mid, 0.9 * s * A); this.dot(px + wx, py + wy, 1.7, hot, s * A);
    }
    const knots = Math.min(k.count, tuck ? 6 : 12), count = knots + (back ? 0 : 1), size = (tuck ? 0.62 : 1) * (knots > 6 ? 0.78 : 1);
    for (let m = 0; m < count; m++) {
      const live = m === knots, to = live ? (tuck ? 0.92 : 0.9) : 0.3 + 0.5 * (m + 0.5) / Math.max(count - 0.5, 1.5);
      n.q[m] = n.q[m] === undefined ? (live ? 0.9 : 0.86) : mix(n.q[m], to, 0.06);
      const q = n.q[m] * (k.kind === 'broken' ? 0.62 : 1);
      if (q > reach) continue;
      const [px, py] = at(q), [wx, wy] = wob(q, n.strands[0]), X = px + wx, Y = py + wy;
      if (!live) { this.glow(X, Y, 17 * size, col, 0.9 * A); this.dot(X, Y, 4.6 * size, hot, A); }
      else if (k.kind !== 'broken') {
        const pu = 0.5 + 0.5 * Math.sin(t * 4);
        this.glow(X, Y, (18 + 6 * pu) * size, mid, 0.95 * A); this.dot(X, Y, 4 * size, hot, A);
        c.strokeStyle = `rgba(${hot},${(0.85 - 0.5 * pu) * A})`; c.lineWidth = 1.5; c.beginPath(); c.arc(X, Y, (8 + 5 * pu) * size, 0, TAU); c.stroke();
      }
    }
    n.q.length = count;
    if (tuck || reach < 0.95 || k.kind === 'broken') return;
    const [px, py] = at(1);
    this.glow(px, py, 15, mid, 0.9 * A); this.dot(px, py, 2.6, hot, A);
  }

  private label(n: Grown, m: View) {
    const k = n.k;
    const key = k.name && JSON.stringify([k.name, k.now, m.list && k.steps]);
    if (n.html !== key) {
      n.html = key;
      n.el.replaceChildren();
      if (k.name) {
        const name = document.createElement('b'), now = document.createElement('span');
        name.textContent = k.name; now.textContent = k.now;
        n.el.append(name);
        if (m.list && k.steps?.length) {
          const steps = document.createElement('ul');
          for (const s of k.steps.slice(-4)) { const li = document.createElement('li'); li.textContent = s; steps.append(li); }
          n.el.append(steps);
        }
        n.el.append(now);
      }
      n.w = n.el.offsetWidth;
    }
    n.el.className = 'lab' + (k.kind === 'ask' ? ' ask' : k.kind === 'wait' ? ' wait' : k.kind === 'broken' ? ' bad' : '');
    const d = Math.sign(n.ex) || 1, a = !key || m.tuck || m.capAt === k.id ? 0 : clamp(n.v * 2 - 1) * (m.dim ? 0.75 : 1);
    n.el.style.textAlign = d < 0 ? 'right' : 'left';
    spot(n.el, this.x + n.ex + d * 18, this.y + n.ey, d < 0 ? 1 : 0, 0.5, a);
  }

  // -- a frame ----------------------------------------------------------------------------------------

  draw(ms: number, dt: number, m: View, user: number, arcon: number) {
    if (this.still) { ms = 4000; dt = 0.2; }
    const { u, W, H, g } = this, t = ms / 1000, panel = $('more').firstElementChild as HTMLElement | null;
    this.R = this.ease('R', u * m.R, dt, 0.28);
    const [gx, gy] = this.goal(m);
    const swift = this.held ? 0.04 : 0.3;
    this.x = this.ease('x', gx, dt, swift); this.y = this.ease('y', gy, dt, swift);
    const { x, y, R } = this, small = !!m.small || !!m.tuck;
    this.drawOrb(ms, dt, m.look, user, arcon);

    // the shade is a layer of its own, so it costs nothing while it stands still
    this.ease('shade', (small ? 0.74 : m.panel ? 0.8 : 0.96) * (this.shade / 0.7) * (m.alpha ?? 1), dt);
    this.ease('sr', u * (small ? (m.tuck ? 0.24 : 0.15) : m.panel ? 0.5 : 0.76), dt, 0.35);
    this.ease('a', m.alpha ?? (small ? 0.88 : 1), dt);
    const shade = $('shade');
    shade.style.transform = `translate(${x.toFixed(1)}px,${(y + (small ? 0 : u * 0.05)).toFixed(1)}px) scale(${(g.sr / 500).toFixed(3)})`;
    shade.style.opacity = clamp(g.shade).toFixed(2);

    for (const k of m.nerves) { const n = this.nerves[k.id] || this.grow(k); n.k = k; n.want = true; }
    // the canvas is only as big as what is on it
    const big = !small || R > u * 0.07 || Object.values(this.nerves).some((n) => Math.hypot(n.ex, n.ey) > u * 0.17 && n.v > 0.03);
    const bw = Math.round(big ? u * 1.0 + 90 : u * 0.34 + 40), bh = Math.round(big ? u * 0.74 + 80 : u * 0.34 + 40), k = Math.min(devicePixelRatio, big ? this.fine.sharp : 2);
    if (this.box !== `${bw} ${bh} ${k}`) {
      this.box = `${bw} ${bh} ${k}`;
      this.light.width = Math.round(bw * k); this.light.height = Math.round(bh * k);
      this.light.style.width = `${bw}px`; this.light.style.height = `${bh}px`;
    }
    const left = Math.round(x - bw / 2), up = Math.round(y - bh / 2), c = this.c;
    this.light.style.transform = `translate(${left}px,${up}px)`;
    c.setTransform(k, 0, 0, k, -left * k, -up * k);
    c.clearRect(left, up, bw, bh);

    const far = this.far;
    const ends = { r1: [far, -u * 0.17], l1: [-far, m.list ? -u * 0.13 : u * 0.015], r2: [far * (m.list ? 1 : 0.86), u * 0.2], l2: [-far * 0.92, u * 0.2] } as Record<string, [number, number]>;
    const tucked = m.nerves.filter((n) => n.slot in ends);
    for (const id in this.nerves) {
      const n = this.nerves[id];
      n.v += ((n.want ? 1 : 0) - n.v) * (1 - Math.exp(-dt / (n.want ? 0.34 : 0.22)));
      let [ex, ey] = n.k.xy ?? (n.k.slot === 'panel' ? [Math.min(bw / 2 - 12, panel ? panel.offsetLeft - x - 2 : 200), -H * 0.05] : ends[n.k.slot]);
      if (m.tuck) { const w = [-0.5, Math.PI + 0.12, 0.55, Math.PI - 0.6][tucked.indexOf(n.k)] ?? 0; ex = Math.cos(w) * R * 2.5; ey = Math.sin(w) * R * 2.1; }
      const s = 1 - Math.exp(-dt / 0.3);
      if (!n.set || n.v < 0.05) { n.ex = ex; n.ey = ey; n.set = true; } else { n.ex = mix(n.ex, ex, s); n.ey = mix(n.ey, ey, s); }
      n.fray = mix(n.fray, n.k.kind === 'broken' ? 1 : 0, 1 - Math.exp(-dt / 0.5));
      n.dim = mix(n.dim, m.dim && n.k.kind !== 'ask' ? 0.5 : 1, s);
      if (n.v > 0.015) this.nerve(n, t, !!m.tuck);
      if (!n.want && n.v < 0.02) { n.el.remove(); delete this.nerves[id]; continue; }
      this.label(n, m);
      n.want = false;
    }
    if (m.ring) for (let i = 0; i < 3; i++) {
      const q = (t * 0.42 + i / 3) % 1;
      c.strokeStyle = `rgba(${AMBER},${(1 - q) ** 1.6 * 0.9})`; c.lineWidth = 1 + 3 * (1 - q); c.beginPath(); c.arc(x, y, R * (1.15 + q * 1.35), 0, TAU); c.stroke();
    }
    const s = R / 0.24;
    c.globalAlpha = clamp(g.a); c.drawImage(this.om, x - s / 2, y - s / 2, s, s); c.globalAlpha = 1;

    // the words, and the buttons that grow out of the orb
    const cap = $('cap'), hung = m.capAt ? this.nerves[m.capAt] : null, words = cap.childElementCount > 0;
    cap.classList.toggle('side', !!hung);
    if (hung) spot(cap, clamp(x + hung.ex - 60, 28, W - cap.offsetWidth - 28), y + hung.ey + 26, 0, 0, words ? clamp(hung.v * 2 - 1) : 0);
    else spot(cap, clamp(x, cap.offsetWidth / 2 + 28, W - cap.offsetWidth / 2 - 28), Math.min(y + R * 1.5 + (m.ring ? R * 0.9 : 0) + (small ? 18 : 8), H - cap.offsetHeight - 24), 0.5, 0, words ? 1 : 0);
    if (m.keys) for (const b of $('more').children as unknown as HTMLElement[]) {
      const n = this.nerves[`key-${b.dataset.key}`];
      if (n) spot(b, x + n.ex, y + n.ey - b.offsetHeight + 26, 0.5, 0, clamp(n.v * 2 - 1));
    }
  }
}

function spot(el: HTMLElement, x: number, y: number, ax: number, ay: number, a: number) {
  el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(${-ax * 100}%,${-ay * 100}%)`;
  el.style.opacity = a.toFixed(2);
  el.style.visibility = a < 0.03 ? 'hidden' : '';
}
