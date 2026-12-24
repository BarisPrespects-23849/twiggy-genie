"use client";

import { ArrowRight } from "lucide-react";

import { useChatActions } from "@/components/chat/actions";
import { Button } from "@/components/ui/button";
import type { OrderTimeline } from "@/lib/contracts/chat";
import { clock, rupees } from "@/lib/format";
import { STEP } from "@/lib/order-words";
import { fromTimeline, isOver } from "@/lib/orders";

import { ProgressBar } from "./progress";

export const orderLine = (order: OrderTimeline) => {
  const at = order.steps.findLast((s) => s.status === order.status)?.at;
  return `${STEP[order.status]}${at ? `, ${clock(at)}` : ""}`;
};

/** An order inside the conversation: where it is, and the way to everything about it. */
export function OrderCard({ order }: { order: OrderTimeline }) {
  const { go } = useChatActions();
  const view = fromTimeline(order, null);
  return (
    <section aria-label={`Order from ${order.restaurant_name ?? "the restaurant"}`} className="max-w-[34rem] rounded-card bg-raised p-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div>
          <h3 className="type-heading text-title">{STEP[order.status]}</h3>
          <p className="figures text-small text-soft">
            {!isOver(view) && order.estimated_delivery_at && `Around ${clock(order.estimated_delivery_at)}, `}
            {order.restaurant_name}
            {order.total !== null && `, ${rupees(order.total)}`}
          </p>
        </div>
        <Button onClick={() => go({ order: order.order_id })}>
          {isOver(view) ? "View order" : "Follow order"}
          <ArrowRight aria-hidden className="size-[18px]" />
        </Button>
      </div>
      <ProgressBar order={view} className="mt-5" />
    </section>
  );
}
