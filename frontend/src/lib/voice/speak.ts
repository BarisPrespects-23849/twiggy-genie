/** Reading aloud with a voice of this device. One text at a time; whatever an earlier one still reports is ignored. */
import { pieces } from "./spoken.ts";

type Voice = Pick<SpeechSynthesisVoice, "lang" | "localService" | "default" | "name">;

const ORDER = ["en-in", "en-gb", "en-us", "en"];
/** macOS counts these among its voices. */
const JOKES = /^(albert|bad news|bahh|bells|boing|bubbles|cellos|good news|jester|organ|superstar|trinoids|whisper|wobble|zarvox|fred|junior|kathy|ralph)\b/i;

/**
 * Genie writes English and Hinglish in Latin letters. An Indian English voice says both best; Hindi letters need a Hindi
 * one. Only voices of the device itself: others send the text to a server. Null: there is none.
 */
export function pickVoice<V extends Voice>(all: readonly V[], text: string): V | null {
  const lang = (v: V) => v.lang.toLowerCase().replace("_", "-");
  const own = all.filter((v) => v.localService && !JOKES.test(v.name));
  const wanted = /[ऀ-ॿ]/.test(text) ? ["hi"] : ORDER;
  for (const l of wanted) {
    const fits = own.filter((v) => lang(v) === l || lang(v).startsWith(`${l}-`));
    if (fits.length) return fits.find((v) => v.default) ?? fits[0]!;
  }
  return null;
}

/** A voice that hasn't begun by then will not. */
const PATIENCE = 5000;

export interface Synth {
  speak: (u: SpeechSynthesisUtterance) => void;
  cancel: () => void;
  getVoices: () => SpeechSynthesisVoice[];
  addEventListener: (type: "voiceschanged", then: () => void, options?: { once: boolean }) => void;
}

/** `done(false)`: it could not be read. Returns the way to stop, after which nothing is reported. */
export function speak(synth: Synth, make: (text: string) => SpeechSynthesisUtterance, text: string, done: (whole: boolean) => void): () => void {
  let over = false;
  const timer = setTimeout(() => end(false), PATIENCE);
  const kept: SpeechSynthesisUtterance[] = []; // Chrome forgets the events of an utterance nobody holds
  const end = (whole: boolean) => {
    if (over) return;
    over = true;
    clearTimeout(timer);
    if (!whole) synth.cancel();
    done(whole);
  };
  const begin = () => {
    if (over || kept.length) return;
    const voice = pickVoice(synth.getVoices(), text);
    if (!voice) return;
    const parts = pieces(text);
    synth.cancel(); // whatever another page of this site left behind
    parts.forEach((part, i) => {
      const u = make(part);
      u.voice = voice;
      u.lang = voice.lang;
      u.onstart = () => clearTimeout(timer);
      u.onerror = () => end(false);
      if (i === parts.length - 1) u.onend = () => end(true);
      kept.push(u);
      synth.speak(u);
    });
  };
  synth.addEventListener("voiceschanged", begin, { once: true }); // Chrome loads them after the first question
  begin();
  return () => {
    if (over) return;
    over = true;
    clearTimeout(timer);
    synth.cancel();
  };
}
