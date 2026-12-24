"use client";

import { ShieldAlert, ShieldCheck } from "lucide-react";

import { Receipt } from "@/components/food/dish-facts";
import { DishRow } from "@/components/food/dish-row";
import type { ComparisonResult, DishCard, MenuResults, RestaurantCard, RestaurantResults } from "@/lib/contracts/chat";
import { listingNote } from "@/lib/chat/notes";
import { complete, sharedReceipt } from "@/lib/food/reason";

import { useChatActions } from "./actions";
import { OptionCards, PastOptions } from "./option-cards";

/** Dishes Genie offers because the one asked for cannot be had. They must not look like the answer. */
function Alternatives({ data, dishes }: { data: ComparisonResult; dishes: DishCard[] }) {
  const { send } = useChatActions();
  const shared = sharedReceipt(dishes);
  return (
    <section className="@container">
      <h3 className="type-heading text-lead">Instead, you could have</h3>
      <ul className="mt-3 space-y-2.5">
        {data.options.map(({ index }, i) => (
          <DishRow key={index} dish={dishes[i]!} number={index} action="Choose instead" onAction={() => send(String(index), data.prompt_id)} />
        ))}
      </ul>
      {shared && <Receipt receipt={shared} className="mt-3.5" />}
    </section>
  );
}

export function Options({
  data,
  known,
  cart,
  live,
  picked,
}: {
  data: ComparisonResult;
  known: Record<string, DishCard>;
  cart: { id: string | null; name: string | null } | null;
  /** The question behind them is still open. Afterwards a small row keeps the history readable. */
  live: boolean;
  picked: string[];
}) {
  if (!live) return <PastOptions data={data} picked={picked} />;
  const dishes = data.options.map((o) => complete(o.dish, known[o.dish.dish_id]));
  return data.alternative ? <Alternatives data={data} dishes={dishes} /> : <OptionCards data={data} dishes={dishes} cart={cart} />;
}

/** Text the server removed from a restaurant's description is always reported, once per conversation. */
export function RestaurantNotes({ restaurants }: { restaurants: RestaurantCard[] }) {
  return restaurants
    .filter((r) => r.note)
    .map((r) => (
      <p key={r.restaurant_id} className="flex max-w-[68ch] items-start gap-2 text-small text-soft">
        <ShieldAlert aria-hidden className="mt-0.5 size-[18px] shrink-0 text-saffron" />
        {listingNote(r.name, r.note!)}
      </p>
    ));
}

function RestaurantSection({ restaurant: r }: { restaurant: RestaurantCard }) {
  const { addDish } = useChatActions();
  const shared = sharedReceipt(r.dishes);
  return (
    <section className="@container">
      <h3 className="type-heading text-lead">{r.name}</h3>
      <p className="figures text-small text-soft">
        {[r.cuisine, r.rating && `rated ${r.rating.toFixed(1)}`, !r.accepting_orders && "closed now"].filter(Boolean).join(", ")}
      </p>
      <ul className="mt-3 space-y-2.5">
        {r.dishes.map((d) => (
          <DishRow key={d.dish_id} dish={d} showRestaurant={false} action="Add" onAction={(n) => addDish(d, n)} />
        ))}
      </ul>
      {shared && <Receipt receipt={shared} className="mt-3.5" />}
    </section>
  );
}

export function Restaurants({ data }: { data: RestaurantResults }) {
  return data.restaurants.map((r) => <RestaurantSection key={r.restaurant_id} restaurant={r} />);
}

export function Menu({ data }: { data: MenuResults }) {
  return (
    <>
      {data.hidden_for_safety > 0 && (
        <p className="figures flex items-start gap-2 text-small text-leaf">
          <ShieldCheck aria-hidden className="mt-0.5 size-[18px] shrink-0" />
          {data.hidden_for_safety} dishes left out because of your diet or allergens
        </p>
      )}
      <RestaurantSection restaurant={data.restaurant} />
    </>
  );
}
