"use client";

import { Mic, Square } from "lucide-react";
import { useState, useSyncExternalStore, type RefObject } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { Problem } from "@/lib/voice/listen";
import { readHabit, voice, writeHabit, type Tongue } from "@/lib/voice/voice";

const TONGUES: { tongue: Tongue; name: string; lang: string }[] = [
  { tongue: "en-IN", name: "English", lang: "en" },
  { tongue: "hi-IN", name: "हिन्दी", lang: "hi" },
];

const TROUBLE: Record<Problem, string> = {
  blocked: "The microphone is blocked for this page. Allow it in your browser's settings for this site, or type your message.",
  no_microphone: "No microphone was found. Connect one, or type your message.",
  no_service: "Your browser's speech service can't be reached. Type your message, or try again later.",
  no_language: "Your browser can't write down this language. Try the other one, or type your message.",
  silence: "Nothing was heard. Press the microphone to try again.",
  interrupted: "The recording was interrupted. Press the microphone to go on.",
  failed: "The recording didn't work. Try again, or type your message.",
};

/** What a message box needs to be spoken to. `owner` tells the two boxes of the welcome page apart. */
export function useMicrophone(owner: string, account: string, button: RefObject<HTMLButtonElement | null>, keep: (heard: string) => void) {
  const there = useSyncExternalStore(voice.subscribe, voice.canListen, () => false);
  const state = useSyncExternalStore(voice.subscribe, voice.getSnapshot, voice.getSnapshot);
  const [asking, setAsking] = useState(false);
  const ear = state.ear?.owner === owner ? state.ear : null;

  const start = (tongue: Tongue) => {
    writeHabit(localStorage, account, { told: true, tongue });
    setAsking(false);
    voice.listen(owner, tongue, keep);
    button.current?.focus(); // the button that was pressed may be gone
  };
  return {
    there,
    ear,
    trouble: state.trouble?.owner === owner ? state.trouble : null,
    asking,
    start,
    press: () => {
      if (ear) return voice.finish();
      const { told, tongue } = readHabit(localStorage, account);
      if (told) start(tongue);
      else setAsking(!asking);
    },
    /** Escape and the button: what was heard goes, what was written stays. */
    cancel: () => {
      voice.cancel();
      setAsking(false);
      button.current?.focus();
    },
  };
}
export type Microphone = ReturnType<typeof useMicrophone>;

/** Above the text, inside the message box: where the sound goes, that the microphone is open, or what went wrong. */
export function MicrophoneStatus({ mic, large }: { mic: Microphone; large: boolean }) {
  const { ear, trouble, asking } = mic;
  return (
    <>
      <div role="status" className={cn((ear || trouble) && "flex min-h-11 items-center gap-3 text-small", large ? "px-1" : "px-0.5")}>
        {ear && (
          <>
            <span aria-hidden className={cn("flex h-4 items-center gap-[3px]", ear.phase !== "listening" && "opacity-40")}>
              {[0, 150, 300].map((delay) => (
                <span key={delay} className={cn("h-full w-[3px] rounded-full bg-citrus", ear.phase === "listening" && "animate-hear")} style={{ animationDelay: `${delay}ms` }} />
              ))}
            </span>
            <span className="text-soft">{ear.phase === "waiting" ? "Waiting for the microphone" : ear.phase === "listening" ? "Listening" : "One moment"}</span>
          </>
        )}
        {trouble && !ear && <p className="py-2 text-saffron">{TROUBLE[trouble.problem]}</p>}
      </div>
      {ear && (
        <div className="absolute top-0 right-0 flex items-center">
          <div role="group" aria-label="Language you speak" className="flex">
            {TONGUES.map(({ tongue, name, lang }) => (
              <button
                key={tongue}
                type="button"
                lang={lang}
                aria-pressed={ear.tongue === tongue}
                onClick={() => ear.tongue !== tongue && mic.start(tongue)}
                className={cn("h-11 rounded-control px-2.5 text-small hover:text-ink", ear.tongue === tongue ? "font-[620] text-ink" : "text-faint")}
              >
                {name}
              </button>
            ))}
          </div>
          <button type="button" onClick={mic.cancel} className="h-11 rounded-control px-2.5 text-small text-soft hover:text-ink">
            Cancel
          </button>
        </div>
      )}
      {asking && !ear && (
        <div className={cn("pt-2 pb-2.5", large ? "px-1" : "px-0.5")}>
          <p className="max-w-[60ch] text-small text-soft">
            Your browser turns speech into text and may send the sound to its own speech service, such as Google&apos;s or Apple&apos;s. Twiggy never gets the sound, only the message you send.
          </p>
          <div className="mt-2.5 flex flex-wrap gap-2.5">
            <Button type="button" onClick={() => mic.start("en-IN")}>
              Start listening
            </Button>
            <Button type="button" variant="outline" onClick={mic.cancel}>
              Not now
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
export function MicrophoneButton({ mic, ref }: { mic: Microphone; ref: RefObject<HTMLButtonElement | null> }) {
  return (
    <button
      ref={ref}
      type="button"
      onClick={mic.press}
      aria-label={mic.ear ? "Stop listening" : "Speak your message"}
      aria-expanded={mic.ear ? undefined : mic.asking}
      className={cn("grid size-11 shrink-0 place-items-center rounded-full transition-colors", mic.ear ? "bg-citrus text-citrus-ink hover:bg-citrus-hover" : "text-soft hover:bg-lifted hover:text-ink")}
    >
      {mic.ear ? <Square aria-hidden className="size-4 fill-current" /> : <Mic aria-hidden className="size-5" />}
    </button>
  );
}
