/**
 * The one microphone and the one voice of this page. Whoever listens or reads is known here, so starting one thing ends
 * the other, and leaving a conversation or the account ends both. Nothing is recorded, stored or sent to our server.
 */
import { listen, type Phase, type Problem, type Recognition, type Recording } from "./listen.ts";
import { roman } from "./roman.ts";
import { speak, type Synth } from "./speak.ts";

/** The draft with what was heard behind it. */
export const joined = (text: string, heard: string): string => (text && heard && !/\s$/.test(text) ? `${text} ${heard}` : text + heard);

export type Tongue = "en-IN" | "hi-IN";

export interface VoiceState {
  /** The message box that listens, and what it heard so far. It is not part of the draft yet. */
  ear: { owner: string; phase: Phase; heard: string; tongue: Tongue } | null;
  /** What went wrong last, for the box it happened in. */
  trouble: { owner: string; problem: Problem; tongue: Tongue } | null;
  /** The reply being read, or the one that could not be. */
  reading: string | null;
  mute: string | null;
}

export interface Devices {
  recognition: () => (new () => Recognition) | undefined;
  synth: () => Synth | undefined;
  utterance: (text: string) => SpeechSynthesisUtterance;
}

const QUIET: VoiceState = { ear: null, trouble: null, reading: null, mute: null };

export class Voice {
  private state = QUIET;
  private readonly devices: Devices;
  private readonly listeners = new Set<() => void>();
  private recording: Recording | null = null;
  private keep: ((heard: string) => void) | null = null;
  private hush: (() => void) | null = null;

  constructor(devices: Devices) {
    this.devices = devices;
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };
  getSnapshot = () => this.state;
  canListen = () => this.devices.recognition() !== undefined;
  canRead = () => this.devices.synth() !== undefined;

  private set(change: Partial<VoiceState>): void {
    this.state = { ...this.state, ...change };
    for (const listener of this.listeners) listener();
  }

  /** `keep` takes the words into the draft, once, when the recording is over. */
  listen(owner: string, tongue: Tongue, keep: (heard: string) => void): void {
    const Recognizer = this.devices.recognition();
    if (!Recognizer) return;
    this.stop();
    this.keep = keep;
    this.set({ ear: { owner, phase: "waiting", heard: "", tongue }, trouble: null });
    this.recording = listen(() => new Recognizer(), tongue, {
      phase: (phase) => this.state.ear && this.set({ ear: { ...this.state.ear, phase } }),
      heard: (text) => this.state.ear && this.set({ ear: { ...this.state.ear, heard: roman(text) } }),
      end: (problem) => this.close(true, problem),
    });
  }

  /** Stop listening. The last words may still come. */
  finish = (): void => this.recording?.finish();
  /** Stop and forget what was said. */
  cancel = (): void => this.close(false);
  /** Stop now, with what is on screen: the person types on, or goes elsewhere. */
  settle = (): void => this.close(true);

  private close(whole: boolean, problem: Problem | null = null): void {
    const { ear } = this.state;
    const keep = this.keep;
    this.recording?.drop();
    this.recording = this.keep = null;
    if (!ear) return;
    if (whole && ear.heard) keep?.(ear.heard);
    this.set({ ear: null, trouble: problem && { owner: ear.owner, problem, tongue: ear.tongue } });
  }

  forgive = (): void => {
    if (this.state.trouble) this.set({ trouble: null });
  };

  read(id: string, text: string): void {
    const synth = this.devices.synth();
    if (!synth) return;
    this.stop();
    this.set({ reading: id, mute: null });
    this.hush = speak(synth, this.devices.utterance, text, (whole) => {
      this.hush = null;
      this.set({ reading: null, mute: whole ? null : id });
    });
  }

  /** Stop reading. */
  silence = (): void => {
    this.hush?.();
    this.hush = null;
    if (this.state.reading || this.state.mute) this.set({ reading: null, mute: null });
  };

  /** Both at once, for something else on the same page. */
  stop = (): void => {
    this.settle();
    this.silence();
  };

  /** The person went to another conversation or logged out: half a sentence belongs to neither. */
  leave = (): void => {
    this.cancel();
    this.silence();
    this.forgive();
  };
}

type Legacy = typeof globalThis & { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition };

export const voice = new Voice({
  recognition: () => {
    const w = globalThis as Legacy;
    return w.SpeechRecognition ?? w.webkitSpeechRecognition;
  },
  synth: () => (globalThis as { speechSynthesis?: SpeechSynthesis }).speechSynthesis,
  utterance: (text) => new SpeechSynthesisUtterance(text),
});

// ---- What this browser remembers for an account, until its log-out ------------------------------------------------------

const NAME = "voice ";
export interface Habit {
  /** The person was told where the sound may go. */
  told: boolean;
  tongue: Tongue;
}

export function readHabit(store: Pick<Storage, "getItem">, account: string): Habit {
  try {
    const kept = JSON.parse(store.getItem(NAME + account) ?? "{}") as Partial<Habit>;
    return { told: kept.told === true, tongue: kept.tongue === "hi-IN" ? "hi-IN" : "en-IN" };
  } catch {
    return { told: false, tongue: "en-IN" };
  }
}
export const writeHabit = (store: Pick<Storage, "setItem">, account: string, habit: Habit): void => store.setItem(NAME + account, JSON.stringify(habit));
export function forgetHabits(store: Pick<Storage, "key" | "length" | "removeItem">): void {
  const keys = Array.from({ length: store.length }, (_, i) => store.key(i)!);
  for (const key of keys) if (key.startsWith(NAME)) store.removeItem(key);
}
