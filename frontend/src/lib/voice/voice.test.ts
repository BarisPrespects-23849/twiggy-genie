import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mock, test } from "node:test";

import { listen, transcript, type Phase, type Problem, type Recognition } from "./listen.ts";
import { roman } from "./roman.ts";
import { pickVoice, speak, type Synth } from "./speak.ts";
import { pieces, spoken } from "./spoken.ts";
import { forgetHabits, joined, readHabit, Voice, writeHabit } from "./voice.ts";

/** A stand-in for the browser's recogniser. It shows how the app reacts to events, and nothing about real speech. */
class Fake implements Recognition {
  static made: Fake[] = [];
  lang = "";
  continuous = true;
  interimResults = false;
  maxAlternatives = 0;
  onstart: Recognition["onstart"] = null;
  onresult: Recognition["onresult"] = null;
  onerror: Recognition["onerror"] = null;
  onend: Recognition["onend"] = null;
  calls: string[] = [];
  constructor() {
    Fake.made.push(this);
  }
  start() {
    this.calls.push("start");
  }
  stop() {
    this.calls.push("stop");
  }
  abort() {
    this.calls.push("abort");
  }
  says(...parts: string[]) {
    this.onresult?.({ results: parts.map((transcript) => [{ transcript }]) });
  }
}

function recording() {
  const seen = { phases: [] as Phase[], heard: [] as string[], ends: [] as (Problem | null)[] };
  const fake = new Fake();
  const it = listen(() => fake, "en-IN", { phase: (p) => seen.phases.push(p), heard: (t) => seen.heard.push(t), end: (p) => seen.ends.push(p) });
  return { seen, fake, it };
}

test("what was said is put together once, also where every part repeats the beginning", () => {
  const parts = (...all: string[]) => transcript(all.map((transcript) => [{ transcript }]));
  assert.equal(parts("two masala", " dosa please"), "two masala dosa please");
  assert.equal(parts("two", "two masala", "two masala dosa"), "two masala dosa");
  assert.equal(parts("", "  "), "");
});

test("a recording reports what it hears and ends once", () => {
  const { seen, fake } = recording();
  assert.equal(fake.lang, "en-IN");
  assert.equal(fake.continuous, false);
  fake.onstart?.();
  fake.says("one");
  fake.says("one dosa");
  const late = fake.onend;
  fake.onend?.();
  late?.();
  assert.deepEqual(seen, { phases: ["listening"], heard: ["one", "one dosa"], ends: [null] });
});

test("nothing of a dropped recording arrives any more", () => {
  const { seen, fake, it } = recording();
  const { onresult, onend, onerror } = fake;
  it.drop();
  onresult?.({ results: [[{ transcript: "too late" }]] });
  onerror?.({ error: "network" });
  onend?.();
  assert.deepEqual(seen.ends, []);
  assert.deepEqual(fake.calls, ["start", "abort"]);
  assert.equal(fake.onresult, null);
});

test("every way it can go wrong has a name, and words that were heard outweigh the silence after them", () => {
  const all: [string, Problem][] = [
    ["not-allowed", "blocked"],
    ["service-not-allowed", "blocked"],
    ["audio-capture", "no_microphone"],
    ["network", "no_service"],
    ["language-not-supported", "no_language"],
    ["no-speech", "silence"],
    ["aborted", "interrupted"],
    ["something new", "failed"],
  ];
  for (const [error, problem] of all) {
    const { seen, fake } = recording();
    fake.onerror?.({ error });
    fake.onend?.();
    assert.deepEqual(seen.ends, [problem], error);
  }
  const { seen, fake } = recording();
  fake.says("one dosa");
  fake.onerror?.({ error: "no-speech" });
  fake.onend?.();
  assert.deepEqual(seen.ends, [null]);
});

