/** What the page can ask of the phone (Hud.java). In a plain browser, for tests, it asks nothing. */

/** Where the page is shown: over everything, only round the camera, there with a card, or nowhere. */
export type Place = 'gone' | 'big' | 'ring' | 'card';
/** x, y and corner: the camera and the rounding of the screen, in the page's units. The others: what the user allowed. */
export type Info = {
  x: number; y: number; corner: number;
  mic: boolean; notes: boolean; over: boolean; assistant: boolean; battery: boolean;
  name: boolean; // it listens for "Hey ARCON"
  xiaomi: boolean; popup: boolean; starts: boolean; // Xiaomi's own permissions: to come up from the background, and to start by itself
  learned: boolean; // it knows how they say its name
  silent: boolean; vpn: boolean;
  light: boolean; quiet: boolean; notices: boolean; contacts: boolean; hands: boolean; // more that it can do by voice
  locked: boolean; // the lock screen is on, and maybe somebody else holds the phone
};
export type Native = {
  ready(): void;
  place(where: Place, width: number, height: number): void;
  blur(dp: number): void;
  info(): string;
  /** Ends the wake word's listening, and gives what it heard since the name. */
  micLive(): string;
  /** What the microphone heard since the last time, as it is. Empty while something else plays or a headset is on. */
  clear(): string;
  /** The microphone is free again, so the wake word may listen. */
  micFree(): void;
  /** The line to ARCON is open: the phone must not put the app to sleep. */
  busy(on: boolean): void;
  notify(text: string): void;
  tick(): void;
  openLink(url: string): void;
  byName(on: boolean): void;
  /** Learn how they say its name; arcon.learned() tells how it goes. false: stop. */
  learn(on: boolean): void;
  /** Let the user unlock the phone; arcon.unlocked() comes when they have. */
  unlock(): void;
  /** Ask the user for one of the things in Info, in the phone's own words. */
  ask(what: string): void;
};
const nothing = () => {};
export const native: Native = (window as any).phone ?? {
  ready: nothing, place: nothing, blur: nothing, micLive: () => '', clear: () => '', micFree: nothing, busy: nothing, notify: nothing, tick: nothing, openLink: nothing, byName: nothing, learn: nothing, ask: nothing, unlock: nothing,
  info: () => JSON.stringify({ x: innerWidth / 2, y: 32, corner: 40, mic: true, notes: true, over: true, assistant: true, battery: true, name: false, xiaomi: false, starts: true, learned: false, popup: true, silent: false, vpn: true, light: true, quiet: true, notices: true, contacts: true }),
};
export const info = (): Info => JSON.parse(native.info());
