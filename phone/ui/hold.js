// Keeps what the user says from the first moment, and sends it on once the line to ARCON is there. Then it catches up by
// leaving out silence. Two kinds of sound come in. "Cleaned" is what Android makes for calls: without ARCON's own voice, but a
// soft voice or one further away gets lost in it. "Clear" is the microphone as it is. So clear is used, and cleaned only while
// ARCON talks, or when there is no clear sound.
const FRAME = 128;
registerProcessor('hold', class extends AudioWorkletProcessor {
  constructor() {
    super();
    this.first = []; // what was said before this microphone was open, from the wake word's own ears
    this.kept = [];
    this.spare = []; // cleaned sound, in case no clear sound comes
    this.rest = new Float32Array(0);
    this.cleaned = this.echo = this.open = this.live = this.flowing = false;
    this.quiet = this.count = 0;
    this.floor = 1;
    this.port.onmessage = ({ data }) => {
      if (data === 'go') this.open = true;
      else if (data === 'begin') { this.live = this.cleaned = this.echo = false; this.spare = []; this.rest = new Float32Array(0); } // tell when the microphone is there
      else if (data === 'end') { this.spare = []; if (!this.open) { this.first = []; this.kept = []; } }
      else if (data === 'hold') this.open = false;
      else if ('echo' in data) { this.echo = data.echo; if (data.echo) this.clean(); }
      else if (data.first) this.cut(data.first, this.first);
      else if (!this.echo) { this.cleaned = false; this.spare = []; this.cut(data.clear, this.kept); }
    };
  }
  clean() { this.cleaned = true; this.kept.push(...this.spare); this.spare = []; this.rest = new Float32Array(0); }
  cut(sound, into) {
    const all = new Float32Array(this.rest.length + sound.length);
    all.set(this.rest); all.set(sound, this.rest.length);
    let i = 0;
    for (; i + FRAME <= all.length; i += FRAME) into.push(all.slice(i, i + FRAME));
    this.rest = all.slice(i);
  }
  process([input], [output]) {
    if (input[0]) {
      if (!this.live) { this.live = true; this.port.postMessage('live'); }
      if (++this.count % 8 === 0) this.port.postMessage('more');
      if (this.cleaned) this.kept.push(input[0].slice());
      else if (this.spare.push(input[0].slice()) > sampleRate * 0.15 / FRAME) this.clean();
      if (this.kept.length > sampleRate * 12 / FRAME) this.kept.splice(0, this.kept.length - Math.round(sampleRate * 12 / FRAME));
    }
    if (!this.open || !output[0]) return true;
    // Clear sound comes in small packets, so a little of it has to be there before it begins.
    const waiting = this.cleaned ? 8 : 24;
    if (!this.flowing && !this.first.length && this.kept.length < (this.cleaned ? 1 : 16)) return true;
    this.flowing = true;
    for (;;) {
      const from = this.first.length ? this.first : this.kept, frame = from.shift();
      if (!frame) { this.flowing = false; break; }
      let sum = 0;
      for (const s of frame) sum += s * s;
      const loud = sum / FRAME;
      this.floor += (loud - this.floor) * (loud < this.floor ? 0.05 : 0.0005);
      this.quiet = loud < Math.max(0.000016, Math.min(0.0004, this.floor * 3)) ? this.quiet + 1 : 0;
      if (this.quiet > sampleRate * 0.25 / FRAME && this.first.length + this.kept.length > waiting) continue;
      output[0].set(frame);
      break;
    }
    return true;
  }
});
