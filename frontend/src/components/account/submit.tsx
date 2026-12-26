"use client";

import { LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

/**
 * For a form that can be filled in and sent before the scripts run (lib/early.ts). `take` gets the form once, to read
 * what was chosen in it until then; after that it is sent, if the person had already pressed the button.
 */
export function useEarlySubmit(take?: (form: HTMLFormElement) => void) {
  const form = useRef<HTMLFormElement>(null);
  const [waiting, setWaiting] = useState(false);
  const first = useRef(take);
  useEffect(() => {
    const el = form.current!;
    el.dataset.ready = "";
    first.current?.(el);
    if (!("early" in el.dataset)) return;
    delete el.dataset.early;
    setWaiting(true); // sent after the next drawing, which knows what `take` has read
  }, []);
  useEffect(() => {
    // Back from the app to a page the browser had kept: it would still say "Logging in".
    const shown = (e: PageTransitionEvent) => e.persisted && window.location.reload();
    window.addEventListener("pageshow", shown);
    return () => window.removeEventListener("pageshow", shown);
  }, []);
  useEffect(() => {
    if (waiting) form.current?.requestSubmit();
  }, [waiting]);
  return form;
}

/** The same words before the scripts run (the mark on the form shows them) and after. */
export function SubmitButton({ text, doing, busy, disabled }: { text: string; doing: string; busy: boolean; disabled?: boolean }) {
  return (
    <Button
      type="submit"
      variant="primary"
      size="lg"
      aria-disabled={busy || undefined}
      disabled={disabled}
      className="w-full aria-disabled:bg-citrus-hover"
    >
      {!busy && <span className="group-data-early/form:hidden">{text}</span>}
      <span className={busy ? "flex items-center gap-2.5" : "hidden items-center gap-2.5 group-data-early/form:flex"}>
        <LoaderCircle aria-hidden className="size-5 animate-spin" strokeWidth={2.5} />
        {doing}
      </span>
    </Button>
  );
}
