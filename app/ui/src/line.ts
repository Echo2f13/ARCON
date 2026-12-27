/** The line to ARCON: the microphone, its voice, and the messages that go with them. */

export type Message = { type: string; data: any };

export class Line {
  spoken = localStorage.getItem('arcon-voice') !== 'off';
  mic: MediaStream | null = null;
  device = ''; // "phone": what they say without naming a device is for the phone
  clear?: () => number; // the phone: how much of the sound was the microphone as it is, in percent
  locked = false; // the phone is locked, so maybe somebody else holds it: ARCON does only what is fine for anybody
  private peer: RTCPeerConnection | null = null;
  private room: MediaStream | null = null; // the microphone without the filters that take music for noise, while ARCON listens to a song
  private audio: AudioContext | null = null;
  private hears: AnalyserNode | null = null;
  private says: AnalyserNode | null = null;
  private channel: RTCDataChannel | null = null;
  private ping = 0;
  private samples = new Uint8Array(512);

  constructor(private speaker: HTMLAudioElement, private heard: (m: Message) => void, private lost: () => void, private test: boolean, private ears?: () => Promise<MediaStream>) {}

  get up() { return this.channel?.readyState === 'open'; }
  get listening() { return !!this.mic?.getAudioTracks()[0]?.enabled; }
  /** How loud the user and ARCON are, 0 to 1. */
  get user() { return this.listening ? this.level(this.hears) : 0; }
  get arcon() { return this.level(this.says); }

  /** quiet: without "ARCON online", because the line was only renewed. */
  async open(voice: string, quiet: boolean, muted: boolean, named: boolean): Promise<'up' | 'no mic' | 'down'> {
    this.close();
    this.audio = new AudioContext();
    let blocked = false;
    try {
      // the phone app brings its own ears, which begin to listen before the line is there
      this.mic = await (this.ears?.() ?? navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }));
      this.mic.getAudioTracks()[0].enabled = !muted;
      this.hears = this.meter(this.mic);
    } catch { blocked = true; }
    try {
      const input = this.mic ?? this.audio.createMediaStreamDestination().stream; // silence, when only typing
      const peer = (this.peer = new RTCPeerConnection());
      peer.addTransceiver(input.getAudioTracks()[0], { direction: 'sendrecv', streams: [input] });
      peer.ontrack = (e) => {
        const stream = e.streams[0] ?? new MediaStream([e.track]);
        this.speaker.srcObject = stream;
        void this.speaker.play().catch(console.error);
        this.says = this.meter(stream);
      };
      const channel = (this.channel = peer.createDataChannel('chat', { ordered: true }));
      channel.onmessage = (e) => this.read(e.data);
      const opened = new Promise<void>((done) => { channel.onopen = () => done(); });
      peer.onconnectionstatechange = () => {
        if (peer === this.peer && ['failed', 'closed'].includes(peer.connectionState)) this.drop();
      };
      channel.onclose = () => { if (peer === this.peer) this.drop(); };
      await peer.setLocalDescription(await peer.createOffer());
      if (peer.iceGatheringState !== 'complete') {
        await new Promise<void>((done) => {
          peer.onicegatheringstatechange = () => peer.iceGatheringState === 'complete' && done();
          setTimeout(done, 2000);
        });
      }
      const answer = await fetch('/api/offer', {
        method: 'POST',
        body: JSON.stringify({ sdp: peer.localDescription!.sdp, type: 'offer', request_data: { voice, named, quiet: quiet || !this.spoken, ...(this.device && { device: this.device }), ...(this.locked && { locked: true }), ...(this.test && { test: 'app', here: true }) } }),
      });
      if (!answer.ok) throw new Error(`ARCON answered ${answer.status}`);
      await peer.setRemoteDescription(await answer.json());
      await Promise.race([opened, new Promise((_, no) => setTimeout(() => no(new Error('No answer')), 15000))]);
      let seconds = 0;
      this.ping = window.setInterval(() => {
        if (!this.up) return;
        channel.send(`ping: ${Date.now()}`);
        if (++seconds % 30 === 0) void this.quality();
      }, 1000);
      if (quiet && this.spoken) this.tell('quiet', false);
      return blocked ? 'no mic' : 'up';
    } catch (e) {
      console.warn(String(e));
      this.close();
      return 'down';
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
  private async quality() {
    if (!this.peer || !this.up) return;
    let lost = 0, delay = 0, sent = 0;
    (await this.peer.getStats()).forEach((s: any) => {
      if (s.type === 'remote-inbound-rtp' && s.kind === 'audio') { lost = s.packetsLost ?? 0; delay = Math.round((s.roundTripTime ?? 0) * 1000); }
      if (s.type === 'outbound-rtp' && s.kind === 'audio') sent = s.packetsSent ?? 0;
    });
    if (sent) this.tell('way', { lost, sent, delay, ...(this.clear && { clear: this.clear() }) });
  }

  private drop() {
    this.close();
    this.lost();
  }

  mute(muted: boolean) {
    const track = this.mic?.getAudioTracks()[0];
    if (track) track.enabled = !muted;
    if (muted) void this.hearRoom(false);
  }

  speak(aloud: boolean) {
    this.spoken = aloud;
    localStorage.setItem('arcon-voice', aloud ? 'on' : 'off');
    this.tell('quiet', !aloud);
  }

  say(content: string) { this.send('send-text', { content, options: { run_immediately: true, audio_response: true } }); }
  tell(what: string, value: unknown = true) { this.send('client-message', { t: what, d: value }); }

  /** "What song is this?": send the plain sound of the room for a few seconds. */
  async hearRoom(on: boolean) {
    const sender = this.peer?.getSenders().find((s) => s.track?.kind === 'audio');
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
      this.room = null; // then it listens with the filters
    }
  }

  private read(raw: string) {
    let m: { label?: string; type?: string; data?: any };
    try { m = JSON.parse(raw); } catch { return; }
    if (m.label === 'rtvi-ai' && m.type) this.heard({ type: m.type, data: m.data ?? {} });
  }

  private send(type: string, data: object) {
    if (this.up) this.channel!.send(JSON.stringify({ label: 'rtvi-ai', id: crypto.randomUUID(), type, data }));
  }

  private meter(stream: MediaStream): AnalyserNode {
    const node = this.audio!.createAnalyser();
    node.fftSize = 512;
    this.audio!.createMediaStreamSource(stream).connect(node);
    return node;
  }

  private level(node: AnalyserNode | null): number {
    if (!node) return 0;
    node.getByteTimeDomainData(this.samples);
    let sum = 0;
    for (const s of this.samples) sum += ((s - 128) / 128) ** 2;
    return Math.min(1, Math.sqrt(sum / this.samples.length) * 5);
  }
}
