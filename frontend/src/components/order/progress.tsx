import { Check, X } from "lucide-react";

import { cn } from "@/lib/cn";
import { clock } from "@/lib/format";
import { STEP } from "@/lib/order-words";
import type { OrderView } from "@/lib/orders";
import { isOver } from "@/lib/orders";

/**
 * The steps of an order: across on wide screens, down on phones. Each stands for itself: done only if the server says
 * it was reached. A time with "about" is the server's schedule for a step that has not happened.
 */
export function Progress({ order }: { order: OrderView }) {
  const cancelled = order.status === "CANCELLED";
  const over = isOver(order);
  return (
    <ol className="flex flex-col @2xl:flex-row" aria-label="Progress">
      {order.steps.map((step, i) => {
        const now = step.status === order.status;
        const last = i === order.steps.length - 1;
        const joined = order.steps[i + 1]?.reached ?? false;
        return (
          <li key={step.status} aria-current={now ? "step" : undefined} className="relative flex gap-4 pb-6 last:pb-0 @2xl:flex-1 @2xl:flex-col @2xl:last:flex-none @2xl:gap-3.5 @2xl:pr-4 @2xl:pb-0">
            {!last && (
              <span
                aria-hidden
                className={cn(
                  "absolute top-9 bottom-1 left-[15px] w-0.5 rounded-full @2xl:top-[15px] @2xl:right-1 @2xl:bottom-auto @2xl:left-9 @2xl:h-0.5 @2xl:w-auto",
                  joined ? (cancelled ? "bg-edge" : "bg-leaf") : "bg-lifted",
                )}
              />
            )}
            <span
              aria-hidden
              className={cn(
                "relative grid size-8 shrink-0 place-items-center rounded-full",
                !step.reached && "bg-raised",
                step.reached && (step.status === "CANCELLED" ? "bg-chilli text-ground" : cancelled ? "bg-edge text-ground" : "bg-leaf text-ground"),
                now && !over && "bg-citrus text-citrus-ink",
              )}
            >
              {step.reached && !(now && !over) ? (
                step.status === "CANCELLED" ? (
                  <X className="size-4" strokeWidth={3} />
                ) : (
                  <Check className="size-4" strokeWidth={3} />
                )
              ) : (
                <span className={cn("size-2.5 rounded-full", now ? "animate-breathe bg-citrus-ink" : "bg-lifted")} />
              )}
            </span>
            <span className="min-w-0 pt-0.5 @2xl:pt-0">
              <span className={cn("block leading-snug", now ? "font-[680]" : step.reached ? "" : "text-faint")}>
                {STEP[step.status]}
                {!step.reached && <span className="sr-only">, not yet</span>}
              </span>
              {step.at && (
                <span className={cn("figures block text-small", step.reached ? "text-soft" : "text-faint")}>
                  {!step.reached && "about "}
                  {clock(step.at)}
                </span>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/** The same in one line, for places that only point to the order. */
export function ProgressBar({ order, className }: { order: Pick<OrderView, "steps" | "status">; className?: string }) {
  if (order.status === "CANCELLED") return null;
  return (
    <span aria-hidden className={cn("flex gap-1", className)}>
      {order.steps.map((s) => (
        <span
          key={s.status}
          className={cn("h-1 flex-1 rounded-full", !s.reached ? "bg-lifted" : s.status === order.status && order.status !== "DELIVERED" ? "bg-citrus" : "bg-leaf")}
        />
      ))}
    </span>
  );
}
