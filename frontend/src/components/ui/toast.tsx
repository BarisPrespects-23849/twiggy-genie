"use client";

import { useEffect, useEffectEvent } from "react";

import { cn } from "@/lib/cn";

/**
 * One short message: about something the person just did, or about an order that moved on. It is announced, and leaves by
 * itself. `quiet`: the page shows it already, so it is only read out.
 */
export function Toast({ text, action, quiet = false, onDone }: { text: string | null; action?: { label: string; onPress: () => void }; quiet?: boolean; onDone: () => void }) {
  // Not a dependency: the page redraws every second, and a timer that starts again each time never ends.
  const done = useEffectEvent(onDone);
  const stays = action ? 10_000 : 6000;
  useEffect(() => {
    if (!text) return;
    const timer = setTimeout(() => done(), stays);
    return () => clearTimeout(timer);
  }, [text, stays]);
  return (
    <div role="status" className={quiet ? "sr-only" : "pointer-events-none fixed inset-x-0 top-16 z-60 flex justify-center px-4"}>
      {text && (
        <p className={cn(!quiet && "flex max-w-[32rem] items-center gap-4 rounded-card bg-ink px-5 py-3 text-small font-[540] text-ground shadow-float")}>
          {text}
          {action && !quiet && (
            <button type="button" onClick={action.onPress} className="pointer-events-auto -my-3 -mr-2 min-h-11 shrink-0 px-2 font-[660] underline underline-offset-4">
              {action.label}
            </button>
          )}
        </p>
      )}
    </div>
  );
}
