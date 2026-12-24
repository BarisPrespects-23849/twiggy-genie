"use client";

import { Minus, Plus, Trash2 } from "lucide-react";

import { cn } from "@/lib/cn";

/**
 * Quantity control. `value` is the server's number. `wanted` is the one the person pressed for, shown at once and paler
 * until the server agrees; meanwhile more presses count from there.
 */
export function Stepper({
  value,
  wanted,
  label,
  max = 20,
  busy = false,
  canRemove = true,
  onChange,
  className,
}: {
  value: number;
  wanted?: number;
  label: string;
  max?: number;
  busy?: boolean;
  /** In the cart, one less than one removes the dish. Elsewhere it stops at one. */
  canRemove?: boolean;
  onChange: (next: number) => void;
  className?: string;
}) {
  const shown = wanted ?? value;
  const last = shown === 1 && canRemove;
  const Less = last ? Trash2 : Minus;
  const button = "grid size-11 place-items-center rounded-control text-ink transition-[background-color,transform] active:scale-90 hover:bg-edge/40 disabled:opacity-40";
  return (
    <div role="group" aria-label={`Quantity of ${label}`} className={cn("flex shrink-0 items-center rounded-control bg-lifted", className)}>
      <button
        type="button"
        className={button}
        disabled={busy || shown === 0 || (shown === 1 && !canRemove)}
        aria-label={last ? `Remove ${label}` : `One less ${label}`}
        onClick={() => onChange(shown - 1)}
      >
        <Less aria-hidden className="size-[18px]" />
      </button>
      <span className={cn("figures min-w-6 flex-1 text-center text-small font-[650] transition-opacity", wanted !== undefined && "opacity-60")} aria-live="polite" aria-busy={wanted !== undefined}>
        {shown}
      </span>
      <button
        type="button"
        className={button}
        disabled={busy || shown === 0 || shown >= max}
        aria-label={`One more ${label}`}
        onClick={() => onChange(shown + 1)}
      >
        <Plus aria-hidden className="size-[18px]" />
      </button>
    </div>
  );
}
