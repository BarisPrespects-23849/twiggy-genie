"use client";

import { ArrowLeft, MapPin } from "lucide-react";
import { useState, type ReactNode } from "react";

import { useChatActions } from "@/components/chat/actions";
import { DishPicture } from "@/components/food/dish-picture";
import { Page } from "@/components/pages/page";
import { Button } from "@/components/ui/button";
import { clock, day, items, rupees } from "@/lib/format";
import { meansNow, STEP } from "@/lib/order-words";
import { isOver, type OrderView } from "@/lib/orders";

import { Progress } from "./progress";

const minutes = (until: string, now: number) => Math.max(1, Math.round((Date.parse(until) - now) / 60_000));

/**
 * One order, for as long as it matters: where it is and when it comes first, then what is in it. There is no map and no
 * courier here, because the server knows neither.
 */
export function OrderPage({ order: o, now, hasChat, offline, note, again = false }: { order: OrderView; now: number; hasChat: boolean; offline: boolean; note?: ReactNode; /** "My last order from there" means this one. */ again?: boolean }) {
  const { go, cancelOrder, startWith } = useChatActions();
  const [asking, setAsking] = useState(false);
  const from = o.restaurant ?? "the restaurant";
  const over = isOver(o);
  const delivered = o.steps.find((s) => s.status === "DELIVERED" && s.reached)?.at;
  const count = o.items?.reduce((n, i) => n + i.quantity, 0) ?? 0;

  return (
    <Page>
      <Button variant="quiet" className="-ml-3 px-3" onClick={() => go(hasChat ? "chat" : "orders")}>
        <ArrowLeft aria-hidden className="size-[18px]" />
        {hasChat ? "Back to the conversation" : "All orders"}
      </Button>

      <section aria-label="Order status" className="@container mt-3">
        <div className="flex flex-col gap-6 @2xl:flex-row @2xl:items-end @2xl:justify-between">
          <div>
            <h1 tabIndex={-1} className="type-display text-display outline-none max-md:text-[2.75rem] max-md:leading-none low:text-[3rem]">
              {STEP[o.status]}
            </h1>
            <p className="mt-3 max-w-[44ch] text-soft">{meansNow(o.status, from)}</p>
          </div>
          {!over && o.arrivesAt && (
            <p className="figures @2xl:text-right">
              <span className="block text-small text-soft">Estimated delivery</span>
              <span className="type-heading block text-page text-citrus">{clock(o.arrivesAt)}</span>
              <span className="block text-small text-soft">
                {Date.parse(o.arrivesAt) > now ? `in about ${minutes(o.arrivesAt, now)} min` : "any moment now"}
              </span>
            </p>
          )}
        </div>
        <div className="mt-8 rounded-stage bg-panel p-6 low:mt-6 @2xl:p-8">
          <Progress order={o} />
        </div>
      </section>
      {note}

      <div className="mt-10 grid gap-x-12 gap-y-10 lg:grid-cols-[1fr_20rem]">
        <section aria-labelledby="ordered">
          <h2 id="ordered" className="type-heading text-lead">
            {from}
          </h2>
          <p className="figures text-small text-soft">
            {o.placedAt && `Ordered ${day(o.placedAt, now)} at ${clock(o.placedAt)}`}
            {count > 0 && `, ${items(count)}`}
          </p>
          {o.items && (
            <ul className="figures mt-5 space-y-4">
              {o.items.map((line) => (
                <li key={line.dish_id} className="flex items-center gap-4">
                  <DishPicture dish={line.name} sizes="96px" className="size-16 shrink-0 rounded-control" />
                  <span className="min-w-0 flex-1">
                    {line.quantity > 1 && <span className="font-[650]">{line.quantity} × </span>}
                    {line.name}
                  </span>
                  <span className="font-[620]">{rupees(line.line_total)}</span>
                </li>
              ))}
            </ul>
          )}
          {o.total !== null && (
            <p className="figures mt-5 flex items-baseline justify-between border-t border-line pt-4">
              <span className="text-soft">Total</span>
              <span className="type-heading text-title">{rupees(o.total)}</span>
            </p>
          )}
        </section>

        <section aria-label="Delivery" className="space-y-6">
          <div>
            <h2 className="type-heading text-lead">{over ? "Address" : "Delivering to"}</h2>
            {o.deliverTo && (
              <p className="mt-1.5 flex gap-2.5 text-soft">
                <MapPin aria-hidden className="mt-1 size-[18px] shrink-0" />
                {o.deliverTo}
              </p>
            )}
            {delivered && <p className="figures mt-1 pl-7 text-soft">Delivered at {clock(delivered)}</p>}
          </div>
          {o.cancellable ? (
            asking ? (
              <div role="group" aria-label="Cancel this order?" className="rounded-card bg-panel p-5">
                <p className="mb-4">Cancel this order? This can&apos;t be undone.</p>
                <div className="flex flex-wrap gap-2.5">
                  <Button className="flex-1" autoFocus onClick={() => setAsking(false)}>
                    Keep it
                  </Button>
                  <Button variant="danger" className="flex-1" disabled={offline} onClick={() => cancelOrder(o.id)}>
                    Cancel order
                  </Button>
                </div>
              </div>
            ) : (
              <div>
                <Button variant="outline" disabled={offline} onClick={() => setAsking(true)}>
                  Cancel order
                </Button>
                <p className="mt-2 text-small text-soft">Possible until the kitchen starts cooking.</p>
              </div>
            )
          ) : (
            !over && <p className="text-small text-soft">The kitchen has started, so this order can no longer be cancelled.</p>
          )}
          {over && (
            <div className="flex flex-wrap gap-2.5">
              {again && o.restaurant && (
                <Button variant="primary" disabled={offline} onClick={() => startWith(`Repeat my last order from ${o.restaurant}`)}>
                  Order it again
                </Button>
              )}
              <Button variant={again ? "outline" : "primary"} onClick={() => go("new")}>
                Order something else
              </Button>
            </div>
          )}
        </section>
      </div>
    </Page>
  );
}
