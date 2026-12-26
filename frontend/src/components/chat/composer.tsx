"use client";

import { ArrowUp } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { cn } from "@/lib/cn";
import { bindDraft } from "@/lib/chat/decision";
import { rejoin } from "@/lib/live/draft";
import { joined, voice } from "@/lib/voice/voice";

import { MicrophoneButton, MicrophoneStatus, useMicrophone } from "./microphone";

const MAX = 1000; // the API's limit

/** The welcome page has two boxes, one of them hidden. What is written or sent in one must not stay in the other. */
const drafts = new EventTarget();

/** A message the server did not take, with the question it was written under. */
export interface Returned {
  text: string;
  under: string | null;
}

export function Composer({
  onSend,
  returned = null,
  draftKey,
  promptId = null,
  placeholder = "What do you want to eat?",
  disabled = false,
  large = false,
  className,
}: {
  onSend: (text: string, inReplyTo: string | null) => void;
  /** Comes back into the box, above whatever was written since. */
  returned?: Returned | null;
  /** Where the browser keeps an unsent text for this tab, so that a reload or a new log-in does not lose it. */
  draftKey?: string;
  /** The question on screen. The draft remembers under which one it was written. */
  promptId?: string | null;
  placeholder?: string;
  /** Genie is answering, or there is no connection: writing stays possible, sending waits. */
  disabled?: boolean;
  /** The one on the welcome page. */
  large?: boolean;
  className?: string;
}) {
  const id = useId(); // the welcome page has two: one on the page, one at the bottom on phones
  const [text, setText] = useState(returned?.text ?? "");
  const [typedUnder, setTypedUnder] = useState<string | null>(returned?.under ?? null);
  const [held, setHeld] = useState<string | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const [taken, setTaken] = useState(returned);
  if (returned !== taken) {
    setTaken(returned);
    if (returned) {
      setText(rejoin(returned.text, text));
      if (!text) setTypedUnder(returned.under);
    }
  }

  useEffect(() => {
    const kept = draftKey && sessionStorage.getItem(draftKey);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the server cannot know it, so it comes after hydration
    if (kept) setText((now) => now || kept);
  }, [draftKey]);
  useEffect(() => {
    const other = (e: Event) => {
      const { from, value } = (e as CustomEvent<{ from: string; value: string }>).detail;
      if (from !== id) setText(value);
    };
    drafts.addEventListener("change", other);
    return () => drafts.removeEventListener("change", other);
  }, [id]);
  const keep = (value: string) => {
    drafts.dispatchEvent(new CustomEvent("change", { detail: { from: id, value } }));
    if (!draftKey) return;
    if (value) sessionStorage.setItem(draftKey, value);
    else sessionStorage.removeItem(draftKey);
  };

  const button = useRef<HTMLButtonElement>(null);
  const written = useRef(text);
  useEffect(() => {
    written.current = text;
  }, [text]);
  const mic = useMicrophone(id, draftKey ?? "", button, (heard) => {
    const value = joined(written.current, heard).slice(0, MAX);
    setText(value);
    keep(value);
    setTypedUnder(promptId); // the question on screen when the microphone was pressed
  });
  // What is being heard stands behind the draft, and becomes part of it when the recording is over.
  const shown = mic.ear ? joined(text, mic.ear.heard).slice(0, MAX) : text;
  useEffect(
    () => () => {
      if (voice.getSnapshot().ear?.owner === id) voice.cancel();
    },
    [id],
  );

  useEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [shown]);

  const ready = text.trim().length > 0 && !disabled && !mic.ear;
  const submit = () => {
    if (mic.ear) return voice.finish(); // speech is never sent: the next press is
    if (!ready) return;
    const { replyTo, moved } = bindDraft(typedUnder, promptId);
    if (moved) {
      setTypedUnder(promptId);
      setHeld(promptId);
      return;
    }
    setText("");
    keep("");
    voice.forgive();
    onSend(text.trim(), replyTo);
    setHeld(null);
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && mic.ear) mic.cancel();
      }}
      className={cn("min-w-0 flex-1", className)}
    >
      <p role="status" className={cn("text-small text-saffron", held !== null && held === promptId && "pb-2")}>
        {held !== null && held === promptId && "Genie asked something new while you were writing. Read it, then send again."}
      </p>
      <div className={cn("rounded-stage border border-edge/60 bg-raised transition-colors focus-within:border-citrus", large ? "p-2.5 pl-6" : "p-1.5 pl-5")}>
        <div className="relative">
          <MicrophoneStatus mic={mic} large={large} />
        </div>
        <div className="flex items-end gap-2">
        <label htmlFor={id} className="sr-only">
          Message Genie
        </label>
        <textarea
          id={id}
          ref={area}
          rows={1}
          value={shown}
          maxLength={MAX}
          placeholder={placeholder}
          enterKeyHint="send"
          onChange={(e) => {
            voice.cancel(); // whoever types takes over, with everything that is in the box
            voice.forgive();
            setText(e.target.value);
            keep(e.target.value);
            setTypedUnder(promptId);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          className={cn("scroll-quiet min-h-11 flex-1 resize-none bg-transparent py-[8.500px] outline-none placeholder:truncate placeholder:text-faint short:max-h-11", large && "text-lead leading-[1.6875rem]")}
        />
        {mic.there && <MicrophoneButton mic={mic} ref={button} />}
        <button
          type="submit"
          disabled={!ready}
          aria-label="Send"
          className="grid size-11 shrink-0 place-items-center rounded-full bg-citrus text-citrus-ink transition-colors hover:bg-citrus-hover disabled:bg-lifted disabled:text-faint"
        >
          <ArrowUp aria-hidden className="size-5" strokeWidth={2.25} />
        </button>
        </div>
      </div>
    </form>
  );
}
