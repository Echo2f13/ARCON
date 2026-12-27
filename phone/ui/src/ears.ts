/** The phone's microphone. It is only open while ARCON listens, and what is said before the line is there is kept. */
import { native } from './native';

const GOAL = 0.08, MOST = 6; // how loud a voice should be, and how many times louder it is made at the most

export class Ears {
  private context: AudioContext | null = null;
  private hold: AudioWorkletNode | null = null;
  private stream: MediaStream | null = null;
  private source: AudioNode | null = null;
  private meter: AnalyserNode | null = null;
  private samples = new Uint8Array(512);
  private out: AudioNode | null = null;
  private opening = 0;
  private last = 0; private at = 0; private gain = 0; private peak = GOAL; // where the last piece of clear sound ended
  private echoUntil = 0; private echo = false;
  private asked = 0; private used = 0;
  /** Whether the microphone as it is may be used. ARCON at home can switch that off. */
  plain = localStorage.getItem('arcon-ears') !== 'cleaned';

  /** says: how loud ARCON talks now. */
  constructor(private says: () => number) {}

  /** How much of the sound was the clear one, in percent. */
  get clear() { return this.asked ? Math.round(100 * this.used / this.asked) : 0; }

  get on() { return !!this.stream; }

  /** Begin to listen. False if the microphone cannot be used. */
  async open(): Promise<boolean> {
    if (this.stream) return true;
    const turn = ++this.opening;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      if (turn !== this.opening) { stream.getTracks().forEach((t) => t.stop()); return true; } // closed in the meantime
      this.stream = stream;
      await this.ready();
      this.meter = this.context!.createAnalyser();
      this.meter.fftSize = 512;
      this.source = this.context!.createMediaStreamSource(stream);
      this.hold!.port.postMessage('begin');
      this.source.connect(this.meter);
      this.source.connect(this.hold!);
      return true;
    } catch (e) {
      console.warn(`No microphone: ${e}`);
      this.close();
      return false;
    }
  }

  /** A track for a new line. It carries silence while the microphone is off. */
  async track(): Promise<MediaStream> {
    await this.ready();
    const out = this.context!.createMediaStreamDestination();
    if (this.out) this.hold!.disconnect(this.out);
    this.hold!.connect(out);
    this.out = out;
    return out.stream;
  }

  /** The line is there: send what was kept, and go on live. */
  go() { this.hold?.port.postMessage('go'); }
  /** Keep again, for the next line. */
  keep() { this.hold?.port.postMessage('hold'); }

  close() {
    this.opening++;
    if (!this.stream) return;
    this.stream.getTracks().forEach((t) => t.stop());
    this.source?.disconnect(); // a stopped microphone still sends silence
    this.stream = this.meter = this.source = null;
    this.hold?.port.postMessage('end');
    native.micFree();
  }

  /** No line and no microphone: use no power. */
  rest() { this.close(); void this.context?.suspend(); }

  get level(): number {
    if (!this.meter) return 0;
    this.meter.getByteTimeDomainData(this.samples);
    let sum = 0;
    for (const s of this.samples) sum += ((s - 128) / 128) ** 2;
    return Math.min(1, Math.sqrt(sum / this.samples.length) * 5);
  }

  private async ready() {
    if (this.hold) return void (this.context!.state === 'suspended' && (await this.context!.resume()));
    this.context = new AudioContext();
    await this.context.audioWorklet.addModule('hold.js');
    this.hold = new AudioWorkletNode(this.context, 'hold', { outputChannelCount: [1], channelCount: 1, channelCountMode: 'explicit' });
    // If it says so after the end, the phone would wait for this microphone for ever and not hear its name.
    this.hold.port.onmessage = ({ data }) => { if (data === 'more') this.more(); else if (this.stream) this.before(native.micLive()); };
    const silent = new GainNode(this.context, { gain: 0 }); // a sound part only works while it leads somewhere
    this.hold.connect(silent).connect(this.context.destination);
  }

  /** What the wake word's ears heard until this microphone was open. */
  private before(text: string) {
    this.last = this.at = 0;
    this.peak = GOAL;
    this.used = this.asked = 0;
    if (text) this.hold!.port.postMessage({ first: this.sound(text) });
  }

  /** The next bit of the microphone as it is. While ARCON talks the cleaned sound is used, or it would hear itself. */
  private more() {
    if (!this.stream) return;
    const now = performance.now(), before = this.echo, text = native.clear();
    if (this.says() > 0.01) this.echoUntil = now + 600; // its voice comes out of the speaker a little later than it is measured
    const echo = (this.echo = now < this.echoUntil);
    if (echo !== before || !this.asked) this.hold!.port.postMessage({ echo });
    this.asked++;
    if (!text || echo || !this.plain) return;
    this.used++;
    this.hold!.port.postMessage({ clear: this.sound(text) });
  }

  /** Sound as text (16 bit, 16 kHz) at the page's own rate, going on where the last piece ended, and as loud as a voice close by. */
  private sound(text: string): Float32Array {
    const raw = atob(text), n = raw.length >> 1, from = new Float32Array(n + 1), step = 16000 / this.context!.sampleRate;
    from[0] = this.last;
    let sum = 0;
    for (let i = 0; i < n; i++) { const s = ((raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8)) << 16 >> 16) / 32768; from[i + 1] = s; sum += s * s; }
    const long = n / 16000, loud = Math.sqrt(sum / Math.max(1, n));
    this.peak = Math.max(loud, this.peak * Math.pow(0.7, long)); // up within some seconds when they talk softly, down at once
    const gain = Math.min(MOST, Math.max(1, GOAL / Math.max(this.peak, 1e-5))), was = this.gain || gain;
    const out = new Float32Array(Math.max(0, Math.ceil((n - this.at) / step)));
    let x = this.at;
    for (let i = 0; i < out.length; i++, x += step) {
      const j = Math.min(n - 1, Math.floor(x)), s = from[j] + (from[j + 1] - from[j]) * (x - j);
      out[i] = Math.max(-1, Math.min(1, s * (was + (gain - was) * i / out.length)));
    }
    this.at = Math.max(0, x - n); // a rounding error below 0 would be no sound at all
    this.last = from[n];
    this.gain = gain;
    return out;
  }
}
