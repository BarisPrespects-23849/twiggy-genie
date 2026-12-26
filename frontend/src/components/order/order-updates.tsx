"use client";

import { useChatActions } from "@/components/chat/actions";
import { cn } from "@/lib/cn";
import type { Update } from "@/lib/chat/updates";
import type { OrderTimeline } from "@/lib/contracts/chat";
import { clock } from "@/lib/format";
import { STEP } from "@/lib/order-words";
import { isOver } from "@/lib/orders";

/** Later steps of an order, between the messages. Only the step it is at now leads to the order. */
export function OrderUpdates({ order, lines }: { order: OrderTimeline; lines: Update[] }) {
  const { go } = useChatActions();
  return (
    <ul aria-label={`Your order from ${order.restaurant_name ?? "the restaurant"}`} className="mt-6 space-y-1 border-l-2 border-line pl-4">
      {lines.map(({ status, at }) => {
        const now = status === order.status;
        return (
          <li key={status} className={cn("figures flex flex-wrap items-center gap-x-3 text-small", now ? "text-ink" : "text-faint")}>
            {now && !isOver(order) && <span aria-hidden className="size-2.5 animate-breathe rounded-full bg-citrus" />}
            <span>
              {order.restaurant_name}: {STEP[status].toLowerCase()}, {clock(at)}
            </span>
            {now && (
              <button type="button" onClick={() => go({ order: order.order_id })} className="min-h-11 font-[620] underline decoration-edge underline-offset-4 hover:decoration-ink">
                {isOver(order) ? "View order" : "Follow order"}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
