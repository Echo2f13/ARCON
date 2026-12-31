(() => {
  // ../voice-test/web/src/orbStates.ts
  var PARAM_NAMES = [
    "morph",
    "ring",
    "spin",
    "flow",
    "fire",
    "pulse",
    "heat",
    "ember",
    "ripple",
    "glitch",
    "bright",
    "core",
    "effort",
    "energy",
    "flush",
    "scatter"
  ];
  var PARAM_INDEX = Object.fromEntries(PARAM_NAMES.map((n, i) => [n, i]));
  var ORB_PARAMS = {
    idle: [0, 0, 0.35, 0.1, 0.1, 0.5, 0, 0, 0, 0, 0.85, 0.15, 0, 0.05, 0, 0],
    wake: [0.04, 0, 0.7, 0.2, 0.35, 1, 0.15, 0, 0.3, 0, 1.15, 0.45, 0, 0.6, 1, 0],
    listen: [0.08, 0, 0.45, 0.2, 0.2, 0.8, 0.05, 0, 1, 0, 1, 0.3, 0, 0.2, 0, 0.12],
    easy: [0.4, 0, 0.6, 0.35, 0.25, 1, 0.12, 0, 0, 0, 1, 0.35, 1, 0.3, 0, 0],
    normal: [0.7, 0, 1, 0.6, 0.5, 1.6, 0.35, 0.15, 0, 0, 1.1, 0.5, 2, 0.55, 0, 0],
    hard: [1, 0, 2, 1.1, 0.97, 2.8, 0.95, 1, 0, 0, 1.3, 1, 3, 0.8, 0, 0],
    tool: [0.35, 0.9, 1.2, 0.8, 0.45, 2, 0.35, 0, 0, 0, 1.1, 0.55, 0, 0.45, 0, 0],
    speak: [0.62, 0, 0.8, 0.5, 0.6, 1.6, 0.3, 0.1, 0, 0, 1.15, 0.6, 0, 0.6, 0, 0],
    success: [0.04, 0, 0.6, 0.3, 0.3, 1, 0.2, 0, 0, 0, 1.3, 0.7, 0, 0.8, 0.6, 0],
    error: [0.2, 0, 0.2, 0.1, 0.05, 0.3, 0, 0, 0, 1, 0.7, 0.1, 0, 0, 0, 1]
  };
  var WAKE_MS = 700;
  var DONE_MS = 1800;
  var ERROR_MS = 2600;
  function resolveOrbState(i) {
    if (i.now - i.errorAt < ERROR_MS) return "error";
    if (i.now - i.wakeAt < WAKE_MS) return "wake";
    if (i.phase === "thinking") return i.tools > 0 ? "tool" : i.effort;
    if (i.phase === "speaking") return "speak";
    if (i.now - i.doneAt < DONE_MS) return "success";
    return i.phase === "listening" ? "listen" : "idle";
  }
  var OrbParams = class {
    constructor(tau = 0.32) {
      this.tau = tau;
    }
    tau;
    v = Float32Array.from(ORB_PARAMS.idle);
    step(state, dt) {
      const target = ORB_PARAMS[state];
      const k = 1 - Math.exp(-Math.max(0, Math.min(dt, 0.25)) / this.tau);
      for (let j = 0; j < this.v.length; j++) this.v[j] += (target[j] - this.v[j]) * k;
      return this.v;
    }
    get(name) {
      return this.v[PARAM_INDEX[name]];
    }
  };
  var DEMO_TOUR = [
    ["idle", 2.6],
    ["wake", 1.6],
    ["listen", 2.6],
    ["easy", 2.4],
    ["normal", 2.4],
    ["hard", 3.2],
    ["tool", 2.6],
    ["speak", 3],
    ["success", 1.8],
    ["error", 2]
  ];
  var TOUR_S = DEMO_TOUR.reduce((a, [, d]) => a + d, 0);

  // ../voice-test/web/src/spoken.ts
  var Spoken = class {
    /** show adds text to the answer. aloud: whether the voice is on here; without it the text shows as it is written. */
    constructor(show, aloud) {
      this.show = show;
      this.aloud = aloud;
    }
    show;
    aloud;
    written = "";
    waiting = [];
    came = false;
    late = 0;
    /** Whether this ARCON sends the words with the sound. An older one does not; then the text shows as it is written. */
    able = false;
    /** The user said something new. */
    begin() {
      this.drop();
      this.came = false;
    }
    /** The answer as it is being written, some seconds ahead of the voice. */
    write(text) {
      if (!this.aloud() || !this.able) this.show(text);
      else this.written += text;
    }
    /** Words of the sound that begins now, with the thousandths of a second until each. */
    words(list) {
      if (!this.aloud()) return;
      if (!this.able) {
        this.able = true;
        return;
      }
      this.came = true;
      this.written = "";
      clearTimeout(this.late);
      this.flush();
      for (const [word, after] of list) {
        if (after < 20) {
          this.show(`${word} `);
          continue;
        }
        const id = window.setTimeout(() => {
          this.waiting.shift();
          this.show(`${word} `);
        }, after);
        this.waiting.push([word, id]);
      }
    }
    /** All is written. If no voice comes, for example because it failed, the text is shown anyway. */
    ended() {
      clearTimeout(this.late);
      this.late = window.setTimeout(() => {
        if (!this.came && this.written) {
          this.show(this.written);
          this.written = "";
        }
      }, 6e3);
    }
    /** The voice has finished: what is still waiting was said. */
    flush() {
      const rest = this.waiting;
      this.waiting = [];
      for (const [word, id] of rest) {
        clearTimeout(id);
        this.show(`${word} `);
      }
    }
    /** The user cut in. */
    drop() {
      for (const [, id] of this.waiting) clearTimeout(id);
      this.waiting = [];
      this.written = "";
      clearTimeout(this.late);
    }
  };

  // ui/src/line.ts
  var Line = class {
    constructor(speaker, heard, lost, test, ears) {
      this.speaker = speaker;
      this.heard = heard;
      this.lost = lost;
      this.test = test;
      this.ears = ears;
    }
    speaker;
    heard;
    lost;
    test;
    ears;
    spoken = localStorage.getItem("arcon-voice") !== "off";
    mic = null;
    device = "";
    // "phone": what they say without naming a device is for the phone
    clear;
    // the phone: how much of the sound was the microphone as it is, in percent
    locked = false;
    // the phone is locked, so maybe somebody else holds it: ARCON does only what is fine for anybody
    peer = null;
    room = null;
    // the microphone without the filters that take music for noise, while ARCON listens to a song
    audio = null;
    hears = null;
    says = null;
    channel = null;
    ping = 0;
    samples = new Uint8Array(512);
    get up() {
      return this.channel?.readyState === "open";
    }
    get listening() {
      return !!this.mic?.getAudioTracks()[0]?.enabled;
    }
    /** How loud the user and ARCON are, 0 to 1. */
    get user() {
      return this.listening ? this.level(this.hears) : 0;
    }
    get arcon() {
      return this.level(this.says);
    }
    /** quiet: without "ARCON online", because the line was only renewed. */
    async open(voice, quiet, muted2, named) {
      this.close();
      this.audio = new AudioContext();
      let blocked = false;
      try {
        this.mic = await (this.ears?.() ?? navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }));
        this.mic.getAudioTracks()[0].enabled = !muted2;
        this.hears = this.meter(this.mic);
      } catch {
        blocked = true;
      }
      try {
        const input = this.mic ?? this.audio.createMediaStreamDestination().stream;
        const peer = this.peer = new RTCPeerConnection();
        peer.addTransceiver(input.getAudioTracks()[0], { direction: "sendrecv", streams: [input] });
        peer.ontrack = (e) => {
          const stream = e.streams[0] ?? new MediaStream([e.track]);
          this.speaker.srcObject = stream;
          void this.speaker.play().catch(console.error);
          this.says = this.meter(stream);
        };
        const channel = this.channel = peer.createDataChannel("chat", { ordered: true });
        channel.onmessage = (e) => this.read(e.data);
        const opened = new Promise((done) => {
          channel.onopen = () => done();
        });
        peer.onconnectionstatechange = () => {
          if (peer === this.peer && ["failed", "closed"].includes(peer.connectionState)) this.drop();
        };
        channel.onclose = () => {
          if (peer === this.peer) this.drop();
        };
        await peer.setLocalDescription(await peer.createOffer());
        if (peer.iceGatheringState !== "complete") {
          await new Promise((done) => {
            peer.onicegatheringstatechange = () => peer.iceGatheringState === "complete" && done();
            setTimeout(done, 2e3);
          });
        }
        const answer2 = await fetch("/api/offer", {
          method: "POST",
          body: JSON.stringify({ sdp: peer.localDescription.sdp, type: "offer", request_data: { voice, named, quiet: quiet || !this.spoken, ...this.device && { device: this.device }, ...this.locked && { locked: true }, ...this.test && { test: "app", here: true } } })
        });
        if (!answer2.ok) throw new Error(`ARCON answered ${answer2.status}`);
        await peer.setRemoteDescription(await answer2.json());
        await Promise.race([opened, new Promise((_, no) => setTimeout(() => no(new Error("No answer")), 15e3))]);
        let seconds = 0;
        this.ping = window.setInterval(() => {
          if (!this.up) return;
          channel.send(`ping: ${Date.now()}`);
          if (++seconds % 30 === 0) void this.quality();
        }, 1e3);
        if (quiet && this.spoken) this.tell("quiet", false);
        return blocked ? "no mic" : "up";
      } catch (e) {
        console.warn(String(e));
        this.close();
        return "down";
      }
    }
    close() {
      clearInterval(this.ping);
      this.room?.getTracks().forEach((t) => t.stop());
      const old = this.peer;
      this.peer = this.channel = this.room = null;
      old?.close();
      this.mic?.getTracks().forEach((t) => t.stop());
      void this.audio?.close();
      this.mic = this.audio = this.hears = this.says = null;
    }
    /** How good the way home is, for ARCON's log: how much of the sound was lost, and how long it takes. */
    async quality() {
      if (!this.peer || !this.up) return;
      let lost = 0, delay = 0, sent = 0;
      (await this.peer.getStats()).forEach((s) => {
        if (s.type === "remote-inbound-rtp" && s.kind === "audio") {
          lost = s.packetsLost ?? 0;
          delay = Math.round((s.roundTripTime ?? 0) * 1e3);
        }
        if (s.type === "outbound-rtp" && s.kind === "audio") sent = s.packetsSent ?? 0;
      });
      if (sent) this.tell("way", { lost, sent, delay, ...this.clear && { clear: this.clear() } });
    }
    drop() {
      this.close();
      this.lost();
    }
    mute(muted2) {
      const track = this.mic?.getAudioTracks()[0];
      if (track) track.enabled = !muted2;
      if (muted2) void this.hearRoom(false);
    }
    speak(aloud) {
      this.spoken = aloud;
      localStorage.setItem("arcon-voice", aloud ? "on" : "off");
      this.tell("quiet", !aloud);
    }
    say(content) {
      this.send("send-text", { content, options: { run_immediately: true, audio_response: true } });
    }
    tell(what, value = true) {
      this.send("client-message", { t: what, d: value });
    }
    /** "What song is this?": send the plain sound of the room for a few seconds. */
    async hearRoom(on) {
      const sender = this.peer?.getSenders().find((s) => s.track?.kind === "audio");
      const usual = this.mic?.getAudioTracks()[0];
      if (!sender || !usual) return;
      try {
        if (on && !this.room && usual.enabled) {
          this.room = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
          await sender.replaceTrack(this.room.getAudioTracks()[0]);
        } else if (!on && this.room) {
          await sender.replaceTrack(usual);
          this.room.getTracks().forEach((t) => t.stop());
          this.room = null;
        }
      } catch {
        this.room = null;
      }
    }
    read(raw) {
      let m;
      try {
        m = JSON.parse(raw);
      } catch {
        return;
      }
      if (m.label === "rtvi-ai" && m.type) this.heard({ type: m.type, data: m.data ?? {} });
    }
    send(type, data) {
      if (this.up) this.channel.send(JSON.stringify({ label: "rtvi-ai", id: crypto.randomUUID(), type, data }));
    }
    meter(stream) {
      const node = this.audio.createAnalyser();
      node.fftSize = 512;
      this.audio.createMediaStreamSource(stream).connect(node);
      return node;
    }
    level(node) {
      if (!node) return 0;
      node.getByteTimeDomainData(this.samples);
      let sum = 0;
      for (const s of this.samples) sum += ((s - 128) / 128) ** 2;
      return Math.min(1, Math.sqrt(sum / this.samples.length) * 5);
    }
  };

  // ../voice-test/web/src/neuralOrb.ts
  var TAU = Math.PI * 2;
  var LOOP_S = 24.2;
  var REF_GRAIN_DENSITY = 288e3 / (1080 * 1080);
  var REF_DUST_DENSITY = 12e3 / (1080 * 1080);
  var GRAIN_VS = `#version 300 es
precision highp float;
layout(location=0) in vec4 a0;
layout(location=1) in vec4 a1;
layout(location=2) in vec4 a2;
uniform int uKind;            // 0 grains, 1 dust, 2 embers
uniform float uTh, uPhi, uYaw, uPitch, uRingAng, uSwirl, uTime, uVl, uAmp, uWk, uBreathe;
uniform float uMorph, uRing, uHeat, uBright, uRipple, uScatter, uEnergy, uFlush, uEmber, uEmberPhase;
uniform float uR, uGain, uPS;
uniform vec2 uC, uRes;
out vec4 vW;

const float TAU = 6.28318530718;
const float PI = 3.14159265359;

float sstep(float x) { x = clamp(x, 0.0, 1.0); return x * x * x * (x * (6.0 * x - 15.0) + 10.0); }

vec3 rot(vec3 p, float yaw, float pitch) {
  float x1 = p.x * cos(yaw) + p.z * sin(yaw);
  float z1 = -p.x * sin(yaw) + p.z * cos(yaw);
  float y2 = p.y * cos(pitch) - z1 * sin(pitch);
  float z2 = p.y * sin(pitch) + z1 * cos(pitch);
  return vec3(x1, y2, z2);
}

// coherent fold: flatten into a sail, twist, curl into a crescent, sweep
vec3 warp(vec3 p, float phi, float T, float th) {
  float ax = cos(th * 2.0 + 0.6), az = sin(th * 2.0 + 0.6);
  float d = p.x * ax + p.z * az;
  float k = 1.0 - 0.5 * T;
  float x = p.x - d * ax * (1.0 - k), y = p.y, z = p.z - d * az * (1.0 - k);
  float a = T * (2.6 * y + 1.1 * sin(phi + 1.8 * x));
  float ca = cos(a), sa = sin(a);
  float x2 = x * ca + z * sa; z = -x * sa + z * ca; x = x2;
  float b = T * (1.5 * sin(phi + 1.4 * y) + 0.9 * x);
  float cb = cos(b), sb = sin(b);
  x2 = x * cb - y * sb; y = x * sb + y * cb; x = x2;
  x = x + T * 0.42 * sin(1.3 * y + phi + 0.7 * z);
  y = y + T * 0.22 * sin(1.1 * z - phi + x);
  z = z + T * 0.42 * sin(1.2 * x + phi * 2.0 + 0.5);
  return vec3(x, y, z);
}

vec3 scatterf(vec3 p, float phi, float s) {
  float dx = sin(3.1 * p.y + 1.7 * p.z + phi) + 0.5 * sin(7.3 * p.z - 5.1 * p.x + 2.0 * phi);
  float dy = sin(2.7 * p.z + 2.3 * p.x - phi) + 0.5 * sin(6.7 * p.x + 4.3 * p.y - phi);
  float dz = sin(3.3 * p.x + 1.9 * p.y + 0.5 * phi) + 0.5 * sin(5.9 * p.y - 6.1 * p.z + phi);
  return p + s * 0.22 * vec3(dx, dy, dz);
}

void place(vec3 P, float w) {
  float pp = 3.4 / (3.4 - P.z);
  vec2 s = uC + P.xy * uR * pp;
  gl_Position = vec4(s.x / uRes.x * 2.0 - 1.0, 1.0 - s.y / uRes.y * 2.0, 0.0, 1.0);
  gl_PointSize = uPS;
  if (w <= 0.0) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
}

void main() {
  float th = uTh;
  if (uKind == 1) {               // drifting dust inside the cloud
    float dr = a0.x, dth = a0.y, dph = a0.z, dsp = a0.w;
    float ph = dph + dsp * th * 2.0;
    vec3 P = rot(vec3(dr * sin(dth) * cos(ph), dr * cos(dth), dr * sin(dth) * sin(ph)), uYaw, uPitch);
    float w = (0.12 + 0.12 * uAmp) * uBright * uGain;
    vW = vec4(w, 0.0, 0.0, 0.0);
    place(P, w);
    return;
  }
  if (uKind == 2) {               // embers flung out of a molten core
    float dth = a0.y, dph = a0.z, eph = a1.x, ereach = a1.y;
    float u = fract(eph + uEmberPhase);
    float er = 0.2 + u * ereach * (0.55 + 0.35 * uEmber);
    vec3 P = rot(vec3(sin(dth) * cos(dph) * er, cos(dth) * er - u * u * 0.25, sin(dth) * sin(dph) * er), uYaw * 0.5, uPitch);
    float w = uEmber * pow(4.0 * u * (1.0 - u), 1.2) * pow(1.0 - u, 0.5) * 0.9 * uGain;
    vW = vec4(w, 0.0, 0.0, 0.0);
    place(P, w);
    return;
  }
  vec3 bd = a0.xyz;
  float bdep = a0.w, pbright = a1.x, lag = a1.y, lagw = a1.z, s0 = a1.w;
  float even = a2.x, rdelay = a2.y, vv = a2.z, uu = a2.w;
  float T = uMorph;
  float ripple = uRipple * (0.25 + uVl);
  float nzb = 0.10 * sin(2.1 * bd.x + 1.3 * bd.y + th * 3.0) * cos(1.7 * bd.z - 2.0 * th * 3.0)
    + 0.065 * sin(3.3 * bd.y - 2.2 * bd.z + 2.0 * th * 4.0 + 1.0)
    + 0.045 * sin(4.1 * bd.z + 2.7 * bd.x - 3.0 * th * 3.0)
    + 0.10 * (1.0 - 0.6 * T) * cos(5.0 * atan(bd.z, bd.x) + 2.0 * th + 1.3 * bd.y) * (1.0 - bd.y * bd.y)
    + 0.04 * (1.0 - 0.6 * T) * cos(3.0 * acos(clamp(bd.y, -1.0, 1.0)) - th)
    + ripple * 0.05 * sin(6.0 * bd.y + 4.0 * bd.x + uTime * 9.0)
    + ripple * 0.03 * sin(8.0 * bd.z - 5.0 * bd.y - uTime * 12.0);
  if (uWk >= 0.0) nzb += 0.12 * sin(PI * uWk) * sin(10.0 * bd.y - uWk * 20.0);
  float br = 0.86 * (1.0 + nzb + 0.02 * uBreathe + 0.06 * uAmp) * (1.0 - bdep);
  vec3 p = bd * br;
  float phi = uPhi - lag * (0.12 + 0.55 * T);       // lagging grains trail behind as streaks
  p = warp(p, phi, T * (0.85 + 0.3 * lagw), th);
  if (uScatter > 0.001) p = scatterf(p, uPhi, uScatter * (0.45 + 0.9 * lagw));
  // tool: the dust gathers into two counter-rotating gyroscope rings
  float ri = sstep(uRing * 1.5 - rdelay * 0.5);
  if (uRing > 0.001) {
    float ang = TAU * s0 + uRingAng * (even > 0.5 ? 1.0 : -1.0) - lag * 0.6;
    float rr = 1.08 + 0.035 * vv;
    vec3 g = even > 0.5 ? vec3(rr * cos(ang), 0.025 * uu, rr * sin(ang)) : vec3(rr * cos(ang), rr * sin(ang), 0.025 * uu);
    p = mix(p, g, ri);
  }
  vec3 P = rot(p, uYaw, uPitch);
  float depth = clamp((P.z + 1.2) / 2.4, 0.0, 1.0);
  // light from the upper left: warm lit side, crimson rim on the shadow side
  vec3 n = rot(bd, uYaw, uPitch);
  float lit = clamp(-0.55 * n.x - 0.5 * n.y + 0.67 * n.z, 0.0, 1.0);
  float shadow = clamp(0.6 * n.x + 0.45 * n.y - 0.2 * n.z, 0.0, 1.0) * pow(max(0.0, 1.0 - abs(n.z)), 1.5);
  float solid = 1.0 - 0.65 * T;
  float w = (0.05 + 0.75 * pow(lit, 1.4) * solid + 0.35 * depth * depth * (1.0 - solid)) * (0.55 + 0.45 * pbright);
  w *= (1.0 - 0.55 * lag * T) * uBright * (1.0 + 0.5 * uAmp + 0.35 * uHeat) * 0.62;
  // amber swirl through the core as Ultron works, or a flush over the whole surface
  float en = uEnergy * (1.0 + 0.8 * uAmp);
  float r_ = length(P.xy), a_ = atan(P.y, P.x);
  float arms = 0.5 + 0.5 * cos(2.0 * a_ + 5.5 * r_ - TAU * uSwirl + 0.8 * sin(3.0 * r_ - th));
  float ew = en * exp(-pow(r_ / (0.62 + 0.18 * T), 2.0)) * arms * arms * arms * (0.35 + 0.65 * depth);
  ew += uFlush * (0.25 + 0.75 * lit) * (0.5 + 0.5 * sin(4.0 * bd.y - 3.0 * bd.x + 6.0 * th));
  ew *= (0.55 + 0.45 * pbright) * 1.6 * (1.0 - 0.4 * lag * T);
  float rim = (shadow * 0.55 + 0.25 * pow(max(0.0, 1.0 - abs(n.z)), 5.0)) * (1.0 - ri) * (1.0 + 1.5 * ripple) * 0.5;
  vW = vec4(w, 0.0, rim, ew) * uGain;
  place(P, 1.0);
}`;
  var ADD_FS = `#version 300 es
precision highp float;
in vec4 vW;
out vec4 o;
void main() { o = vW; }`;
  var POINT_VS = `#version 300 es
precision highp float;
layout(location=0) in vec4 a;
uniform vec2 uRes;
uniform float uPS;
out vec4 vW;
void main() {
  gl_Position = vec4(a.x / uRes.x * 2.0 - 1.0, 1.0 - a.y / uRes.y * 2.0, 0.0, 1.0);
  gl_PointSize = uPS;
  vW = vec4(a.z, a.w, 0.0, 0.0);
}`;
  var QUAD_VS = `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  vUv = p;
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;
  var COPY_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uT;
out vec4 o;
void main() { o = texture(uT, vUv); }`;
  var BLUR_FS = `#version 300 es
precision highp float;
in vec2 vUv;
uniform sampler2D uT;
uniform vec2 uDir;     // one texel step along the blur axis
uniform float uSigma;  // in texels
out vec4 o;
void main() {
  float step = max(1.0, uSigma / 3.0);
  vec4 acc = vec4(0.0);
  float tot = 0.0;
  for (int i = -7; i <= 7; i++) {
    float x = float(i) * step;
    float w = exp(-0.5 * x * x / (uSigma * uSigma));
    acc += texture(uT, vUv + uDir * x) * w;
    tot += w;
  }
  o = acc / tot;
}`;
  var COMPOSITE_FS = `#version 300 es
precision highp float;
uniform sampler2D uA, uM, uW;
uniform vec2 uRes, uC;
uniform float uR, uSC, uHeat, uCore, uBreathe, uAmp, uGlitch, uTime, uWakeU, uDoneU;
uniform vec2 uHue;     // cos / sin of the hue turn toward the accent colour
out vec4 o;

vec3 ramp(float v) {
  const vec3 c0 = vec3(0.0), c1 = vec3(70.0, 3.0, 6.0), c2 = vec3(190.0, 16.0, 18.0),
             c3 = vec3(255.0, 60.0, 40.0), c4 = vec3(255.0, 150.0, 110.0), c5 = vec3(255.0, 238.0, 228.0);
  if (v < 0.18) return mix(c0, c1, v / 0.18);
  if (v < 0.42) return mix(c1, c2, (v - 0.18) / 0.24);
  if (v < 0.68) return mix(c2, c3, (v - 0.42) / 0.26);
  if (v < 0.86) return mix(c3, c4, (v - 0.68) / 0.18);
  return mix(c4, c5, clamp((v - 0.86) / 0.14, 0.0, 1.0));
}

float sstep(float x) { x = clamp(x, 0.0, 1.0); return x * x * x * (x * (6.0 * x - 15.0) + 10.0); }

float shockAt(float d, float imp, float strength) {
  if (imp < 0.0 || imp > 1.0) return 0.0;
  float rad = (1.0 + 1.4 * sstep(imp)) * uR;
  float dd = d - rad;
  float wdt = 6.0 * uSC + 20.0 * uSC * imp;
  return strength * pow(1.0 - imp, 1.5) * exp(-(dd / wdt) * (dd / wdt));
}

// p in top-left pixel coordinates
vec3 colorAt(vec2 p) {
  vec2 uv = vec2(p.x, uRes.y - p.y) / uRes;
  vec4 A = texture(uA, uv), M = texture(uM, uv), W = texture(uW, uv);
  float I = 1.3 * A.r + 0.45 * M.r + 3.0 * A.g + 4.0 * M.g + 0.08 * (W.r + W.g);
  vec2 d = p - uC;
  float rr2 = dot(d, d) / (uR * uR);
  I += (0.12 + 0.6 * uCore + 0.06 * uBreathe) * exp(-rr2 / (0.010 + 0.008 * uHeat)) * 2.6;
  I += (0.2 + 0.4 * uCore) * exp(-rr2 / 0.35) * 0.9;
  float v = 1.0 - exp(-I * 0.55 * (1.0 + 1.3 * uHeat));
  vec3 rgb = ramp(v);
  float rimI = A.b * 1.4 + M.b * 3.0;
  rgb += (1.0 - exp(-rimI * 0.35)) * vec3(205.0, 18.0, 42.0);
  float eI = A.a * 2.2 + M.a * 1.8;
  rgb += (1.0 - exp(-eI * 0.45)) * vec3(255.0, 165.0, 55.0);
  rgb += (1.0 - exp(-eI * 0.10)) * vec3(120.0, 110.0, 80.0);
  float dist = sqrt(dot(d, d));
  rgb += (shockAt(dist, uWakeU, 1.0) + shockAt(dist, uDoneU, 1.3)) * vec3(255.0, 110.0, 90.0);
  float haze = exp(-rr2 / 2.4);
  rgb += vec3(28.0 * haze * (1.0 + 0.6 * uAmp + 0.8 * uHeat), 2.0 * haze + 6.0 * uHeat * haze, 4.0 * haze);
  return rgb;
}

void main() {
  vec2 p = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y);
  vec3 rgb;
  float gl = uGlitch;
  if (gl > 0.01) {
    // error: glitch bands, colour split, flicker
    float shift = (sin(p.y / (37.0 * uSC) + uTime * 5.0) * 0.6 + sin(p.y / (11.0 * uSC) - uTime * 3.0) * 0.4) * 10.0 * uSC * gl;
    vec2 q = vec2(p.x + shift, p.y);
    rgb = colorAt(q);
    rgb.r = colorAt(q - vec2(floor(gl * 4.0 * uSC + 0.5), 0.0)).r;
    rgb *= 1.0 - gl * (0.22 + 0.06 * sin(uTime * 6.0));
    float grey = (rgb.r + rgb.g + rgb.b) / 3.0;
    rgb = rgb * (1.0 - 0.3 * gl) + grey * vec3(1.1, 0.35, 0.45) * 0.3 * gl;
  } else {
    rgb = colorAt(p);
  }
  vec3 c = clamp(rgb / 255.0, 0.0, 1.0);
  if (uHue.y != 0.0) {  // turn the hue toward the accent (YIQ rotation), keeping brightness
    mat3 toYiq = mat3(0.299, 0.596, 0.211, 0.587, -0.274, -0.523, 0.114, -0.322, 0.312);
    mat3 toRgb = mat3(1.0, 1.0, 1.0, 0.956, -0.272, -1.106, 0.621, -0.647, 1.703);
    vec3 yiq = toYiq * c;
    yiq.yz = vec2(yiq.y * uHue.x - yiq.z * uHue.y, yiq.y * uHue.y + yiq.z * uHue.x);
    c = clamp(toRgb * yiq, 0.0, 1.0);
  }
  float a = max(c.r, max(c.g, c.b));
  o = vec4(c, a);     // premultiplied: glow lies over the HUD
}`;
  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a = a + 1831565813 >>> 0;
      let t = a;
      t = Math.imul(t ^ t >>> 15, t | 1);
      t ^= t + Math.imul(t ^ t >>> 7, t | 61);
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }
  function gauss(rnd) {
    const u = Math.max(1e-9, rnd());
    return Math.sqrt(-2 * Math.log(u)) * Math.cos(TAU * rnd());
  }
  var smooth = (x) => {
    x = Math.min(1, Math.max(0, x));
    return x * x * x * (x * (6 * x - 15) + 10);
  };
  function hueAngle(hex) {
    const n = parseInt(hex.replace("#", "").slice(0, 6), 16);
    const r = (n >> 16 & 255) / 255, g = (n >> 8 & 255) / 255, b = (n & 255) / 255;
    const i = 0.596 * r - 0.274 * g - 0.322 * b;
    const q = 0.211 * r - 0.523 * g + 0.312 * b;
    return Math.atan2(q, i);
  }
  var ULTRON_RED_HUE = hueAngle("#ff2a1f");
  function makeWeb(rnd) {
    const NN = 230;
    const pos = new Float32Array(NN * 3);
    for (let i = 0; i < NN; i++) {
      const r = 0.25 + 0.72 * Math.pow(rnd(), 0.6);
      const th = Math.acos(rnd() * 2 - 1), ph = rnd() * TAU;
      pos.set([r * Math.sin(th) * Math.cos(ph), r * Math.cos(th), r * Math.sin(th) * Math.sin(ph)], i * 3);
    }
    const seen = /* @__PURE__ */ new Set();
    const edges = [];
    for (let i = 0; i < NN; i++) {
      const near2 = [];
      for (let j = 0; j < NN; j++) {
        if (j === i) continue;
        near2.push([Math.hypot(pos[j * 3] - pos[i * 3], pos[j * 3 + 1] - pos[i * 3 + 1], pos[j * 3 + 2] - pos[i * 3 + 2]), j]);
      }
      near2.sort((a, b) => a[0] - b[0]);
      for (const [d, j] of near2.slice(0, 3)) {
        const key = Math.min(i, j) * NN + Math.max(i, j);
        if (d < 0.45 && !seen.has(key)) {
          seen.add(key);
          edges.push(Math.min(i, j), Math.max(i, j));
        }
      }
    }
    const NE = edges.length / 2;
    const f = (g) => Float32Array.from({ length: NE }, g);
    return {
      NN,
      NE,
      pos,
      edges: Uint16Array.from(edges),
      off: f(rnd),
      spd: f(() => 1 + Math.floor(rnd() * 3)),
      rank: f(rnd),
      bend: f(() => gauss(rnd) * 0.18),
      dir: f(() => rnd() < 0.5 ? 0 : 1),
      seed: Float32Array.from({ length: NN }, () => rnd() * TAU),
      jit: Float32Array.from({ length: NN * 3 }, () => gauss(rnd))
    };
  }
  function rot3(x, y, z, yaw, pitch) {
    const x1 = x * Math.cos(yaw) + z * Math.sin(yaw);
    const z1 = -x * Math.sin(yaw) + z * Math.cos(yaw);
    return [x1, y * Math.cos(pitch) - z1 * Math.sin(pitch), y * Math.sin(pitch) + z1 * Math.cos(pitch)];
  }
  function warp3(x, y, z, phi, T, th) {
    if (T < 1e-4) return [x, y, z];
    const ax = Math.cos(th * 2 + 0.6), az = Math.sin(th * 2 + 0.6);
    const d = x * ax + z * az, k = 1 - 0.5 * T;
    x -= d * ax * (1 - k);
    z -= d * az * (1 - k);
    const a = T * (2.6 * y + 1.1 * Math.sin(phi + 1.8 * x));
    [x, z] = [x * Math.cos(a) + z * Math.sin(a), -x * Math.sin(a) + z * Math.cos(a)];
    const b = T * (1.5 * Math.sin(phi + 1.4 * y) + 0.9 * x);
    [x, y] = [x * Math.cos(b) - y * Math.sin(b), x * Math.sin(b) + y * Math.cos(b)];
    x += T * 0.42 * Math.sin(1.3 * y + phi + 0.7 * z);
    y += T * 0.22 * Math.sin(1.1 * z - phi + x);
    z += T * 0.42 * Math.sin(1.2 * x + phi * 2 + 0.5);
    return [x, y, z];
  }
  function scatter3(x, y, z, phi, s) {
    const dx = Math.sin(3.1 * y + 1.7 * z + phi) + 0.5 * Math.sin(7.3 * z - 5.1 * x + 2 * phi);
    const dy = Math.sin(2.7 * z + 2.3 * x - phi) + 0.5 * Math.sin(6.7 * x + 4.3 * y - phi);
    const dz = Math.sin(3.3 * x + 1.9 * y + 0.5 * phi) + 0.5 * Math.sin(5.9 * y - 6.1 * z + phi);
    return [x + s * 0.22 * dx, y + s * 0.22 * dy, z + s * 0.22 * dz];
  }
  var NeuralOrb = class _NeuralOrb {
    gl;
    grainProg;
    pointProg;
    copyProg;
    blurProg;
    compProg;
    grainVao;
    dustVao;
    pointVao;
    quadVao;
    pointBuf;
    pointData = new Float32Array(4 * 12e4);
    nGrains;
    nDust;
    targets = {};
    size = 0;
    web = makeWeb(mulberry32(7));
    uni = /* @__PURE__ */ new Map();
    // integrated phases (radians or cycles), so speeds can change smoothly
    yaw = 0;
    field = 0;
    pulse = 0;
    ringspin = 0;
    swirl = 0;
    lost = false;
    /** Make the renderer, or return null if this browser can't run it. */
    static create(canvas, grains = 96e3) {
      const open = (c) => {
        const gl = c.getContext("webgl2", { premultipliedAlpha: true, alpha: true, antialias: false });
        return gl && gl.getExtension("EXT_color_buffer_float") ? gl : null;
      };
      try {
        const scratch = document.createElement("canvas");
        scratch.width = scratch.height = 64;
        const sgl = open(scratch);
        if (!sgl) return null;
        const probe = new _NeuralOrb(scratch, sgl, 64);
        probe.target("probe", 8, 8);
        probe.dispose();
        sgl.getExtension("WEBGL_lose_context")?.loseContext();
        const gl = open(canvas);
        return gl ? new _NeuralOrb(canvas, gl, grains) : null;
      } catch (e) {
        console.warn("[ultron] neural orb unavailable:", e.message);
        return null;
      }
    }
    constructor(canvas, gl, grains) {
      this.gl = gl;
      canvas.addEventListener("webglcontextlost", () => {
        this.lost = true;
      });
      this.grainProg = this.program(GRAIN_VS, ADD_FS);
      this.pointProg = this.program(POINT_VS, ADD_FS);
      this.copyProg = this.program(QUAD_VS, COPY_FS);
      this.blurProg = this.program(QUAD_VS, BLUR_FS);
      this.compProg = this.program(QUAD_VS, COMPOSITE_FS);
      const rnd = mulberry32(11);
      this.nGrains = grains;
      const g = new Float32Array(grains * 12);
      for (let i = 0; i < grains; i++) {
        let x = gauss(rnd), y = gauss(rnd), z = gauss(rnd);
        const l = Math.hypot(x, y, z) || 1;
        x /= l;
        y /= l;
        z /= l;
        g.set([
          x,
          y,
          z,
          Math.pow(rnd(), 3) * 0.1,
          Math.pow(rnd(), 2) * 0.9 + 0.1,
          Math.pow(rnd(), 3),
          rnd(),
          rnd(),
          i % 2 === 0 ? 1 : 0,
          rnd(),
          gauss(rnd),
          gauss(rnd)
        ], i * 12);
      }
      this.grainVao = this.vao(g, [4, 4, 4]);
      this.nDust = Math.round(grains / 24);
      const d = new Float32Array(this.nDust * 12);
      for (let i = 0; i < this.nDust; i++) {
        d.set([
          Math.sqrt(rnd()),
          Math.acos(rnd() * 2 - 1),
          rnd() * TAU,
          rnd() < 0.5 ? -1 : 1,
          rnd(),
          0.6 + rnd() * 1.1,
          0,
          0,
          0,
          0,
          0,
          0
        ], i * 12);
      }
      this.dustVao = this.vao(d, [4, 4, 4]);
      this.pointBuf = gl.createBuffer();
      this.pointVao = gl.createVertexArray();
      gl.bindVertexArray(this.pointVao);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.pointData.byteLength, gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 16, 0);
      this.quadVao = gl.createVertexArray();
      gl.bindVertexArray(null);
    }
    get contextLost() {
      return this.lost || this.gl.isContextLost();
    }
    program(vs, fs) {
      const gl = this.gl;
      const sh = (type, src) => {
        const s = gl.createShader(type);
        gl.shaderSource(s, src);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || "shader");
        return s;
      };
      const p = gl.createProgram();
      gl.attachShader(p, sh(gl.VERTEX_SHADER, vs));
      gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs));
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "link");
      return p;
    }
    vao(data, sizes) {
      const gl = this.gl;
      const v = gl.createVertexArray();
      gl.bindVertexArray(v);
      const b = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      const stride = sizes.reduce((a, s) => a + s, 0) * 4;
      let off = 0;
      sizes.forEach((s, i) => {
        gl.enableVertexAttribArray(i);
        gl.vertexAttribPointer(i, s, gl.FLOAT, false, stride, off);
        off += s * 4;
      });
      gl.bindVertexArray(null);
      return v;
    }
    u(p, name) {
      let m = this.uni.get(p);
      if (!m) this.uni.set(p, m = /* @__PURE__ */ new Map());
      if (!m.has(name)) m.set(name, this.gl.getUniformLocation(p, name));
      return m.get(name);
    }
    set(p, values) {
      const gl = this.gl;
      for (const [k, v] of Object.entries(values)) {
        const loc = this.u(p, k);
        if (Array.isArray(v)) gl.uniform2f(loc, v[0], v[1]);
        else gl.uniform1f(loc, v);
      }
    }
    target(name, w, h) {
      const gl = this.gl;
      const old = this.targets[name];
      if (old && old.w === w && old.h === h) return old;
      if (old) {
        gl.deleteFramebuffer(old.fb);
        gl.deleteTexture(old.tex);
      }
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error("float target unsupported");
      return this.targets[name] = { fb, tex, w, h };
    }
    pass(prog, src, dst, w, h) {
      const gl = this.gl;
      gl.bindFramebuffer(gl.FRAMEBUFFER, dst ? dst.fb : null);
      gl.viewport(0, 0, w, h);
      gl.useProgram(prog);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, src.tex);
      gl.uniform1i(this.u(prog, "uT"), 0);
      gl.bindVertexArray(this.quadVao);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    blur(src, tmp, dst, sigma) {
      const gl = this.gl;
      gl.useProgram(this.blurProg);
      this.set(this.blurProg, { uSigma: sigma, uDir: [1 / src.w, 0] });
      this.pass(this.blurProg, src, tmp, tmp.w, tmp.h);
      this.set(this.blurProg, { uSigma: sigma, uDir: [0, 1 / src.h] });
      this.pass(this.blurProg, tmp, dst, dst.w, dst.h);
    }
    /** Draw one frame into the canvas, which must be square and already sized in device pixels. */
    render(f) {
      const gl = this.gl;
      if (this.contextLost) return;
      const S = gl.drawingBufferWidth;
      if (S < 8) return;
      this.size = S;
      const SC = S / 1080;
      const P = f.params;
      const p = (k) => P[PARAM_INDEX[k]];
      const morph = p("morph"), ring = p("ring"), heat = p("heat");
      const dt = Math.min(Math.max(f.dt, 0), 0.1);
      this.yaw += p("spin") * 0.55 * dt;
      this.field += p("flow") * 0.32 * dt;
      this.pulse += p("pulse") * dt;
      this.ringspin += ring * 1.2 * dt;
      this.swirl += p("spin") * 0.3 * dt;
      const t = f.t;
      const th = TAU * t / LOOP_S;
      const amp = Math.min(1, Math.max(0, f.amp));
      const vl = Math.min(1, Math.max(0, f.listen));
      const breathe = Math.sin(10 * th);
      const wk = f.sinceWake >= 0 && f.sinceWake <= 0.6 ? f.sinceWake / 0.6 : -1;
      const pop = wk >= 0 ? Math.sin(Math.PI * wk) * 0.12 : 0;
      const sd = f.sinceDone;
      const flash = sd >= 0 && sd < 1.7 ? smooth(sd / 0.18) * Math.exp(-Math.max(0, sd - 0.18) / 0.35) : 0;
      const R = S * 0.24 * (1 + 0.02 * breathe + 0.1 * amp + pop + 0.04 * heat - 0.05 * flash);
      const C = S / 2;
      const pitch = 0.42 + 0.12 * Math.sin(th);
      const phi = TAU * this.field;
      const acc = this.target("acc", S, S);
      const h = Math.max(2, S >> 1), q = Math.max(1, S >> 2);
      const half = this.target("half", h, h), halfTmp = this.target("halfTmp", h, h), halfBlur = this.target("halfBlur", h, h);
      const quarter = this.target("quarter", q, q), quarterTmp = this.target("quarterTmp", q, q), quarterBlur = this.target("quarterBlur", q, q);
      gl.bindFramebuffer(gl.FRAMEBUFFER, acc.fb);
      gl.viewport(0, 0, S, S);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      const gp = this.grainProg;
      gl.useProgram(gp);
      this.set(gp, {
        uTh: th,
        uPhi: phi,
        uYaw: this.yaw,
        uPitch: pitch,
        uRingAng: this.ringspin * TAU,
        uSwirl: this.swirl,
        uTime: t,
        uVl: vl,
        uAmp: amp,
        uWk: wk,
        uBreathe: breathe,
        uMorph: morph,
        uRing: ring,
        uHeat: heat,
        uBright: p("bright"),
        uRipple: p("ripple"),
        uScatter: p("scatter"),
        uEnergy: p("energy"),
        uFlush: p("flush"),
        uEmber: p("ember"),
        uEmberPhase: 16 * t / LOOP_S,
        uR: R,
        uPS: 1,
        uC: [C, C],
        uRes: [S, S],
        uGain: REF_GRAIN_DENSITY / (this.nGrains / (S * S))
      });
      gl.uniform1i(this.u(gp, "uKind"), 0);
      gl.bindVertexArray(this.grainVao);
      gl.drawArrays(gl.POINTS, 0, this.nGrains);
      gl.bindVertexArray(this.dustVao);
      gl.uniform1i(this.u(gp, "uKind"), 1);
      this.set(gp, { uGain: REF_DUST_DENSITY / (this.nDust / (S * S)) });
      gl.drawArrays(gl.POINTS, 0, this.nDust);
      if (p("ember") > 0.01) {
        gl.uniform1i(this.u(gp, "uKind"), 2);
        this.set(gp, { uGain: Math.sqrt(12e3 / this.nDust) });
        gl.drawArrays(gl.POINTS, 0, this.nDust);
      }
      const n = this.buildWeb(f, { th, phi, pitch, R, C, S, amp, flash, morph, ring, heat });
      if (n > 0) {
        gl.useProgram(this.pointProg);
        this.set(this.pointProg, { uRes: [S, S], uPS: 1 });
        gl.bindVertexArray(this.pointVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, this.pointBuf);
        gl.bufferSubData(gl.ARRAY_BUFFER, 0, this.pointData, 0, n * 4);
        gl.drawArrays(gl.POINTS, 0, n);
      }
      gl.disable(gl.BLEND);
      this.pass(this.copyProg, acc, half, h, h);
      this.blur(half, halfTmp, halfBlur, 5.5 * SC / 2);
      this.pass(this.copyProg, half, quarter, q, q);
      this.blur(quarter, quarterTmp, quarterBlur, 10 * SC);
      const cp = this.compProg;
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, S, S);
      gl.useProgram(cp);
      const bind = (unit, tgt, name) => {
        gl.activeTexture(gl.TEXTURE0 + unit);
        gl.bindTexture(gl.TEXTURE_2D, tgt.tex);
        gl.uniform1i(this.u(cp, name), unit);
      };
      bind(0, acc, "uA");
      bind(1, halfBlur, "uM");
      bind(2, quarterBlur, "uW");
      const turn = hueAngle(f.accent) - ULTRON_RED_HUE;
      const isRed = Math.abs(Math.atan2(Math.sin(turn), Math.cos(turn))) < 0.05;
      this.set(cp, {
        uRes: [S, S],
        uC: [C, C],
        uR: R,
        uSC: SC,
        uHeat: heat,
        uBreathe: breathe,
        uAmp: amp,
        uCore: p("core") + 1.4 * amp + 2.5 * flash,
        uGlitch: p("glitch"),
        uTime: t,
        uWakeU: f.sinceWake >= 0 && f.sinceWake <= 0.9 ? f.sinceWake / 0.9 : -1,
        uDoneU: sd >= 0 && sd <= 0.9 ? sd / 0.9 : -1,
        uHue: isRed ? [1, 0] : [Math.cos(turn), Math.sin(turn)]
      });
      gl.bindVertexArray(this.quadVao);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.bindVertexArray(null);
    }
    /** Neurons, strands and firing synapses for this frame; returns the number of points written. */
    buildWeb(f, v) {
      const W = this.web;
      const P = f.params;
      const fire = P[PARAM_INDEX.fire], scatter = P[PARAM_INDEX.scatter];
      const { th, phi, pitch, R, C, S, amp, flash, morph, ring, heat } = v;
      const tau = f.stateAge;
      const settle = 0.07 * Math.exp(-tau / 0.55) * Math.sin(tau * 7.5);
      const sx = new Float32Array(W.NN), sy = new Float32Array(W.NN), dep = new Float32Array(W.NN);
      for (let i = 0; i < W.NN; i++) {
        const s = W.seed[i];
        const k = 0.72 + 0.1 * Math.max(morph, ring) + 0.04 * Math.sin(12 * th + s) + 0.05 * amp * Math.sin(66 * th + s * 2);
        let x = W.pos[i * 3] * k + 0.035 * Math.sin(th * 2 + s) + 0.02 * Math.sin(th * 5 + s * 3) + settle * W.jit[i * 3];
        let y = W.pos[i * 3 + 1] * k + 0.035 * Math.sin(th * 3 + s * 2) + 0.02 * Math.cos(th * 4 + s) + settle * W.jit[i * 3 + 1];
        let z = W.pos[i * 3 + 2] * k + 0.035 * Math.cos(th * 2 + s * 1.7) + settle * W.jit[i * 3 + 2];
        [x, y, z] = warp3(x, y, z, phi, morph, th);
        if (scatter > 1e-3) [x, y, z] = scatter3(x, y, z, phi, scatter * 0.8);
        const [X, Y, Z] = rot3(x, y, z, this.yaw, pitch);
        const pp = 3.4 / (3.4 - Z);
        sx[i] = C + X * R * pp;
        sy[i] = C + Y * R * pp;
        dep[i] = Math.min(1, Math.max(0, (Z + 1.2) / 2.4));
      }
      const vis = 0.35 + 0.65 * Math.max(morph, ring);
      const fireLevel = fire + 0.3 * amp + 0.8 * flash;
      const flashN = new Float32Array(W.NN);
      const out = this.pointData;
      const cap2 = out.length / 4;
      let n = 0;
      const put = (x, y, d, hot) => {
        if (n >= cap2 || x < 0 || y < 0 || x >= S || y >= S) return;
        out[n * 4] = x;
        out[n * 4 + 1] = y;
        out[n * 4 + 2] = d;
        out[n * 4 + 3] = hot;
        n++;
      };
      for (let e = 0; e < W.NE; e++) {
        let a = W.edges[e * 2], b = W.edges[e * 2 + 1];
        if (W.dir[e]) [a, b] = [b, a];
        const bend = W.bend[e] * (1 + 0.35 * Math.sin(th * 3 + e)) + settle * 0.6 * Math.sin(e * 1.7);
        const mx = (sx[a] + sx[b]) / 2 - (sy[b] - sy[a]) * bend;
        const my = (sy[a] + sy[b]) / 2 + (sx[b] - sx[a]) * bend;
        const L = Math.hypot(sx[b] - sx[a], sy[b] - sy[a]);
        const m = Math.max(8, Math.floor(L * 2));
        const d = (dep[a] + dep[b]) / 2;
        const ws = (0.05 + 0.16 * d * d) * (vis + 0.4 * amp + 0.3 * heat) * 2;
        for (let j = 0; j < m; j++) {
          const u = j / (m - 1);
          put((1 - u) ** 2 * sx[a] + 2 * (1 - u) * u * mx + u * u * sx[b], (1 - u) ** 2 * sy[a] + 2 * (1 - u) * u * my + u * u * sy[b], ws, 0);
        }
        const gate = smooth((fireLevel - W.rank[e]) * 3);
        if (gate > 0) {
          const head = (W.off[e] + W.spd[e] * this.pulse) % 1;
          const fadeHead = Math.pow(Math.sin(Math.PI * head), 0.6);
          const hw = gate * (0.6 + 1.4 * d) * 0.55 * (0.45 + 0.55 * vis) * (120 / m) * 0.5;
          for (let j = 0; j < m; j++) {
            const u = j / (m - 1);
            const tl = Math.min(1, Math.max(0, head - u * (0.18 + 0.1 * heat)));
            const fade = (1 - u) ** 2 * fadeHead;
            put((1 - tl) ** 2 * sx[a] + 2 * (1 - tl) * tl * mx + tl * tl * sx[b], (1 - tl) ** 2 * sy[a] + 2 * (1 - tl) * tl * my + tl * tl * sy[b], 0, fade * hw);
          }
          flashN[b] += gate * Math.exp(-(((1 - head) / 0.12) ** 2));
          flashN[a] += gate * 0.5 * Math.exp(-((head / 0.12) ** 2));
        }
      }
      for (let i = 0; i < W.NN; i++) {
        put(sx[i], sy[i], 0, 0.3 * (0.6 + 1.6 * dep[i] ** 2) * (1 + 2.5 * Math.min(1.5, flashN[i])) * vis);
      }
      return n;
    }
    dispose() {
      const gl = this.gl;
      for (const t of Object.values(this.targets)) {
        gl.deleteFramebuffer(t.fb);
        gl.deleteTexture(t.tex);
      }
      this.targets = {};
    }
  };

  // ui/src/web.ts
  var TAU2 = Math.PI * 2;
  var ICE = "220,239,255";
  var BLUE = "58,168,255";
  var SKY = "110,196,255";
  var AMBER = "255,180,84";
  var CORAL = "255,132,116";
  var clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  var mix = (a, b, t) => a + (b - a) * t;
  var $ = (id) => document.getElementById(id);
  var Web = class {
    /** Where the orb is now, and how big. */
    x = 0;
    y = 0;
    R = 0;
    /** Where it rests, as a part of the screen. */
    home = { x: 0.5, y: 0.4 };
    size = 1;
    held = null;
    // while the user drags it
    shade = 0.7;
    fine = { orb: 600, quiet: 256, sharp: 1.25, fps: 60, slow: 24 };
    // what the graphics chip has to do
    W = innerWidth;
    H = innerHeight;
    still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    c;
    light = $("light");
    oc = document.createElement("canvas");
    om = document.createElement("canvas");
    o2;
    orb;
    params = new OrbParams();
    nerves = {};
    g = {};
    box = "";
    blobs = {};
    look = "idle";
    lookAt = 0;
    wakeAt = -1e9;
    doneAt = -1e9;
    soft = null;
    constructor() {
      this.c = this.light.getContext("2d");
      this.oc.width = this.oc.height = 256;
      this.o2 = this.om.getContext("2d");
      this.orb = NeuralOrb.create(this.oc);
    }
    get u() {
      return Math.min(this.W * 0.86, this.H * 1.02) * this.size;
    }
    /** How far a nerve to the side reaches. */
    get far() {
      return Math.min(this.u * 0.43, this.W / 2 - 250);
    }
    fit() {
      this.W = innerWidth;
      this.H = innerHeight;
      this.x = this.home.x * this.W;
      this.y = this.home.y * this.H;
      this.g = {};
      this.box = "";
    }
    /** Where the orb goes for a view: where the user left it, or as near to it as everything fits. */
    goal(m) {
      if (this.held) return this.held;
      const { W, H, u } = this, hx = this.home.x * W, hy = this.home.y * H;
      if (m.panel) return [W * 0.25, clamp(hy, H * 0.3, H * 0.6)];
      if (m.small || m.tuck) return [hx, hy];
      const side = m.keys ? u * 0.31 + 60 : m.nerves.length ? this.far + 240 : 290;
      const top = m.keys ? u * 0.27 + 90 : m.nerves.length ? u * 0.17 + 90 : m.R * u * 1.5 + 20;
      const bottom = Math.max(m.nerves.length ? u * 0.2 + 80 : 0, m.R * u * 1.5 + 190);
      return [side * 2 > W ? W / 2 : clamp(hx, side, W - side), top + bottom > H ? H * 0.41 : clamp(hy, top, H - bottom)];
    }
    ease(key, to, dt, tau = 0.3) {
      const g = this.g;
      return g[key] = g[key] === void 0 ? to : g[key] + (to - g[key]) * (1 - Math.exp(-dt / tau));
    }
    // -- pieces -----------------------------------------------------------------------------------------
    dot(x, y, r, col, a) {
      const c = this.c;
      c.fillStyle = `rgba(${col},${a})`;
      c.beginPath();
      c.arc(x, y, Math.max(0, r), 0, TAU2);
      c.fill();
    }
    blob(col) {
      return this.blobs[col] ??= (() => {
        const b = document.createElement("canvas");
        b.width = b.height = 64;
        const x = b.getContext("2d"), g = x.createRadialGradient(32, 32, 0, 32, 32, 32);
        g.addColorStop(0, `rgba(${col},1)`);
        g.addColorStop(0.35, `rgba(${col},.42)`);
        g.addColorStop(1, `rgba(${col},0)`);
        x.fillStyle = g;
        x.fillRect(0, 0, 64, 64);
        return b;
      })();
    }
    glow(x, y, r, col, a) {
      if (r <= 0 || a <= 0) return;
      this.c.globalAlpha = clamp(a);
      this.c.drawImage(this.blob(col), x - r, y - r, r * 2, r * 2);
      this.c.globalAlpha = 1;
    }
    drawOrb(ms, dt, look2, user, arcon) {
      if (look2 !== this.look) {
        if (look2 === "wake") this.wakeAt = ms;
        if (look2 === "success") this.doneAt = ms;
        this.look = look2;
        this.lookAt = ms;
      }
      const want = this.R > this.u * 0.07 ? this.fine.orb : this.fine.quiet;
      if (this.oc.width !== want) this.oc.width = this.oc.height = want;
      if (this.om.width !== this.oc.width || !this.soft) {
        const s2 = this.om.width = this.om.height = this.oc.width;
        this.soft = this.o2.createRadialGradient(s2 / 2, s2 / 2, s2 * 0.35, s2 / 2, s2 / 2, s2 * 0.497);
        this.soft.addColorStop(0, "#000");
        this.soft.addColorStop(1, "transparent");
      }
      const s = this.om.width, o2 = this.o2;
      if (this.orb) {
        this.orb.render({
          t: ms / 1e3,
          dt,
          params: this.params.step(look2, dt),
          stateAge: (ms - this.lookAt) / 1e3,
          amp: look2 === "speak" ? arcon : 0,
          listen: look2 === "listen" || look2 === "idle" ? user : 0,
          sinceWake: (ms - this.wakeAt) / 1e3,
          sinceDone: (ms - this.doneAt) / 1e3,
          accent: "#3aa8ff"
        });
        o2.globalCompositeOperation = "copy";
        o2.drawImage(this.oc, 0, 0);
        o2.globalCompositeOperation = "destination-in";
        o2.fillStyle = this.soft;
        o2.fillRect(0, 0, s, s);
      } else {
        const g = o2.createRadialGradient(s / 2, s / 2, s * 0.02, s / 2, s / 2, s * 0.24);
        g.addColorStop(0, "#dff");
        g.addColorStop(0.5, "#3aa8ff");
        g.addColorStop(1, "transparent");
        o2.globalCompositeOperation = "copy";
        o2.fillStyle = g;
        o2.fillRect(0, 0, s, s);
      }
    }
    grow(k) {
      const el = document.createElement("div");
      el.className = "lab";
      $("labs").append(el);
      const r = Math.random;
      return this.nerves[k.id] = {
        k,
        v: 0,
        want: true,
        el,
        html: "",
        w: 0,
        ex: 0,
        ey: 0,
        set: false,
        q: [],
        fray: 0,
        dim: 1,
        strands: Array.from({ length: 5 }, () => [r() * 6, r() * 6, (r() - 0.5) * 2]),
        twigs: Array.from({ length: 9 }, () => [0.16 + r() * 0.76, r() * TAU2, 0.4 + r() * 0.6])
      };
    }
    nerve(n, t, tuck) {
      const { c, x, y, R, u } = this, { k, v, ex, ey, dim: A } = n, len = Math.hypot(ex, ey);
      const tint = k.kind === "ask" ? AMBER : k.kind === "broken" ? CORAL : "";
      const col = tint || BLUE, hot = tint || ICE, mid = tint || SKY;
      const way = Math.atan2(ey * 0.5, ex), sx = Math.cos(way) * R * 0.7, sy = Math.sin(way) * R * 0.7 + ey * 0.12;
      const reach = clamp(v) * (k.kind === "broken" ? 0.66 : 1), amp = clamp(len / (u * 0.36), 0.22, 1);
      const at = (q) => [x + sx + (ex - sx) * q, y + sy + (ey - sy) * (q * q * (3 - 2 * q))];
      const wob = (q, f) => {
        const e = Math.sin(Math.PI * q) * amp, fr = k.kind === "broken" ? clamp((q - 0.42) / 0.24) ** 2 * n.fray : 0;
        return [Math.sin(q * 7 + f[0] + t * 0.5) * 5 * e + f[2] * 9 * e * Math.sin(q * 4 + f[1]) + fr * f[2] * 14, Math.cos(q * 6 + f[1] + t * 0.42) * 8 * e + f[2] * 13 * e + fr * f[2] * 46];
      };
      if (k.kind === "wait") {
        c.setLineDash([2, 7]);
        c.lineCap = "round";
        c.beginPath();
        for (let q = 0.05; q <= reach; q += 0.03) c.lineTo(...at(q));
        c.strokeStyle = `rgba(${ICE},${0.6 * A})`;
        c.lineWidth = 2;
        c.stroke();
        c.setLineDash([]);
        const [px2, py2] = at(reach);
        this.dot(px2, py2, 4.6, "6,14,26", 0.9);
        c.strokeStyle = `rgba(${ICE},${0.8 * A})`;
        c.lineWidth = 1.5;
        c.beginPath();
        c.arc(px2, py2, 4.6, 0, TAU2);
        c.stroke();
        return;
      }
      n.strands.forEach((f, j) => {
        c.beginPath();
        for (let q = 0; q <= reach; q += 0.025) {
          const [px2, py2] = at(q), [wx, wy] = wob(q, f);
          c.lineTo(px2 + wx, py2 + wy);
        }
        c.strokeStyle = `rgba(${col},${0.1 * A})`;
        c.lineWidth = 7 * Math.max(0.5, amp);
        c.stroke();
        c.strokeStyle = `rgba(${j ? col : hot},${(j ? 0.42 : 0.8) * A})`;
        c.lineWidth = j ? 1 : 1.6;
        c.stroke();
      });
      if (!tuck) for (const [q, w, l] of n.twigs) {
        if (q > reach) continue;
        const [px2, py2] = at(q), L = l * u * 0.045, X = px2 + Math.cos(w + 0.5) * L, Y = py2 + Math.sin(w + 0.5) * L;
        c.beginPath();
        c.moveTo(px2, py2);
        c.quadraticCurveTo(px2 + Math.cos(w) * L * 0.5 + 4, py2 + Math.sin(w) * L * 0.5, X, Y);
        c.strokeStyle = `rgba(${col},${0.34 * A})`;
        c.lineWidth = 1;
        c.stroke();
        this.dot(X, Y, 1.5, hot, 0.7 * A);
      }
      const back = k.kind === "done", lights = tuck ? 1 : back ? 5 : 3;
      if (k.kind !== "broken") for (let m = 0; m < lights; m++) {
        let q = (t * (back ? 0.9 : 0.34) + m / lights + n.strands[0][0]) % 1;
        if (back) q = 1 - q;
        if (q > reach) continue;
        const [px2, py2] = at(q), [wx, wy] = wob(q, n.strands[0]), s = Math.sin(Math.PI * q);
        this.glow(px2 + wx, py2 + wy, tuck ? 8 : 13, mid, 0.9 * s * A);
        this.dot(px2 + wx, py2 + wy, 1.7, hot, s * A);
      }
      const knots = Math.min(k.count, tuck ? 6 : 12), count2 = knots + (back ? 0 : 1), size = (tuck ? 0.62 : 1) * (knots > 6 ? 0.78 : 1);
      for (let m = 0; m < count2; m++) {
        const live = m === knots, to = live ? tuck ? 0.92 : 0.9 : 0.3 + 0.5 * (m + 0.5) / Math.max(count2 - 0.5, 1.5);
        n.q[m] = n.q[m] === void 0 ? live ? 0.9 : 0.86 : mix(n.q[m], to, 0.06);
        const q = n.q[m] * (k.kind === "broken" ? 0.62 : 1);
        if (q > reach) continue;
        const [px2, py2] = at(q), [wx, wy] = wob(q, n.strands[0]), X = px2 + wx, Y = py2 + wy;
        if (!live) {
          this.glow(X, Y, 17 * size, col, 0.9 * A);
          this.dot(X, Y, 4.6 * size, hot, A);
        } else if (k.kind !== "broken") {
          const pu = 0.5 + 0.5 * Math.sin(t * 4);
          this.glow(X, Y, (18 + 6 * pu) * size, mid, 0.95 * A);
          this.dot(X, Y, 4 * size, hot, A);
          c.strokeStyle = `rgba(${hot},${(0.85 - 0.5 * pu) * A})`;
          c.lineWidth = 1.5;
          c.beginPath();
          c.arc(X, Y, (8 + 5 * pu) * size, 0, TAU2);
          c.stroke();
        }
      }
      n.q.length = count2;
      if (tuck || reach < 0.95 || k.kind === "broken") return;
      const [px, py] = at(1);
      this.glow(px, py, 15, mid, 0.9 * A);
      this.dot(px, py, 2.6, hot, A);
    }
    label(n, m) {
      const k = n.k;
      const key = k.name && JSON.stringify([k.name, k.now, m.list && k.steps]);
      if (n.html !== key) {
        n.html = key;
        n.el.replaceChildren();
        if (k.name) {
          const name = document.createElement("b"), now2 = document.createElement("span");
          name.textContent = k.name;
          now2.textContent = k.now;
          n.el.append(name);
          if (m.list && k.steps?.length) {
            const steps = document.createElement("ul");
            for (const s of k.steps.slice(-4)) {
              const li = document.createElement("li");
              li.textContent = s;
              steps.append(li);
            }
            n.el.append(steps);
          }
          n.el.append(now2);
        }
        n.w = n.el.offsetWidth;
      }
      n.el.className = "lab" + (k.kind === "ask" ? " ask" : k.kind === "wait" ? " wait" : k.kind === "broken" ? " bad" : "");
      const d = Math.sign(n.ex) || 1, a = !key || m.tuck || m.capAt === k.id ? 0 : clamp(n.v * 2 - 1) * (m.dim ? 0.75 : 1);
      n.el.style.textAlign = d < 0 ? "right" : "left";
      spot(n.el, this.x + n.ex + d * 18, this.y + n.ey, d < 0 ? 1 : 0, 0.5, a);
    }
    // -- a frame ----------------------------------------------------------------------------------------
    draw(ms, dt, m, user, arcon) {
      if (this.still) {
        ms = 4e3;
        dt = 0.2;
      }
      const { u, W, H, g } = this, t = ms / 1e3, panel2 = $("more").firstElementChild;
      this.R = this.ease("R", u * m.R, dt, 0.28);
      const [gx, gy] = this.goal(m);
      const swift = this.held ? 0.04 : 0.3;
      this.x = this.ease("x", gx, dt, swift);
      this.y = this.ease("y", gy, dt, swift);
      const { x, y, R } = this, small = !!m.small || !!m.tuck;
      this.drawOrb(ms, dt, m.look, user, arcon);
      this.ease("shade", (small ? 0.74 : m.panel ? 0.8 : 0.96) * (this.shade / 0.7) * (m.alpha ?? 1), dt);
      this.ease("sr", u * (small ? m.tuck ? 0.24 : 0.15 : m.panel ? 0.5 : 0.76), dt, 0.35);
      this.ease("a", m.alpha ?? (small ? 0.88 : 1), dt);
      const shade = $("shade");
      shade.style.transform = `translate(${x.toFixed(1)}px,${(y + (small ? 0 : u * 0.05)).toFixed(1)}px) scale(${(g.sr / 500).toFixed(3)})`;
      shade.style.opacity = clamp(g.shade).toFixed(2);
      for (const k2 of m.nerves) {
        const n = this.nerves[k2.id] || this.grow(k2);
        n.k = k2;
        n.want = true;
      }
      const big = !small || R > u * 0.07 || Object.values(this.nerves).some((n) => Math.hypot(n.ex, n.ey) > u * 0.17 && n.v > 0.03);
      const bw = Math.round(big ? u * 1 + 90 : u * 0.34 + 40), bh = Math.round(big ? u * 0.74 + 80 : u * 0.34 + 40), k = Math.min(devicePixelRatio, big ? this.fine.sharp : 2);
      if (this.box !== `${bw} ${bh} ${k}`) {
        this.box = `${bw} ${bh} ${k}`;
        this.light.width = Math.round(bw * k);
        this.light.height = Math.round(bh * k);
        this.light.style.width = `${bw}px`;
        this.light.style.height = `${bh}px`;
      }
      const left = Math.round(x - bw / 2), up = Math.round(y - bh / 2), c = this.c;
      this.light.style.transform = `translate(${left}px,${up}px)`;
      c.setTransform(k, 0, 0, k, -left * k, -up * k);
      c.clearRect(left, up, bw, bh);
      const far = this.far;
      const ends = { r1: [far, -u * 0.17], l1: [-far, m.list ? -u * 0.13 : u * 0.015], r2: [far * (m.list ? 1 : 0.86), u * 0.2], l2: [-far * 0.92, u * 0.2] };
      const tucked = m.nerves.filter((n) => n.slot in ends);
      for (const id in this.nerves) {
        const n = this.nerves[id];
        n.v += ((n.want ? 1 : 0) - n.v) * (1 - Math.exp(-dt / (n.want ? 0.34 : 0.22)));
        let [ex, ey] = n.k.xy ?? (n.k.slot === "panel" ? [Math.min(bw / 2 - 12, panel2 ? panel2.offsetLeft - x - 2 : 200), -H * 0.05] : ends[n.k.slot]);
        if (m.tuck) {
          const w = [-0.5, Math.PI + 0.12, 0.55, Math.PI - 0.6][tucked.indexOf(n.k)] ?? 0;
          ex = Math.cos(w) * R * 2.5;
          ey = Math.sin(w) * R * 2.1;
        }
        const s2 = 1 - Math.exp(-dt / 0.3);
        if (!n.set || n.v < 0.05) {
          n.ex = ex;
          n.ey = ey;
          n.set = true;
        } else {
          n.ex = mix(n.ex, ex, s2);
          n.ey = mix(n.ey, ey, s2);
        }
        n.fray = mix(n.fray, n.k.kind === "broken" ? 1 : 0, 1 - Math.exp(-dt / 0.5));
        n.dim = mix(n.dim, m.dim && n.k.kind !== "ask" ? 0.5 : 1, s2);
        if (n.v > 0.015) this.nerve(n, t, !!m.tuck);
        if (!n.want && n.v < 0.02) {
          n.el.remove();
          delete this.nerves[id];
          continue;
        }
        this.label(n, m);
        n.want = false;
      }
      if (m.ring) for (let i = 0; i < 3; i++) {
        const q = (t * 0.42 + i / 3) % 1;
        c.strokeStyle = `rgba(${AMBER},${(1 - q) ** 1.6 * 0.9})`;
        c.lineWidth = 1 + 3 * (1 - q);
        c.beginPath();
        c.arc(x, y, R * (1.15 + q * 1.35), 0, TAU2);
        c.stroke();
      }
      const s = R / 0.24;
      c.globalAlpha = clamp(g.a);
      c.drawImage(this.om, x - s / 2, y - s / 2, s, s);
      c.globalAlpha = 1;
      const cap2 = $("cap"), hung = m.capAt ? this.nerves[m.capAt] : null, words = cap2.childElementCount > 0;
      cap2.classList.toggle("side", !!hung);
      if (hung) spot(cap2, clamp(x + hung.ex - 60, 28, W - cap2.offsetWidth - 28), y + hung.ey + 26, 0, 0, words ? clamp(hung.v * 2 - 1) : 0);
      else spot(cap2, clamp(x, cap2.offsetWidth / 2 + 28, W - cap2.offsetWidth / 2 - 28), Math.min(y + R * 1.5 + (m.ring ? R * 0.9 : 0) + (small ? 18 : 8), H - cap2.offsetHeight - 24), 0.5, 0, words ? 1 : 0);
      if (m.keys) for (const b of $("more").children) {
        const n = this.nerves[`key-${b.dataset.key}`];
        if (n) spot(b, x + n.ex, y + n.ey - b.offsetHeight + 26, 0.5, 0, clamp(n.v * 2 - 1));
      }
    }
  };
  function spot(el, x, y, ax, ay, a) {
    el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(${-ax * 100}%,${-ay * 100}%)`;
    el.style.opacity = a.toFixed(2);
    el.style.visibility = a < 0.03 ? "hidden" : "";
  }

  // ui/src/app.ts
  var TEST = location.search === "?test";
  var $2 = (id) => document.getElementById(id);
  var now = () => performance.now();
  var web = new Web();
  var line = new Line($2("speaker"), hear, () => {
    phase = "idle";
    retryAt = now() + 1500;
  }, TEST);
  var settings = {};
  var about = {};
  var phase = "idle";
  var attention = "open";
  var muted = false;
  var talking = false;
  var bigUntil = 0;
  var thinkingUntil = 0;
  var wakeAt = -Infinity;
  var doneAt = -Infinity;
  var errorAt = -Infinity;
  var held = "";
  var asked = "";
  var fresh = true;
  var reply = "";
  var cap = null;
  var shown = /* @__PURE__ */ new Map();
  var choices = [];
  var choicesAt = 0;
  var unfoldUntil = 0;
  var listUntil = 0;
  var ringing = 0;
  var ended = null;
  var mode = "";
  var touched = false;
  var gauges = {};
  var count = (text) => text.split(/\s+/).filter(Boolean).length;
  var short = (text, most) => text.length > most ? `${text.slice(0, most).replace(/\s+\S*$/, "")}...` : text;
  function caption(who, text, more = {}) {
    cap = { who, text, from: now(), rate: 14, until: now() + 2500 + count(text) * 300, buttons: [], calm: true, small: false, ...more };
  }
  function says(text, more = {}) {
    caption("arcon", text, line.spoken ? { from: phase === "speaking" ? now() : now() + 4e3, rate: 2.9, until: Infinity, ...more } : more);
  }
  function pieces(text) {
    const out = [""];
    for (const sentence of text.split(/(?<=[.!?]["')]?)\s+|\n+/)) {
      if (out[out.length - 1] && (out[out.length - 1] + sentence).length > 130) out.push("");
      out[out.length - 1] += ` ${sentence}`;
    }
    return out.map((p) => p.trim()).filter(Boolean);
  }
  var waiting = () => choices.length > 0 && now() - choicesAt < 6e4;
  var drawn = "";
  function drawCaption() {
    const box = $2("cap");
    if (mode === "type") return;
    const asks = waiting() && cap?.who === "arcon";
    if (asks) {
      cap.buttons = choices.map((c2) => [c2, () => typed(c2)]);
      cap.calm = false;
    }
    if (cap && now() > cap.until && phase !== "speaking" && !asks) cap = null;
    const hide = !cap || mode === "talk" || mode === "settings" || mode === "answer" || now() < listUntil && !cap.buttons.length;
    if (hide) {
      if (drawn) {
        drawn = "";
        box.replaceChildren();
      }
      return;
    }
    const c = cap, parts = pieces(c.text);
    let due = web.still ? Infinity : Math.floor((now() - c.from) * c.rate / 1e3) + 1;
    let part = 0;
    while (part < parts.length - 1 && due > count(parts[part]) + 1) due -= count(parts[part++]);
    const words = (parts[part] ?? "").split(/\s+/).filter(Boolean).slice(0, Math.max(0, due));
    const key = JSON.stringify([c.who, part, c.buttons.map((b) => b[0])]);
    if (drawn !== key || !box.firstElementChild) {
      drawn = key;
      const p2 = document.createElement("p");
      box.replaceChildren(p2, ...c.buttons.length ? [buttons(c.buttons, c.calm)] : []);
      box.classList.toggle("small", c.small);
    }
    const p = box.firstElementChild;
    while (p.childElementCount > words.length) p.lastElementChild.remove();
    words.forEach((word, i) => {
      let w = p.children[i];
      if (!w) {
        w = document.createElement("span");
        w.className = "w";
        p.append(w);
      }
      if (w.textContent !== `${word} `) w.textContent = `${word} `;
    });
    if (!words.length && !c.buttons.length) {
      drawn = "";
      box.replaceChildren();
    }
  }
  function buttons(all, calm) {
    const row = document.createElement("div");
    row.className = calm ? "yn calm" : "yn";
    for (const [name, job] of all) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = name;
      b.onclick = job;
      row.append(b);
    }
    return row;
  }
  var lines = [];
  try {
    lines = JSON.parse(localStorage.getItem("arcon-conversation") ?? "[]");
  } catch {
  }
  function keepLines() {
    lines = lines.slice(-200);
    localStorage.setItem("arcon-conversation", JSON.stringify(lines));
  }
  function note(who, text) {
    lines.push({ who, text, at: Date.now() });
    keepLines();
    if (mode === "talk") $2("more").querySelector(".talk").append(drawLine(lines[lines.length - 1]));
    toEnd();
  }
  function toEnd() {
    const log = $2("more").querySelector(".talk");
    if (log) log.scrollTop = log.scrollHeight;
  }
  function fill(body, content) {
    body.replaceChildren(...content.split(/(https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,!?;:])/).map((part, i) => {
      if (i % 2 === 0) return document.createTextNode(part);
      const a = document.createElement("a");
      Object.assign(a, { href: part, textContent: part, target: "_blank", rel: "noopener noreferrer" });
      return a;
    }));
  }
  function drawLine(item) {
    const p = document.createElement("p"), body = document.createElement("span");
    fill(body, item.text);
    if (item.who === "You") p.className = "you";
    else {
      const when = new Date(item.at), today = when.toDateString() === (/* @__PURE__ */ new Date()).toDateString(), name = document.createElement("b");
      name.textContent = `ARCON, ${when.toLocaleString([], today ? { hour: "numeric", minute: "2-digit" } : { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}`;
      p.append(name);
    }
    p.append(body);
    return p;
  }
  var deaf = () => attention !== "open" && now() > followUntil;
  var followUntil = 0;
  var talked = 0;
  function you(text, again = false) {
    if (again && lines[lines.length - 1]?.who === "You") {
      lines.pop();
      if (mode === "talk") $2("more").querySelector(".talk").lastElementChild?.remove();
    }
    asked = text;
    fresh = true;
    reply = "";
    talked = now();
    choices = [];
    ringing = 0;
    listUntil = 0;
    note("You", text);
    caption("you", text, { until: now() + 45e3 });
    phase = "thinking";
    thinkingUntil = now() + 6e4;
  }
  function answer(text) {
    if (fresh) {
      if (!text.trim()) return;
      fresh = false;
      reply = "";
      note("ARCON", "");
      says("");
    }
    reply = (reply + text).trimStart();
    const item = lines[lines.length - 1];
    item.text = reply;
    keepLines();
    if (mode === "talk") {
      fill($2("more").querySelector(".talk").lastElementChild.lastElementChild, reply);
      toEnd();
    }
    if (mode === "answer") fill($2("more").querySelector(".text p"), reply);
    else if (reply.length > 420 && !mode) openAnswer();
    if (cap?.who === "arcon") {
      cap.text = reply;
      if (!line.spoken) cap.until = now() + 2500 + count(reply) * 300;
    }
  }
  var voiced = new Spoken((text) => {
    answer(text);
    if (line.spoken && cap?.who === "arcon") {
      cap.rate = 1e6;
      if (cap.from > now()) cap.from = now();
    }
  }, () => line.spoken);
  function hear({ type, data }) {
    const at = now();
    switch (type) {
      case "user-started-speaking":
        talking = true;
        if (!deaf()) voiced.drop();
        if (!deaf()) {
          if (phase !== "listening" || at > bigUntil) wakeAt = at;
          phase = "listening";
          if (cap?.who === "arcon" && !cap.buttons.length) cap = null;
        }
        break;
      case "user-stopped-speaking":
        talking = false;
        if (!deaf()) {
          phase = "thinking";
          thinkingUntil = at + 3e3;
        }
        break;
      case "user-transcription":
        if (data.final) held = `${held} ${data.text.trim()}`.trim();
        else if (!deaf()) caption("you", data.text.trim(), { until: now() + 6e3 });
        break;
      case "bot-llm-text":
        voiced.write(data.text ?? "");
        break;
      case "bot-llm-stopped":
        voiced.ended();
        if (!line.spoken) {
          doneAt = at;
          phase = "listening";
        }
        break;
      case "bot-started-speaking":
        phase = "speaking";
        if (cap?.who === "arcon" && cap.from > at) cap.from = at;
        break;
      case "bot-stopped-speaking":
        voiced.flush();
        if (fresh && at < thinkingUntil && cap?.who === "you") {
          phase = "thinking";
          break;
        }
        phase = "listening";
        doneAt = talked = at;
        followUntil = at + 24e3;
        if (cap?.who === "arcon") {
          cap.rate = 1e6;
          cap.until = at + (cap.buttons.length ? 15e3 : 2600);
        }
        if (listUntil) listUntil = at + 5e3;
        break;
      case "error":
        errorAt = at;
        caption("note", data.error ?? "Something went wrong.", { small: true });
        break;
      case "server-message":
        news(data);
        break;
    }
  }
  function news(data) {
    const at = now();
    if (data.captions) voiced.able = true;
    if (data.words) {
      voiced.words(data.words);
      return;
    }
    if (typeof data.meant === "boolean") {
      if (data.meant) {
        voiced.begin();
        if (held) you(held, data.again);
      } else {
        if (cap?.who === "you") cap = null;
        phase = "listening";
        bigUntil = 0;
      }
      if (data.stranger) caption("note", "I heard a voice I don't know.", { small: true });
      held = "";
    }
    if (data.attention) {
      if (data.attention === "asleep" && attention !== "asleep" && !cap?.text.startsWith("Goodbye. Say")) caption("note", 'Asleep. Say "Okay ARCON" to wake me.', { small: true, until: at + 4e3 });
      attention = data.attention;
      if (about.app && attention !== "asleep" && settings.named !== (attention === "name")) void app.settings({ named: attention === "name" }).then((s) => {
        settings = s;
      });
    }
    if (typeof data.learning === "number") caption("note", `Learning your voice: ${Math.round(data.learning * 100)}%`, { small: true, until: at + 6e3 });
    if (data.voice) about.voice = data.voice;
    if (typeof data.room === "boolean") void line.hearRoom(data.room);
    if (data.bye) bye();
    if (data.board) onBoard(data.board);
    if (data.show === "tasks") listUntil = at + 12e3;
    if (data.said) {
      note("ARCON", data.said);
      fresh = true;
      talked = at;
      const task = ended && at - ended.at < 6e4 ? ended : null, failed = [...shown.values()].find((s) => s.state === "failed");
      let all = [];
      if (data.ring) {
        ringing = at;
        all = [["Stop", stopRinging], ["5 more minutes", () => {
          ringing = 0;
          typed("Snooze for 5 minutes");
        }]];
      } else if (failed) all = [["Try again", () => {
        shown.delete(failed.id);
        typed(`Try this again: ${failed.name}`);
      }], ["Leave it", () => {
        shown.delete(failed.id);
        cap = null;
      }]];
      else if (task?.note) all = [["Open the note", () => {
        void api("/api/open-note", { note: task.note });
        cap = null;
      }], ["Thanks", () => {
        cap = null;
      }]];
      if (task) ended = null;
      says(data.said, { buttons: all, calm: !data.ring, ...all.length && !line.spoken && { until: at + 2e4 } });
      if (data.said.length > 420 && !mode && !all.length) openAnswer(data.said);
    }
  }
  function stopRinging() {
    ringing = 0;
    cap = null;
    bigUntil = 0;
  }
  function onBoard(board) {
    const at = now(), there = new Set(board.tasks.map((t) => t.id));
    for (const t of board.tasks) {
      const old = shown.get(t.id);
      if (!old && ["done", "stopped"].includes(t.state)) continue;
      const isNew = !old || old.state !== t.state;
      shown.set(t.id, { ...t, slot: old?.slot ?? "", ended: ["done", "failed"].includes(t.state) ? old?.ended || at : 0 });
      if (isNew) unfoldUntil = Math.max(unfoldUntil, at + 7e3);
      if (isNew && t.state === "done") ended = { note: t.note, at };
      if (t.state === "stopped") shown.delete(t.id);
    }
    for (const [id, t] of shown) if (!there.has(id) && !t.ended) shown.delete(id);
    if (board.ask.join() !== choices.join()) {
      choices = board.ask;
      choicesAt = at;
      if (!choices.length && cap?.who === "arcon") {
        cap.buttons = [];
        cap.until = Math.min(cap.until, at + 2600);
      }
    }
  }
  var SLOTS = ["r1", "l1", "r2", "l2"];
  function nerves() {
    const at = now();
    for (const [id, t] of shown) if (t.ended && at - t.ended > (t.state === "failed" ? 2e4 : 2400)) shown.delete(id);
    const all = [...shown.values()].sort((a, b) => Number(a.state === "wait") - Number(b.state === "wait"));
    const used = new Set(all.map((t) => t.slot).filter(Boolean));
    for (const t of all) if (!t.slot) {
      const free = SLOTS.find((s) => !used.has(s));
      if (free) {
        shown.get(t.id).slot = t.slot = free;
        used.add(free);
      }
    }
    const kinds = { run: "live", wait: "wait", done: "done", failed: "broken", stopped: "done" };
    const drawn2 = all.filter((t) => t.slot).map((t) => ({
      id: t.id,
      slot: t.slot,
      name: t.name,
      count: t.count,
      steps: t.did,
      kind: kinds[t.state],
      now: t.state === "wait" ? "Waits for its turn" : t.state === "done" ? "Done" : t.state === "failed" ? "Stopped here" : t.now
    }));
    for (const n of drawn2) if (n.kind === "live" && n.now.startsWith(n.name.replace(/\W*$/, ""))) {
      n.name = n.now;
      n.now = "";
    }
    const more = all.length - drawn2.length, last2 = drawn2.find((n) => n.kind === "wait");
    if (more && last2) {
      last2.name = `${more + 1} more tasks`;
      last2.now = "Wait for their turn";
    }
    return drawn2;
  }
  function view() {
    const at = now(), tasks = nerves(), working = tasks.length > 0;
    if (phase === "thinking" && at > thinkingUntil) {
      phase = "listening";
      bigUntil = 0;
      if (cap?.who === "you") cap = null;
    }
    if (ringing && at - ringing > 6e4) ringing = 0;
    const active = phase === "thinking" || phase === "speaking" || talking && !deaf() || at < bigUntil || !!cap && !(cap.small && cap.who === "note");
    const look2 = resolveOrbState({ phase: phase === "listening" && !active && !mode && !ringing ? "idle" : phase, effort: "normal", tools: 0, wakeAt, doneAt, errorAt, now: at });
    if (mode === "talk" || mode === "settings" || mode === "answer") return { look: look2, R: mode === "answer" ? 0.115 : 0.1, panel: true, nerves: [{ id: "panel", slot: "panel", name: "", now: "", count: 0, kind: "done" }] };
    if (mode === "type") return { look: look2 === "idle" ? "listen" : look2, R: 0.11, nerves: [] };
    if (mode === "keys") return { look: look2 === "idle" ? "listen" : look2, R: 0.1, keys: true, nerves: keyNerves() };
    if (ringing) return { look: at % 2400 < 700 ? "wake" : "listen", R: 0.13, ring: true, nerves: [] };
    if (waiting() && cap?.who === "arcon") {
      const slot = tasks.some((t) => t.slot === "l1") ? tasks.some((t) => t.slot === "l2") ? "r2" : "l2" : "l1";
      return { look: look2, R: 0.115, dim: true, capAt: "ask", nerves: [...tasks.filter((t) => t.slot !== slot), { id: "ask", slot, name: short(asked, 34) || "A question", now: "Needs your answer", count: 0, kind: "ask" }] };
    }
    if (at < listUntil && working) return { look: look2, R: 0.105, list: true, nerves: tasks };
    const failed = tasks.find((t) => t.kind === "broken");
    if (failed && cap?.buttons.length) return { look: look2, R: 0.115, capAt: failed.id, dim: true, nerves: tasks };
    if (active) return { look: look2, R: phase === "speaking" ? 0.135 : phase === "listening" ? 0.145 : 0.12, dim: at > unfoldUntil, nerves: tasks };
    if (working) return at < unfoldUntil ? { look: "normal", R: 0.112, nerves: tasks } : { look: "normal", R: 0.052, tuck: true, nerves: tasks };
    return { look: attention === "asleep" ? "idle" : look2, R: 0.044, small: true, nerves: [], alpha: attention === "asleep" || !line.up ? 0.4 : muted ? 0.6 : 0.88 };
  }
  var DRAW = {
    type: "M4 7h16v10H4zM8 14h8M7.5 10.500h.1M12 10.500h.1M16.500 10.500h.1",
    mic: "M12 4a2.500 2.500 0 0 1 2.500 2.500v5a2.500 2.500 0 0 1-5 0v-5A2.500 2.500 0 0 1 12 4M6 11a6 6 0 0 0 12 0M12 17v3",
    voice: "M5 10v4h3l4 4V6L8 10zM16 9a4 4 0 0 1 0 6M18.500 6.500a8 8 0 0 1 0 11",
    talk: "M5 5h14v10H11l-4 4v-4H5z",
    set: "M5 8h8M17 8h2M5 16h2M11 16h8M15 6v4M9 14v4",
    send: "M12 19V5M6 11l6-6 6 6",
    x: "M6 6l12 12M18 6L6 18"
  };
  function picture(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), p = document.createElementNS(svg.namespaceURI, "path");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    p.setAttribute("d", DRAW[name]);
    svg.append(p);
    return svg;
  }
  var KEYS = 5;
  function keyNerves() {
    return Array.from({ length: KEYS }, (_, i) => {
      const w = -Math.PI + Math.PI * (i + 0.5) / KEYS + (i - 2) * 0.1;
      return { id: `key-${i}`, slot: "key", name: "", now: "", count: 0, kind: "done", xy: [Math.cos(w) * web.u * 0.31, Math.sin(w) * web.u * 0.27] };
    });
  }
  function openKeys() {
    close();
    mode = "keys";
    const all = [
      ["type", "Type", false, openType],
      ["mic", muted ? "Mic is off" : "Mute mic", muted, () => {
        muted = !muted;
        line.mute(muted);
        caption("note", muted ? "I hear nothing until you switch the microphone on." : "I can hear you again.", { small: true });
        openKeys();
      }],
      ["voice", line.spoken ? "Voice off" : "Voice is off", !line.spoken, () => {
        line.speak(!line.spoken);
        openKeys();
      }],
      ["talk", "Conversation", false, () => void openTalk()],
      ["set", "Settings", false, () => void openSettings()]
    ];
    $2("more").replaceChildren(...all.map(([icon, name, on, job], i) => {
      const b = document.createElement("button"), round = document.createElement("i"), text = document.createElement("b");
      b.type = "button";
      b.className = "key";
      b.dataset.key = String(i);
      b.style.opacity = "0";
      if (icon === "mic" || icon === "voice") b.setAttribute("aria-pressed", String(on));
      round.append(picture(icon));
      text.textContent = name;
      b.append(round, text);
      b.onclick = job;
      return b;
    }));
    if (!cap && phase !== "speaking" && gauges.cpu !== void 0) {
      const parts = [`processor ${gauges.cpu}%`, `memory ${gauges.ram}%`, gauges.gpu != null && `graphics ${gauges.gpu}%`, gauges.battery != null && `battery ${gauges.battery}%`];
      caption("note", `This PC: ${parts.filter(Boolean).join(", ")}`, { small: true, until: Infinity });
    }
  }
  function close() {
    if (mode === "keys" && cap?.who === "note") cap = null;
    if (mode === "type") {
      drawn = "";
      $2("cap").replaceChildren();
    }
    mode = "";
    $2("more").replaceChildren();
    app.focus(false);
  }
  function field(send) {
    const form = document.createElement("form"), input = document.createElement("input"), go = document.createElement("button");
    form.className = "field";
    Object.assign(input, { type: "text", placeholder: "Type a message", autocomplete: "off", maxLength: 4e3 });
    input.setAttribute("aria-label", "Message to ARCON");
    go.setAttribute("aria-label", "Send");
    go.append(picture("send"));
    form.append(input, go);
    form.onsubmit = (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      input.value = "";
      send(text);
    };
    return form;
  }
  function openType() {
    close();
    mode = "type";
    cap = null;
    drawn = "type";
    $2("cap").classList.remove("small");
    $2("cap").replaceChildren(field((text) => {
      close();
      typed(text);
    }));
    app.focus(true);
    $2("cap").querySelector("input").focus();
  }
  function typed(text) {
    you(text);
    if (line.up) return line.say(text);
    void connect(true).then((up) => {
      if (up) line.say(text);
      else {
        cap = null;
        phase = "idle";
        caption("note", "ARCON does not answer. Your message was not sent.", { small: true });
      }
    });
  }
  function panel(title, ...inside) {
    const box = document.createElement("section"), head = document.createElement("header"), h = document.createElement("h2"), x = document.createElement("button");
    box.className = "panel";
    h.textContent = title;
    x.type = "button";
    x.className = "x";
    x.setAttribute("aria-label", "Close");
    x.append(picture("x"));
    x.onclick = close;
    head.append(h, x);
    box.append(head, ...inside);
    $2("more").replaceChildren(box);
  }
  function openAnswer(text = reply) {
    close();
    mode = "answer";
    touched = false;
    const body = document.createElement("div"), p = document.createElement("p");
    body.className = "text";
    fill(p, text);
    body.append(p);
    panel(short(asked, 60) || "ARCON", body);
  }
  async function openTalk() {
    close();
    mode = "talk";
    const log = document.createElement("div");
    log.className = "text talk";
    log.tabIndex = 0;
    const all = () => {
      log.replaceChildren(...lines.map(drawLine));
      if (!lines.length) log.textContent = "Nothing has been said yet.";
      log.scrollTop = log.scrollHeight;
    };
    panel("Conversation", log, field(typed));
    all();
    app.focus(true);
    $2("more").querySelector("input").focus();
    const there = await api("/api/conversation");
    if (there?.lines && log.isConnected) {
      lines = there.lines;
      keepLines();
      all();
    }
  }
  var chord = (key) => key.replace("Control", "Ctrl").replace("Super", "Win").split("+").join(" + ");
  async function openSettings() {
    close();
    mode = "settings";
    about = await whoAnswers() ?? about;
    if (mode !== "settings") return;
    const list = document.createElement("div");
    list.className = "set";
    const row = (name, control) => {
      const l = document.createElement("label");
      l.append(name, control);
      list.append(l);
      return control;
    };
    const tick = (name, on, job, off = false) => {
      const i = document.createElement("input");
      Object.assign(i, { type: "checkbox", checked: on, disabled: off, onchange: () => job(i.checked) });
      row(name, i);
    };
    const slide = (name, value, job) => {
      const i = document.createElement("input");
      Object.assign(i, { type: "range", min: "0", max: "100", oninput: () => job(+i.value) });
      i.value = String(value);
      row(name, i);
    };
    const change = async (c) => {
      settings = await app.settings(c);
      use();
    };
    const voice = document.createElement("select");
    for (const v of about.voices ?? []) voice.add(new Option(v, v, false, v === voiceName()));
    voice.onchange = () => {
      localStorage.setItem("arcon-voice-name", voice.value);
      void connect(true);
    };
    row("Voice", voice);
    tick("Answer only to its name", settings.named, (on) => {
      void change({ named: on });
      line.tell("named", on);
    });
    tick(about.voice?.known ? "Answer only my voice" : 'Answer only my voice (say "learn my voice" first)', !!about.voice?.only, (on) => void api("/api/only-me", on), !about.voice?.known);
    tick("Hide in full-screen games", settings.games, (on) => void change({ games: on }));
    slide("Size", settings.size, (v) => void change({ size: v }));
    slide("Shade behind it", settings.shade, (v) => void change({ shade: v }));
    const key = document.createElement("button");
    key.type = "button";
    key.className = "chord";
    key.textContent = chord(settings.key);
    key.onclick = () => {
      key.textContent = "Press the keys";
      key.onkeydown = async (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (e.key === "Escape") {
          key.onkeydown = null;
          key.textContent = chord(settings.key);
          return;
        }
        if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return;
        const name = /^Key[A-Z]$/.test(e.code) ? e.code[3] : /^Digit\d$/.test(e.code) ? e.code[5] : /^F\d+$/.test(e.code) || e.code === "Space" ? e.code : "";
        const with_ = [e.ctrlKey && "Control", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Super"].filter(Boolean);
        if (!name || !with_.length && !name.startsWith("F")) {
          key.textContent = "With Ctrl or Alt";
          return;
        }
        const wanted = [...with_, name].join("+");
        key.onkeydown = null;
        await change({ key: wanted });
        key.textContent = settings.key === wanted ? chord(wanted) : "Another program has it";
      };
    };
    row("Key to call it", key);
    tick("Visible in screenshots and recordings", settings.captured, (on) => void change({ captured: on }));
    const end = buttons([
      ["Clear the conversation", async () => {
        lines = [];
        keepLines();
        await api("/api/forget-conversation", {});
        close();
        caption("note", "The conversation is cleared.", { small: true });
      }],
      ["Stop ARCON on this PC", async () => {
        await api("/api/stop", {});
        app.quit();
      }]
    ], true);
    end.classList.add("plain");
    panel("Settings", list, end);
    app.focus(true);
  }
  function call() {
    if (ringing) return stopRinging();
    if (mode) return close();
    wakeAt = now();
    bigUntil = now() + 6e3;
    followUntil = now() + 24e3;
    if (muted) return caption("note", "The microphone is off. Rest the mouse on me to switch it on.", { small: true });
    if (line.up) {
      line.tell("wake");
      phase = "listening";
    } else {
      resting = false;
      void connect(true).then((up) => {
        if (up) line.tell("wake");
      });
    }
  }
  var solid = false;
  var dwell = 0;
  var leave = 0;
  var drag = null;
  function near(x, y) {
    return Math.hypot(x - web.x, y - web.y);
  }
  var mouse = [-1e4, -1e4];
  function feel(x, y, moved = true) {
    mouse = [x, y];
    const at = document.elementFromPoint(x, y)?.closest("button,a,.panel,.field"), onOrb = near(x, y) < Math.max(web.R * 1.05, 24);
    if (at?.closest(".panel") && mode === "answer") touched = true;
    if (onOrb && !mode && !drag) {
      if (moved) dwell ||= window.setTimeout(() => {
        if (!mode && !ringing && !choices.length) openKeys();
      }, 350);
    } else {
      clearTimeout(dwell);
      dwell = 0;
    }
    if (mode === "keys") {
      if (near(x, y) > web.u * 0.31 + 90) leave ||= window.setTimeout(() => {
        if (mode === "keys") close();
        leave = 0;
      }, 500);
      else {
        clearTimeout(leave);
        leave = 0;
      }
    }
    const want = !!at || !!drag || onOrb && (!!mode || web.R > web.u * 0.07);
    if (want !== solid) app.solid(solid = want);
  }
  addEventListener("mousemove", (e) => {
    if (drag) {
      if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) return;
      drag.moved = true;
      web.held = [clamp(e.clientX, 20, web.W - 20), clamp(e.clientY, 20, web.H - 20)];
      return;
    }
    feel(e.clientX, e.clientY);
  });
  addEventListener("mousedown", (e) => {
    if (e.button === 0 && near(e.clientX, e.clientY) < Math.max(web.R * 1.05, 24) && !e.target.closest("button,.panel")) {
      drag = { x: e.clientX, y: e.clientY, moved: false };
      e.preventDefault();
    }
  });
  addEventListener("mouseup", async (e) => {
    if (!drag) return;
    const { moved } = drag;
    drag = null;
    if (moved) {
      const [x, y] = web.held;
      web.held = null;
      web.home = { x: x / web.W, y: y / web.H };
      settings = await app.settings(web.home);
      if (mode === "keys") close();
      if (x < 30 || y < 30 || x > web.W - 30 || y > web.H - 30) app.dropped();
    } else if (mode === "keys" && shown.size) {
      close();
      listUntil = now() + 9e3;
    } else if (mode === "keys") {
      close();
      call();
    } else if (shown.size && !mode) listUntil = now() < listUntil ? 0 : now() + 9e3;
    else call();
    feel(e.clientX, e.clientY);
  });
  document.documentElement.addEventListener("mouseleave", () => {
    if (!drag) feel(-1e4, -1e4);
  });
  addEventListener("keydown", (e) => {
    if (e.key === "Escape") close();
  });
  async function api(address, send) {
    try {
      const r = await fetch(address, send === void 0 ? {} : { method: "POST", body: JSON.stringify(send) });
      return r.ok ? await r.json() : null;
    } catch {
      return null;
    }
  }
  async function whoAnswers() {
    const there = await api("/api/voices");
    if (there && TEST) there.app = 1;
    return there;
  }
  var voiceName = () => localStorage.getItem("arcon-voice-name") ?? about.default ?? "";
  var joining = null;
  var retryAt = 0;
  var tries = 0;
  var resting = false;
  var greeted = false;
  var answers = "";
  var offered = false;
  function connect(quiet) {
    return joining ??= (async () => {
      const asleep = attention === "asleep";
      const there = await whoAnswers();
      let result = "down";
      if (there) {
        about = there;
        result = await line.open(voiceName(), quiet || greeted, muted, settings.named);
      }
      if (result === "down") {
        phase = "idle";
        retryAt = now() + Math.min(15e3, 2e3 * 2 ** tries++);
        if (!there && tries === 4 && !offered) {
          offered = true;
          caption("note", "ARCON is not running on this PC.", { until: now() + 3e4, buttons: [["Start ARCON", () => {
            cap = null;
            app.start();
          }], ["Not now", () => {
            cap = null;
          }]] });
        }
        return false;
      }
      tries = 0;
      phase = "listening";
      talked = 0;
      if (asleep) line.tell("sleep");
      if (!there.app) resting = true;
      if (answers && about.leads && answers !== about.leads) caption("note", about.leads === "pc" ? "I can't reach the home server. This PC answers until it is back." : "The home server is back.", { until: now() + 6e3 });
      else if (!answers && about.leads === "pc") caption("note", "I can't reach the home server. This PC answers until it is back.", { until: now() + 6e3 });
      else if (result === "no mic") caption("note", "I can't use the microphone. You can still type.", { until: now() + 6e3 });
      answers = about.leads ?? "";
      greeted = true;
      return true;
    })().finally(() => {
      joining = null;
    });
  }
  function bye() {
    if (about.app) {
      attention = "asleep";
      void connect(true);
    } else {
      resting = true;
      line.close();
      phase = "idle";
    }
    caption("note", about.app ? 'Goodbye. Say "Okay ARCON" when you need me.' : "Goodbye. Click me or press the key when you need me.", { small: true });
  }
  var RENEW = 5 * 6e4;
  async function keepLine() {
    const at = now(), idle = !joining && phase !== "thinking" && phase !== "speaking" && !talking && !mode && !ringing && !choices.length;
    if (!line.up) {
      if (!joining && !resting && at > retryAt) {
        about = await whoAnswers() ?? about;
        if (!about.app && about.voices) resting = true;
        else void connect(false);
      }
      return;
    }
    if (idle && !about.app && at - Math.max(talked, wakeAt) > 18e4) {
      line.close();
      phase = "idle";
      return;
    }
    if (idle && about.app && talked && at - talked > RENEW) return void connect(true);
    if (idle && at - Math.max(talked, 0) > 2e4 && answers === "pc" && (await whoAnswers())?.leads === "server") void connect(true);
  }
  async function look() {
    const g = await api("/api/pc");
    if (!g) return;
    gauges = g;
    const quiet = !cap && !mode && !ringing && phase !== "speaking" && phase !== "thinking";
    app.away(g.full === "game" && settings.games || g.full === "film" && quiet);
  }
  function use() {
    web.size = 0.7 + 0.6 * settings.size / 100;
    web.shade = settings.shade / 100;
    web.home = { x: settings.x, y: settings.y };
  }
  var last = now();
  function frame(ms) {
    requestAnimationFrame(frame);
    const v = view(), fps = v.small || v.tuck && web.R < web.u * 0.06 ? web.fine.slow : web.fine.fps;
    if (ms - last < 1e3 / fps - 2) return;
    const dt = clamp((ms - last) / 1e3, 0, 0.1);
    last = ms;
    web.draw(ms, dt, v, line.user, line.arcon);
  }
  void (async () => {
    settings = await app.settings();
    use();
    web.fit();
    addEventListener("resize", () => web.fit());
    app.on("key", call);
    app.on("opened", () => {
      resting = false;
      bigUntil = now() + 3e3;
      wakeAt = now();
    });
    app.on("leaving", () => {
      resting = true;
      line.close();
    });
    app.on("moved", (s) => {
      settings = s;
      use();
      web.fit();
    });
    setInterval(() => {
      drawCaption();
      feel(...mouse, false);
      if (mode === "answer" && !touched && phase === "listening" && now() - doneAt > 25e3) close();
    }, 60);
    setInterval(() => void keepLine(), 1e3);
    setInterval(() => void look(), 3e3);
    void look();
    requestAnimationFrame(frame);
    if (TEST) window.arcon = { hear, view, web, state: () => ({ phase, mode, cap, shown: [...shown.values()], choices, solid, attention, up: line.up, answers }), connect, line, typed, close, openKeys, openType, openTalk, openSettings, openAnswer, call, feel, pause: () => {
      resting = true;
    } };
  })();
})();