test("a browser that refuses to start, or never says that it is done, does not leave the microphone on", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
    const ends: (Problem | null)[] = [];
    listen(
      () => {
        throw new Error("no");
      },
      "en-IN",
      { phase: () => {}, heard: () => {}, end: (p) => ends.push(p) },
    );
    mock.timers.tick(1);
    assert.deepEqual(ends, ["failed"]);

    const quiet = recording();
    quiet.fake.onstart?.();
    mock.timers.tick(10_000);
    assert.deepEqual(quiet.fake.calls, ["start", "stop"]);
    mock.timers.tick(1500);
    assert.deepEqual(quiet.fake.calls, ["start", "stop", "abort"]);
    assert.deepEqual(quiet.seen.ends, ["silence"]);

    const stopped = recording();
    stopped.fake.onstart?.();
    stopped.it.finish();
    mock.timers.tick(1500);
    assert.deepEqual(stopped.seen.ends, [null]); // pressing stop is not a mistake
  } finally {
    mock.timers.reset();
  }
});

test("Hindi is written the way the server's safety rules read it", () => {
  const said = JSON.parse(readFileSync(new URL("../../../../backend/tests/fixtures/spoken_hindi.json", import.meta.url), "utf8")) as { hindi: string; roman: string }[];
  for (const s of said) assert.equal(roman(s.hindi), s.roman);
  assert.equal(roman("दो पनीर टिक्का और १ नमकीन"), "do paneer tikka aur 1 namkeen");
  assert.equal(roman("Two dosas, please"), "Two dosas, please");
  assert.doesNotMatch(roman("क़ीमत ज़्यादा ढूँढ ऋषि ॐ ॲप"), /[ऀ-ॿ]/);
});

test("prices, amounts and times are said, not spelled", () => {
  const all: [string, string][] = [
    ["1) Kadai Paneer at Copper Ladle, ₹290, ~32 min; 2) Pav Bhaji, ₹1, ~1 min", "Option 1: Kadai Paneer at Copper Ladle, 290 rupees, about 32 minutes. Option 2: Pav Bhaji, 1 rupee, about 1 minute"],
    ["2 × Masala Dosa (Regular) (₹1,280).", "2 Masala Dosa, Regular, 1280 rupees."],
    ["This order is ₹2,480, above your budget of ₹500.", "This order is 2480 rupees, above your budget of 500 rupees."],
    ["around 19:51 IST", "around 7:51 pm"],
    ["at 00:05 IST or 12:00 IST", "at 12:05 am or 12 pm"],
    ["Which one? (Reply 1–3)", "Which one? Reply 1 to 3."],
    ["say “track my order” any time", "say track my order any time"],
    ["I can't, it's 3.5 km away", "I can't, it's 3.5 kilometres away"],
  ];
  for (const [text, said] of all) assert.equal(spoken(text), said);
});

test("links, addresses, numbers of people and ids are not read out", () => {
  const said = spoken("Ask a.b@example.com or +91 98765 43210, see https://example.com/x?y=1 for D0001, order 0b0e7a52-7a0b-4c44-9a56-0f6a4c1d2e3f with cnf_abcDEF123456 ✅");
  assert.doesNotMatch(said, /@|http|D0001|0b0e|cnf|98765|✅/);
});

test("long replies are read in pieces, whole sentences each", () => {
  const text = "One sentence is here. ".repeat(20).trim();
  const all = pieces(text);
  assert.ok(all.length > 1 && all.every((p) => p.length <= 180 && p.endsWith(".")));
  assert.equal(all.join(" "), text);
});

const v = (name: string, lang: string, localService = true) => ({ name, lang, localService, default: false });
test("an Indian voice of the device is preferred, and none that sends the text away is used", () => {
  const all = [v("Samantha", "en-US"), v("Google UK", "en-GB", false), v("Rishi", "en_IN"), v("Lekha", "hi-IN")];
  assert.equal(pickVoice(all, "Two dosas")?.name, "Rishi");
  assert.equal(pickVoice(all, "दो डोसा")?.name, "Lekha");
  assert.equal(pickVoice([all[1]!], "Two dosas"), null);
  assert.equal(pickVoice([v("Zarvox", "en-US"), v("Samantha", "en-US")], "x")?.name, "Samantha");
});

function synth(voices = [v("Rishi", "en-IN")]) {
  const said: SpeechSynthesisUtterance[] = [];
  const made = { cancels: 0, late: () => {} };
  const it: Synth = {
    speak: (u) => void said.push(u),
    cancel: () => void made.cancels++,
    getVoices: () => voices as SpeechSynthesisVoice[],
    addEventListener: (_, then) => void (made.late = then),
  };
  return { it, said, made, voices };
}
const utter = (text: string) => ({ text }) as SpeechSynthesisUtterance;
const event = {} as SpeechSynthesisEvent & SpeechSynthesisErrorEvent;

