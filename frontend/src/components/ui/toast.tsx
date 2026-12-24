"use client";

import { useEffect, useEffectEvent } from "react";

/** One short message about something the person just did. It is announced, and leaves by itself. */
export function Toast({ text, onDone }: { text: string | null; onDone: () => void }) {
  // Not a dependency: the page redraws every second, and a timer that starts again each time never ends.
  const done = useEffectEvent(onDone);
  useEffect(() => {
    if (!text) return;
    const timer = setTimeout(() => done(), 6000);
    return () => clearTimeout(timer);
  }, [text]);
  return (
    <div role="status" className="pointer-events-none fixed inset-x-0 top-16 z-60 flex justify-center px-4">
      {text && <p className="max-w-[32rem] rounded-card bg-ink px-5 py-3 text-small font-[540] text-ground shadow-float">{text}</p>}
    </div>
  );
}
