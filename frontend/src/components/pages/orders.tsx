"use client";

import { ChevronRight } from "lucide-react";

import { useChatActions } from "@/components/chat/actions";
import { DishPicture } from "@/components/food/dish-picture";
import { ProgressBar } from "@/components/order/progress";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { clock, day, items, rupees } from "@/lib/format";
import { STEP } from "@/lib/order-words";
import { fromOrder, isOver, isWhole, type ListedOrder } from "@/lib/orders";

import { Page } from "./page";

/** GET /api/orders, newest first. Null while the first answer is on its way. */
export function Orders({ orders, now, onMore }: { orders: ListedOrder[] | null; now: number; onMore?: () => void }) {
  const { go } = useChatActions();
  return (
    <Page>
      <h1 tabIndex={-1} className="outline-none type-display text-page">Orders</h1>
      {orders === null && (
        <ul role="status" aria-label="Loading your orders" className="mt-6 space-y-3">
          {[0, 1, 2].map((i) => (
            <li key={i} className="h-28 animate-breathe rounded-card bg-panel" style={{ animationDelay: `${i * 140}ms` }} />
          ))}
        </ul>
      )}
      {orders?.length === 0 && (
        <div className="mt-8 rounded-stage bg-panel p-8">
          <p className="max-w-[46ch] text-soft">Nothing ordered yet. Your orders appear here, and you can follow one while it is on its way.</p>
          <Button variant="primary" className="mt-5" onClick={() => go("new")}>
            Find something to eat
          </Button>
        </div>
      )}
      <ul className="mt-6 space-y-3">
        {orders?.map((o) => {
          const whole = isWhole(o) ? o : null;
          const active = !isOver(o);
          return (
            <li key={o.order_id}>
              <button type="button" onClick={() => go({ order: o.order_id })} className="flex w-full items-center gap-4 rounded-card bg-panel p-4 text-left hover:bg-raised md:gap-5">
                <DishPicture dish={whole?.items[0]?.name ?? o.restaurant.name} sizes="120px" className="size-16 shrink-0 rounded-control md:size-20" />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-baseline justify-between gap-x-4">
                    <span className="font-[650]">{o.restaurant.name}</span>
                    <span className="figures font-[620]">{rupees(o.total)}</span>
                  </span>
                  <span className="block truncate text-small text-soft">{whole ? whole.items.map((i) => (i.quantity > 1 ? `${i.quantity} × ${i.name}` : i.name)).join(", ") : items(o.item_count)}</span>
                  <span className={cn("figures block text-small", active ? "text-citrus" : "text-faint")}>
                    {active && o.estimated_delivery_at
                      ? `${STEP[o.status]}, around ${clock(o.estimated_delivery_at)}`
                      : `${STEP[o.status]}, ${day(o.placed_at, now)} at ${clock(o.placed_at)}, ${items(o.item_count)}`}
                  </span>
                  {active && whole && <ProgressBar order={fromOrder(whole)} className="mt-2.5 max-w-80" />}
                </span>
                <ChevronRight aria-hidden className="size-5 shrink-0 text-faint" />
              </button>
            </li>
          );
        })}
      </ul>
      {onMore && (
        <Button className="mt-5" onClick={onMore}>
          Show older orders
        </Button>
      )}
    </Page>
  );
}
