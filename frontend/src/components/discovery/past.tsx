"use client";

import { useChatActions } from "@/components/chat/actions";
import { DishPicture } from "@/components/food/dish-picture";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { Offer } from "@/lib/past";

/** Earlier orders, one press from the chat. The press only says it to Genie, which shows the order before it is placed. */
export function PastOrders({ offers, busy }: { offers: Offer[]; busy: boolean }) {
  const { send } = useChatActions();
  return (
    <ul aria-label="From your orders" className={cn("mt-10 grid gap-3 md:mt-8 md:gap-5", offers.length > 1 && "@4xl:grid-cols-2")}>
      {offers.map((o, i) => (
        <li key={o.title} className="flex flex-wrap items-center gap-x-4 md:gap-x-5 gap-y-4 rounded-card bg-panel p-4 md:p-5">
          <DishPicture dish={o.dishes[0]!} sizes="120px" className="size-16 shrink-0 rounded-control md:size-20" />
          <div className="min-w-0 flex-1 basis-48">
            <h2 className="type-heading text-lead">{o.title}</h2>
            <p className="[overflow-wrap:anywhere]">{o.what}</p>
            <p className="figures text-small text-soft">{o.where}</p>
            <p className="figures text-small text-soft">{o.why}</p>
            {o.problem && <p className="text-small text-saffron">{o.problem}</p>}
          </div>
          <Button variant={i === 0 && !o.problem ? "primary" : "outline"} disabled={busy} onClick={() => send(o.says)} className="max-sm:w-full">
            {o.button}
          </Button>
        </li>
      ))}
    </ul>
  );
}
