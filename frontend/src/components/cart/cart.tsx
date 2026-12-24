"use client";

import { Clock, MapPin } from "lucide-react";
import { useState } from "react";

import { useChatActions } from "@/components/chat/actions";
import { Contains } from "@/components/food/dish-facts";
import { DishPicture } from "@/components/food/dish-picture";
import { Budget } from "@/components/order/budget";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Stepper } from "@/components/ui/stepper";
import type { CartLine, CartSnapshot, DishCard } from "@/lib/contracts/chat";
import type { Limit, Me } from "@/lib/contracts/rest";
import { cn } from "@/lib/cn";
import { receiptText, rupees, spiceLabel } from "@/lib/format";

export type Wanted = { dishId: string; quantity: number } | null;

export type Removed = Pick<CartLine, "dish_id" | "name" | "quantity">;

/** What the person asked for while talking, still in force for this cart. */
function limitTexts({ limits }: CartSnapshot): [Limit, string][] {
  const { max_total, max_total_exclusive, max_eta_minutes, max_spice } = limits ?? {};
  const all: [Limit, string | false][] = [
    ["max_total", typeof max_total === "number" && `You set a limit ${max_total_exclusive ? "under" : "of"} ${rupees(max_total)}. Genie will not go past it.`],
    ["max_eta_minutes", typeof max_eta_minutes === "number" && `You asked for delivery within ${max_eta_minutes} minutes.`],
    ["max_spice", typeof max_spice === "number" && `You asked for nothing hotter than "${spiceLabel(max_spice).toLowerCase()}".`],
  ];
  return all.filter((l): l is [Limit, string] => typeof l[1] === "string");
}

/** The cart while it can still change. Prices and totals are the server's; nothing is added up here. */
export function CartBody({
  cart,
  dishes,
  me,
  removed,
  busy,
  wanted = null,
  onQuantity,
  onUndo,
  onDropLimit,
  withdrawn,
}: {
  cart: CartSnapshot;
  dishes: Record<string, DishCard>;
  me: Me;
  removed: Removed | null;
  /** Genie is working or there is no connection: both write the same cart, so the buttons wait. */
  busy: boolean;
  /** The number the person wants of one dish, on its way to the server. More presses may follow. */
  wanted?: Wanted;
  onQuantity: (line: CartLine, quantity: number) => void;
  onUndo: () => void;
  /** Takes back a limit the person set by saying it. Genie cannot do this. */
  onDropLimit?: (limit: Limit) => void;
  /** Why an order that was on offer no longer is. */
  withdrawn: "changed" | "withdrawn" | null;
}) {
  const limits = limitTexts(cart);
  const address = me.default_address;
  const [before] = useState(() => new Set(cart.items.map((i) => i.dish_id))); // only what comes later unfolds
  return (
    <div className="px-6 pb-6">
      <ul>
        {cart.items.map((line) => {
          const checked = dishes[line.dish_id]?.receipt.filter((r) => r.startsWith("no ")) ?? [];
          const changing = wanted?.dishId === line.dish_id;
          return (
            <li key={line.dish_id} className={cn("grid transition-opacity", !before.has(line.dish_id) && "animate-unfold", changing && wanted.quantity === 0 && "opacity-40")}>
              <div className="min-h-0 overflow-hidden">
                <div className="flex gap-4 py-3">
                  <DishPicture dish={line.name} sizes="120px" className="size-20 shrink-0 rounded-control" />
                  <div className="min-w-0 flex-1">
                    <h3 className="leading-snug font-[620]">{line.name}</h3>
                    <Contains dish={line} />
                    {line.allergens.length > 0 && checked.length > 0 && <p className="pl-6 text-small text-leaf">{receiptText(checked)}</p>}
                    <div className="mt-2 flex items-center justify-between gap-3">
                      <Stepper busy={busy && !changing} value={line.quantity} wanted={changing ? wanted.quantity : undefined} label={line.name} onChange={(q) => onQuantity(line, q)} />
                      <p className={cn("figures font-[650] transition-opacity", changing && "opacity-50")}>{rupees(line.line_total)}</p>
                    </div>
                  </div>
                </div>
                {line.problems.map((p) => (
                  <Notice key={p} tone="blocked" className="mb-3">
                    {p}
                  </Notice>
                ))}
              </div>
            </li>
          );
        })}
      </ul>
      <div role="status">
        {removed && (
          <p className="mt-2 flex min-h-13 items-center justify-between gap-3 rounded-control bg-raised pr-2 pl-4 text-small">
            <span className="min-w-0">Removed {removed.name}</span>
            <Button variant="quiet" className="text-ink" autoFocus disabled={busy} onClick={onUndo}>
              Undo
            </Button>
          </p>
        )}
      </div>
      {cart.blocking.map((b, i) => (
        <Notice key={i} tone="blocked" className="mt-3">
          {b.message ?? b.code}
        </Notice>
      ))}
      {withdrawn && cart.items.length > 0 && (
        <p className="mt-3 text-small text-soft">
          {withdrawn === "changed"
            ? "You changed the cart, so the order you were shown no longer counts. Nothing was ordered."
            : "Nothing has been ordered."}
        </p>
      )}
      {cart.items.length > 0 && (
        <div className="mt-4 space-y-4 border-t border-line pt-5">
          {address && (
            <div className="space-y-1.5 text-small text-soft">
              <p className="flex gap-2.5">
                <MapPin aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                {address.label}: {address.line1}, {address.city}
              </p>
              {cart.eta_minutes !== null && (
                <p className="figures flex gap-2.5">
                  <Clock aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                  About {cart.eta_minutes} min
                </p>
              )}
            </div>
          )}
          <Budget total={cart.total} budget={me.profile.default_budget} />
          {limits.map(([limit, text]) => (
            <div key={limit} className="flex items-center justify-between gap-4">
              <p className="figures text-small text-soft">{text}</p>
              {onDropLimit && (
                <Button variant="text" size="bare" disabled={busy} onClick={() => onDropLimit(limit)}>
                  Remove<span className="sr-only"> this limit</span>
                </Button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function CartFooter({ cart, busy, saving = false, onBack }: { cart: CartSnapshot; busy: boolean; /** The total is about to change. */ saving?: boolean; onBack?: () => void }) {
  const { send } = useChatActions();
  return (
    <div className="short:flex short:items-center short:gap-6">
      <p className="figures flex items-baseline justify-between gap-3 short:flex-1">
        <span className="text-soft">Total</span>
        <span className={cn("type-heading text-title transition-opacity", saving && "opacity-50")}>{rupees(cart.total)}</span>
      </p>
      {onBack ? (
        <Button size="lg" className="mt-3 w-full short:mt-0 short:h-12 short:flex-1" onClick={onBack}>
          Back to the order
        </Button>
      ) : (
        <Button
          variant="primary"
          size="lg"
          className="mt-3 w-full short:mt-0 short:h-12 short:flex-1"
          disabled={busy || !cart.ready_for_checkout}
          onClick={() => send("checkout")}
        >
          Review order
        </Button>
      )}
    </div>
  );
}
