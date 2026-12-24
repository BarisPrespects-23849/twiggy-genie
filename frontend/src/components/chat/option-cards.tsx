"use client";

import { Check } from "lucide-react";
import { useState } from "react";

import { DishDialog } from "@/components/food/dish-dialog";
import { Contains, Numbers, Receipt } from "@/components/food/dish-facts";
import { DishPicture } from "@/components/food/dish-picture";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { ComparisonResult, DishCard } from "@/lib/contracts/chat";
import { rupees, splitName } from "@/lib/format";
import { reasonFor, sharedReceipt } from "@/lib/food/reason";

import { useChatActions } from "./actions";

/**
 * Up to three dishes with equal weight: Genie's order is a suggestion, not a winner. The picture says what it is, the
 * tag on it why it is here, the line below what it costs. The number is what a person can type.
 */
export function OptionCards({
  data,
  dishes,
  cart,
}: {
  data: ComparisonResult;
  /** The dishes of `data.options`, completed from the search results. */
  dishes: DishCard[];
  /** The restaurant of the open cart: a dish from elsewhere would replace it. */
  cart: { id: string | null; name: string | null } | null;
}) {
  const { send } = useChatActions();
  const [open, setOpen] = useState<number | null>(null);
  const shared = sharedReceipt(dishes);
  const choose = (index: number) => send(String(index), data.prompt_id);
  return (
    <div className="@container">
      <ol className={cn("grid gap-3 @xl:gap-4", dishes.length > 2 ? "@xl:grid-cols-3" : dishes.length === 2 && "@xl:grid-cols-2")}>
        {data.options.map(({ index }, i) => {
          const dish = dishes[i]!;
          const { base, portion } = splitName(dish.name);
          const elsewhere = cart !== null && dish.restaurant_id !== cart.id;
          const action = elsewhere ? "Switch to this" : "Add to cart";
          const reason = reasonFor(index, data, dishes);
          return (
            <li key={dish.dish_id} className="group relative flex overflow-hidden rounded-card bg-raised @xl:flex-col">
              <div className="relative w-32 shrink-0 overflow-hidden @xl:aspect-[3/2] @xl:w-auto low:@xl:aspect-[2/1]">
                <DishPicture
                  dish={dish.name}
                  sizes="(min-width: 1024px) 320px, 140px"
                  className="size-full transition-transform duration-500 ease-settle group-hover:scale-[1.04]"
                  priority
                />
                <span className="figures absolute top-2.5 left-2.5 grid size-7 place-items-center rounded-full bg-ground text-small font-[650]">
                  <span className="sr-only">Option </span>
                  {index}
                </span>
              </div>
              <div className="flex min-w-0 flex-1 flex-col p-3.5 @xl:p-4">
                <p className="text-small font-[620] text-citrus">{reason}</p>
                <h3 className="type-heading text-lead">
                  <button type="button" onClick={() => setOpen(index)} className="hit text-left hover:underline hover:decoration-edge hover:underline-offset-4">
                    {base}
                    {portion && <span className="font-[430] text-soft"> {portion}</span>}
                  </button>
                </h3>
                <Numbers dish={dish} className="mt-0.5" />
                <p className="mt-1.5 text-small text-soft">{dish.restaurant_name}</p>
                <Contains dish={dish} />
                {!shared && <Receipt receipt={dish.receipt} className="mt-1" />}
                {elsewhere && <p className="mt-1.5 text-small text-saffron">Replaces your cart</p>}
                <div className="mt-auto pt-3.5">
                  <Button
                    className="w-full group-hover:bg-citrus group-hover:text-citrus-ink"
                    onClick={() => choose(index)}
                    aria-label={`Choose option ${index}, ${dish.name}: ${action}`}
                  >
                    {action}
                  </Button>
                </div>
              </div>
              {open === index && (
                <DishDialog
                  dish={dish}
                  action={action}
                  countable={false}
                  warning={elsewhere ? `One order comes from one restaurant. Genie will ask before it replaces your cart from ${cart.name}.` : undefined}
                  onAdd={() => choose(index)}
                  onClose={() => setOpen(null)}
                />
              )}
            </li>
          );
        })}
      </ol>
      {shared && <Receipt receipt={shared} className="mt-3.5" />}
    </div>
  );
}

/** What was on offer, once it is decided: small, with the dish that was taken marked. */
export function PastOptions({ data, picked }: { data: ComparisonResult; picked: string[] }) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-2" aria-label="Offered">
      {data.options.map(({ index, dish }) => {
        const taken = picked.includes(dish.dish_id);
        return (
          <li key={index} className={cn("flex items-center gap-2.5 text-small", taken ? "text-ink" : "text-faint")}>
            <span className="relative">
              <DishPicture dish={dish.name} sizes="64px" className={cn("size-10 rounded-chip", !taken && "opacity-60")} />
              {taken && (
                <span className="absolute -right-1.5 -bottom-1.5 grid size-5 place-items-center rounded-full bg-leaf text-ground">
                  <Check aria-hidden className="size-3" strokeWidth={3.5} />
                </span>
              )}
            </span>
            <span className="leading-tight">
              {dish.name}
              <span className="figures block">
                {rupees(dish.price)}
                {taken && <span className="sr-only">, added</span>}
              </span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** While a search runs. It takes the place of the cards and says nothing about what will come. */
export function OptionSkeleton() {
  return (
    <div aria-hidden className="@container">
      <div className="grid gap-3 @xl:grid-cols-3 @xl:gap-4">
        {[0, 1, 2].map((i) => (
          <div key={i} className="flex animate-breathe overflow-hidden rounded-card bg-raised @xl:flex-col" style={{ animationDelay: `${i * 140}ms` }}>
            <div className="h-32 w-32 shrink-0 bg-lifted @xl:aspect-[3/2] @xl:h-auto @xl:w-auto" />
            <div className="flex-1 space-y-3 p-4">
              <div className="h-4 w-2/3 rounded-chip bg-lifted" />
              <div className="h-4 w-1/2 rounded-chip bg-lifted" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
