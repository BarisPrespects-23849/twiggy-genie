/**
 * One recording with the browser's own speech recognition, from the press to its end. Each recording is a closure of its
 * own: once it is over or dropped, nothing the browser still sends for it can reach anybody.
 *
 * It ends by itself when the person pauses. The microphone never stays open waiting, and a second press adds to the text.
 */

/** The part of the browser's SpeechRecognition that is used here. TypeScript doesn't know it. */
export interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start(): void;
  stop(): void;
  abort(): void;
  onstart: (() => void) | null;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
}

export type Phase = "waiting" | "listening" | "finishing";
export type Problem = "blocked" | "no_microphone" | "no_service" | "no_language" | "silence" | "interrupted" | "failed";

const PROBLEMS: Record<string, Problem> = {
  "not-allowed": "blocked",
  "service-not-allowed": "blocked",
  "audio-capture": "no_microphone",
  network: "no_service",
  "language-not-supported": "no_language",
  "no-speech": "silence",
  aborted: "interrupted",
};

/** Some browsers never report silence, and some never say that they are done. */
const SILENCE = 10_000;
const LAST_WORDS = 1500;
/** Nobody dictates an order for longer, and an open microphone needs an end. */
const LONGEST = 60_000;

/** What was said so far. Chrome on Android repeats the beginning in every part, so a part that holds the text so far replaces it. */
export function transcript(results: ArrayLike<ArrayLike<{ transcript: string }>>): string {
  let text = "";
  for (const result of Array.from(results)) {
    const part = (result[0]?.transcript ?? "").replace(/\s+/g, " ").trim();
    if (!part) continue;
    text = !text || part.toLowerCase().startsWith(text.toLowerCase()) ? part : `${text} ${part}`;
  }
  return text;
}

export interface Recording {
  /** Stop listening and take what was said. */
  finish: () => void;
  /** Stop at once. Nothing more is reported, not even the end. */
  drop: () => void;
}

export function listen(
  make: () => Recognition,
  lang: string,
  on: { phase: (phase: Phase) => void; heard: (text: string) => void; end: (problem: Problem | null) => void },
): Recording {
  let recognition: Recognition | null = null;
  let over = false;
  let asked = false; // the person pressed stop
  let closing = false;
  let heard = "";
  let problem: Problem | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let longest: ReturnType<typeof setTimeout> | undefined;

  const close = () => {
    over = true;
    clearTimeout(timer);
    clearTimeout(longest);
    if (recognition) recognition.onstart = recognition.onresult = recognition.onerror = recognition.onend = null;
  };
  const abort = () => {
    try {
      recognition?.abort();
    } catch {
      // It had not begun, or was over already.
    }
  };
  const end = () => {
    if (over) return;
    close();
    // Whoever said something has something to look at. Whoever pressed stop knows that nothing was said.
    const quiet = problem === null || problem === "silence";
    on.end(quiet ? (heard || asked ? null : "silence") : problem);
  };
  const within = (ms: number, then: () => void) => {
    clearTimeout(timer);
    timer = setTimeout(then, ms);
  };
  const finish = () => {
    if (over) return;
    closing = true;
    on.phase("finishing");
    try {
      recognition?.stop();
    } catch {
      // The end comes with the timer.
    }
    within(LAST_WORDS, () => {
      abort();
      end();
    });
  };

  try {
    recognition = make();
    recognition.lang = lang;
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.onstart = () => {
      if (over || closing) return;
      on.phase("listening");
      within(SILENCE, finish);
      longest = setTimeout(finish, LONGEST);
    };
    recognition.onresult = (event) => {
      if (over) return;
      heard = transcript(event.results);
      on.heard(heard);
      if (!closing) within(SILENCE, finish);
    };
    recognition.onerror = ({ error }) => {
      if (over) return;
      problem = PROBLEMS[error] ?? "failed";
      within(LAST_WORDS, end); // the end event should follow
    };
    recognition.onend = end;
    recognition.start();
  } catch {
    problem = "failed";
    within(0, end);
  }

  return {
    finish: () => {
      asked = true;
      finish();
    },
    drop: () => {
      if (over) return;
      close();
      abort();
    },
  };
}