test("reading ends once: at the end, or by a stop that nobody hears of", () => {
  const ends: boolean[] = [];
  const a = synth();
  speak(a.it, utter, "Hello.", (whole) => ends.push(whole));
  a.said[0]!.onstart?.(event);
  a.said[0]!.onend?.(event);
  assert.deepEqual(ends, [true]);
  const stop = speak(a.it, utter, "Again.", (whole) => ends.push(whole));
  stop();
  a.said[1]!.onerror?.(event); // browsers report a cancelled voice as an error
  assert.deepEqual(ends, [true]);
});

test("voices that load late are waited for, and a device without any says so", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  try {
    const ends: boolean[] = [];
    const a = synth([]);
    speak(a.it, utter, "Hello.", (whole) => ends.push(whole));
    assert.equal(a.said.length, 0);
    a.voices.push(v("Rishi", "en-IN"));
    a.made.late();
    assert.equal(a.said.length, 1);
    a.said[0]!.onend?.(event);
    speak(synth([]).it, utter, "Hello.", (whole) => ends.push(whole));
    mock.timers.tick(5000);
    assert.deepEqual(ends, [true, false]);
  } finally {
    mock.timers.reset();
  }
});

function voices() {
  const speaker = synth();
  const it = new Voice({ recognition: () => Fake, synth: () => speaker.it, utterance: utter });
  return { it, speaker, last: () => Fake.made.at(-1)! };
}

test("the microphone silences the voice, and the voice closes the microphone", () => {
  const { it, last } = voices();
  const kept: string[] = [];
  it.read("t1", "Hello.");
  assert.equal(it.getSnapshot().reading, "t1");
  it.listen("box", "en-IN", (h) => kept.push(h));
  assert.equal(it.getSnapshot().reading, null);
  last().says("two dosas");
  assert.equal(it.getSnapshot().ear?.heard, "two dosas");
  it.read("t2", "Hello.");
  assert.equal(it.getSnapshot().ear, null);
  assert.deepEqual(kept, ["two dosas"]); // what is on screen stays
});

test("leaving takes half a sentence along, and nothing of it reaches the next conversation", () => {
  const { it, last } = voices();
  const kept: string[] = [];
  it.listen("box", "en-IN", (h) => kept.push(h));
  const old = last();
  const { onresult, onend } = old;
  old.says("cancel my");
  it.leave();
  it.listen("box", "hi-IN", (h) => kept.push(h));
  onresult?.({ results: [[{ transcript: "cancel my order" }]] });
  onend?.();
  assert.equal(it.getSnapshot().ear?.heard, "");
  assert.deepEqual(kept, []);
});

test("a problem belongs to its box, and what was heard before it is kept", () => {
  const { it, last } = voices();
  const kept: string[] = [];
  it.listen("box", "en-IN", (h) => kept.push(h));
  last().says("two dosas");
  last().onerror?.({ error: "network" });
  last().onend?.();
  assert.deepEqual(kept, ["two dosas"]);
  assert.deepEqual(it.getSnapshot().trouble, { owner: "box", problem: "no_service", tongue: "en-IN" });
});

test("speech goes behind the draft", () => {
  assert.equal(joined("", "two dosas"), "two dosas");
  assert.equal(joined("For lunch", "two dosas"), "For lunch two dosas");
  assert.equal(joined("For lunch ", "two dosas"), "For lunch two dosas");
  assert.equal(joined("For lunch", ""), "For lunch");
});

test("the choice is kept for one account and goes with the log-out", () => {
  const kept = new Map<string, string>([["other", "x"]]);
  const store = {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, value: string) => void kept.set(k, value),
    removeItem: (k: string) => void kept.delete(k),
    key: (i: number) => [...kept.keys()][i] ?? null,
    get length() {
      return kept.size;
    },
  };
  writeHabit(store, "a", { told: true, tongue: "hi-IN" });
  assert.deepEqual(readHabit(store, "a"), { told: true, tongue: "hi-IN" });
  assert.deepEqual(readHabit(store, "b"), { told: false, tongue: "en-IN" });
  forgetHabits(store);
  assert.deepEqual([...kept.keys()], ["other"]);
});
