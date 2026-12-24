"use client";

import { Mark } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";

/** Shown only after a moment, so that a quick answer does not flash. */
export function Loading({ what }: { what: string }) {
  return (
    <div role="status" className="grid min-h-0 flex-1 place-items-center">
      <p className="flex animate-late items-center gap-3 text-small text-soft">
        <Mark lit className="size-6" />
        Loading {what}
      </p>
    </div>
  );
}

/** An address that leads nowhere for this person. */
export function Missing({ title, text, action, onAction }: { title: string; text: string; action: string; onAction: () => void }) {
  return (
    <div className="grid min-h-0 flex-1 place-items-center px-5">
      <div>
        <h1 tabIndex={-1} className="type-display text-page outline-none">
          {title}
        </h1>
        <p className="mt-2 text-soft">{text}</p>
        <Button variant="primary" className="mt-5" onClick={onAction}>
          {action}
        </Button>
      </div>
    </div>
  );
}
