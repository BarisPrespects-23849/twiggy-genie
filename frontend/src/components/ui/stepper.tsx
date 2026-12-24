"use client";

import { Minus, Plus, Trash2 } from "lucide-react";

import { cn } from "@/lib/cn";

/** Quantity control. The number shown is the server's; `busy` covers the time until it answers. */
export function Stepper({
  value,
  label,
  max = 20,
  busy = false,
  canRemove = true,
  onChange,
  className,
}: {
  value: number;
  label: string;
  max?: number;
  busy?: boolean;
  /** In the cart, one less than one removes the dish. Elsewhere it stops at one. */
  canRemove?: boolean;
  onChange: (next: number) => void;
  className?: string;
}) {
  const last = value === 1 && canRemove;
  const Less = last ? Trash2 : Minus;
  const button = "grid size-11 place-items-center rounded-control text-ink transition-colors hover:bg-edge/40 disabled:opacity-40";
  return (
    <div role="group" aria-label={`Quantity of ${label}`} className={cn("flex shrink-0 items-center rounded-control bg-lifted", className)}>
      <button
        type="button"
        className={button}
        disabled={busy || (value === 1 && !canRemove)}
        aria-label={last ? `Remove ${label}` : `One less ${label}`}
        onClick={() => onChange(value - 1)}
      >
        <Less aria-hidden className="size-[18px]" />
      </button>
      <span className="figures min-w-6 flex-1 text-center text-small font-[650]" aria-live="polite">
        {value}
      </span>
      <button
        type="button"
        className={button}
        disabled={busy || value >= max}
        aria-label={`One more ${label}`}
        onClick={() => onChange(value + 1)}
      >
        <Plus aria-hidden className="size-[18px]" />
      </button>
    </div>
  );
}
