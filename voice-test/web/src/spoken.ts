/** Shows an answer word by word as it is heard. What the user cuts off is never shown. */
export class Spoken {
  private written = '';
  private waiting: [string, number][] = [];
  private came = false;
  private late = 0;
  /** Whether this ARCON sends the words with the sound. An older one does not; then the text shows as it is written. */
  able = false;

  /** show adds text to the answer. aloud: whether the voice is on here; without it the text shows as it is written. */
  constructor(private show: (text: string) => void, private aloud: () => boolean) {}

  /** The user said something new. */
  begin() {
    this.drop();
    this.came = false;
  }

  /** The answer as it is being written, some seconds ahead of the voice. */
  write(text: string) {
    if (!this.aloud() || !this.able) this.show(text);
    else this.written += text;
  }

  /** Words of the sound that begins now, with the thousandths of a second until each. */
  words(list: [string, number][]) {
    if (!this.aloud()) return;
    if (!this.able) { this.able = true; return; } // this answer is there in full already
    this.came = true;
    this.written = '';
    clearTimeout(this.late);
    this.flush();
    for (const [word, after] of list) {
      if (after < 20) { this.show(`${word} `); continue; }
      const id = window.setTimeout(() => { this.waiting.shift(); this.show(`${word} `); }, after);
      this.waiting.push([word, id]);
    }
  }

  /** All is written. If no voice comes, for example because it failed, the text is shown anyway. */
  ended() {
    clearTimeout(this.late);
    this.late = window.setTimeout(() => { if (!this.came && this.written) { this.show(this.written); this.written = ''; } }, 6000);
  }

  /** The voice has finished: what is still waiting was said. */
  flush() {
    const rest = this.waiting;
    this.waiting = [];
    for (const [word, id] of rest) { clearTimeout(id); this.show(`${word} `); }
  }

  /** The user cut in. */
  drop() {
    for (const [, id] of this.waiting) clearTimeout(id);
    this.waiting = [];
    this.written = '';
    clearTimeout(this.late);
  }
}
