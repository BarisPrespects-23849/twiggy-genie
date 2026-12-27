"use client";

import { ChevronRight, CloudRain, LoaderCircle, MapPin, Plus, ShieldCheck, Thermometer, Wallet, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useState, type ComponentProps, type ReactNode } from "react";

import { useChatActions } from "@/components/chat/actions";
import { Composer } from "@/components/chat/composer";
import { DishDialog } from "@/components/food/dish-dialog";
import { Contains, Numbers } from "@/components/food/dish-facts";
import { DishPicture } from "@/components/food/dish-picture";
import { Picture, PreloadPicture } from "@/components/food/picture";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { DishCard } from "@/lib/contracts/chat";
import type { CatalogueDish, ChatRestrictions, ForYou, Me, RightNow } from "@/lib/contracts/rest";
import { askFor, cuisinesFor } from "@/lib/food/cuisines";
import { hero } from "@/lib/food/photos";
import { allergenName, rupees } from "@/lib/format";
import { ideasRow, offers, UNTRIED } from "@/lib/past";
import { rightNowRow, type RightNowRow } from "@/lib/right-now";
import { greeting, suggestions } from "@/lib/suggestions";

import { PastOrders } from "./past";

const DIET = { veg: "Vegetarian", jain: "Jain", eggetarian: "Vegetarian and egg", nonveg: "All dishes" } as const;

/** From the loosest to the strictest. */
const STRICT = ["nonveg", "eggetarian", "veg", "jain"] as const;

/**
 * Where it goes, what is left out, what it may cost: the facts behind every suggestion, one press from a change.
 * What the person told Genie in a chat counts like the profile, so it stands here too.
 */
export function Facts({ me, said, only, className }: { me: Me; said?: ChatRestrictions; only?: "place" | "rules" | "diet"; className?: string }) {
  const { go } = useChatActions();
  const { allergens, extra_allergens, default_budget } = me.profile;
  const diet = said?.diet && STRICT.indexOf(said.diet) > STRICT.indexOf(me.profile.diet) ? said.diet : me.profile.diet;
  const avoided = [...new Set([...allergens, ...extra_allergens, ...(said?.allergens ?? []), ...(said?.this_order ?? [])])].map(allergenName);
  const fact = (Icon: LucideIcon, text: string, about: string, strong = false) => (
    <button
      type="button"
      onClick={() => go("preferences")}
      className="flex min-h-11 min-w-0 items-center gap-2 rounded-control px-2.5 text-small text-soft hover:bg-raised hover:text-ink"
    >
      <Icon aria-hidden className={cn("size-[18px] shrink-0", strong ? "text-citrus" : "text-faint")} />
      <span className="sr-only">{about}: </span>
      <span className={cn("truncate", strong && "font-[620] text-ink")}>{text}</span>
    </button>
  );
  return (
    <div className={cn("flex min-w-0 items-center gap-1", className)}>
      {(!only || only === "place") && fact(MapPin, me.default_address ? `${me.default_address.label}, ${me.default_address.line1}, ${me.default_address.city}` : "Add an address", "Delivery address", true)}
      {only !== "place" && fact(ShieldCheck, avoided.length ? `${DIET[diet]}, no ${new Intl.ListFormat("en", { type: "disjunction" }).format(avoided)}` : DIET[diet], "Diet and allergies")}
      {(!only || only === "rules") && fact(Wallet, `Up to ${rupees(default_budget)}`, "Usual budget")}
    </div>
  );
}

const asCard = (d: CatalogueDish): DishCard => ({
  dish_id: d.id,
  name: d.name,
  price: d.price,
  veg_type: d.veg_type,
  spice: d.spice_level,
  rating: d.rating,
  eta_minutes: d.eta_minutes,
  allergens: d.allergens,
  restaurant_id: d.restaurant_id,
  restaurant_name: d.restaurant_name,
  receipt: [],
});

function DishTile({ dish, busy, adding, className }: { dish: CatalogueDish; busy: boolean; adding: boolean; className?: string }) {
  const { addDish } = useChatActions();
  const [open, setOpen] = useState(false);
  const card = asCard(dish);
  return (
    <li className={cn("group relative w-[13.5rem] shrink-0 snap-start md:w-auto", className)}>
      <DishPicture
        dish={dish.name}
        sizes={TILE}
        className="aspect-[4/3] rounded-card [&_img]:transition-transform [&_img]:duration-500 [&_img]:ease-settle group-hover:[&_img]:scale-[1.04]"
      />
      <h3 className="mt-3 leading-snug font-[620]">
        {/* The whole tile opens the dish; the plus sits above it. */}
        <button type="button" onClick={() => setOpen(true)} className="text-left after:absolute after:inset-0 after:rounded-card">
          {dish.name}
        </button>
      </h3>
      <Numbers dish={card} />
      <p className="truncate text-small text-faint">{dish.restaurant_name}</p>
      <Contains dish={card} />
      <button
        type="button"
        aria-label={`Add ${dish.name} to your cart`}
        disabled={busy}
        onClick={() => addDish(card)}
        className={cn(
          "absolute top-2.5 right-2.5 grid size-11 place-items-center rounded-full transition-[background-color,color,transform] active:scale-90",
          adding ? "bg-citrus text-citrus-ink" : "bg-ground text-ink hover:bg-citrus hover:text-citrus-ink disabled:opacity-60",
        )}
      >
        {adding ? <LoaderCircle aria-hidden className="size-5 animate-spin" strokeWidth={2.5} /> : <Plus aria-hidden className="size-5" strokeWidth={2.5} />}
      </button>
      {open && <DishDialog dish={card} action="Add to cart" countable busy={busy} onAdd={(n) => addDish(card, n)} onClose={() => setOpen(false)} />}
    </li>
  );
}

/** What these really measure: too much, and every browser takes the next larger file. */
const TILE = "(min-width: 1400px) 19vw, (min-width: 1000px) 22vw, (min-width: 768px) 29vw, 213px";
const CIRCLE = "(min-width: 1024px) 128px, 106px";
/** The box is as tall as 27 to 29 rem from 1024 px, and a 3:2 picture has to fill that height. */
const HERO = "(min-width: 1024px) max(38vw, 700px), 100vw";

/** `null`: the server has not answered yet. "failed": it did not answer. */
export type RowDishes = CatalogueDish[] | null | "failed";

function Row({ title, why, dishes, more, busy, adding, onRetry }: { title: string; /** What it rests on, if it is about this person. */ why?: ReactNode; dishes: RowDishes; more: string; busy: boolean; adding: string | null; onRetry?: () => void }) {
  const { send } = useChatActions();
  if (dishes === "failed") {
    return (
      <section className="mt-14">
        <h2 className="type-heading text-lead">{title}</h2>
        <p className="mt-3 flex flex-wrap items-center gap-x-4 rounded-card bg-panel px-4 py-2 text-small text-soft">
          These dishes could not be loaded.
          <Button variant="text" size="bare" onClick={onRetry}>
            Try again
          </Button>
        </p>
      </section>
    );
  }
  if (dishes === null) {
    return (
      <section className="mt-14" role="status" aria-label={`Loading: ${title}`}>
        <h2 className="type-heading flex min-h-11 items-center text-lead">{title}</h2>
        {why}
        <div className="mt-3 flex gap-4 overflow-hidden md:grid md:grid-cols-3 md:gap-5 @4xl:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            // As tall as a tile: picture, name, numbers, restaurant, what is in it.
            <div key={i} aria-hidden className={cn("w-[13.5rem] shrink-0 animate-breathe md:w-auto", i === 3 && "md:@max-4xl:hidden")}>
              <div className="aspect-[4/3] rounded-card bg-panel" />
              <div className="mt-3 h-[1.375em] py-1"><div className="h-full w-4/5 rounded-chip bg-panel" /></div>
              <div className="h-[1.6875rem] py-1.5"><div className="h-full w-3/5 rounded-chip bg-panel" /></div>
              <div className="h-[2.875rem] py-1.5"><div className="h-full w-2/3 rounded-chip bg-panel" /></div>
            </div>
          ))}
        </div>
      </section>
    );
  }
  if (!dishes.length) return null;
  return (
    <section className="mt-14">
      <div className="flex items-center justify-between gap-4">
        <h2 className="type-heading text-lead">{title}</h2>
        <button type="button" onClick={() => send(more)} className="-mr-2 flex min-h-11 items-center gap-0.5 rounded-control px-2 text-small text-soft hover:text-ink">
          <span className="whitespace-nowrap">
            Ask <span className="max-sm:sr-only">Genie </span>for more
          </span>
          <ChevronRight aria-hidden className="size-[18px]" />
        </button>
      </div>
      {typeof why === "string" ? <p className="figures max-w-[68ch] text-small text-soft">{why}</p> : why}
      {/* A phone scrolls it sideways, with the next dish showing; wider screens fit it in. */}
      <ul className="scroll-quiet -mx-5 mt-3 flex snap-x scroll-px-5 gap-4 overflow-x-auto px-5 pb-1 [scrollbar-width:none] md:mx-0 md:grid md:grid-cols-3 md:gap-5 md:overflow-visible md:px-0 @4xl:grid-cols-4">
        {dishes.slice(0, 4).map((d, i) => (
          <DishTile key={d.id} dish={d} busy={busy} adding={d.id === adding} className={cn(i === 3 && "md:@max-4xl:hidden")} />
        ))}
      </ul>
    </section>
  );
}

/** What was looked up for the row of this hour, and where it comes from. Without a row: the room it will take. */
function Because({ row }: { row: RightNowRow | null }) {
  const Icon = row?.weather === "rain" ? CloudRain : Thermometer;
  return (
    <p className={cn("figures flex flex-wrap items-center gap-x-4 text-small text-soft", !row && "h-[4.3125rem] sm:h-[1.4375rem]")}>
      {row && (
        <span className="flex max-w-[68ch] gap-2">
          {row.weather && <Icon aria-hidden className="mt-[0.2em] size-[18px] shrink-0 text-faint" />}
          <span>{row.why}</span>
        </span>
      )}
      {row?.weather && (
        <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer" className="hit inline-block text-faint underline decoration-edge underline-offset-4 hover:text-ink">
          Weather data by Open-Meteo.com
        </a>
      )}
    </p>
  );
}

export function Welcome({
  me,
  now,
  said,
  cuisines,
  quick,
  rated,
  forYou = null,
  rightNow = "none",
  onItsWay = false,
  onRetry,
  busy = false,
  adding = null,
  composer,
}: {
  me: Me;
  /** Told to Genie in a chat; it applies on top of the profile. */
  said: ChatRestrictions;
  /** What can be had here. Null: not known yet. */
  cuisines?: string[] | null | "failed";
  now: number;
  /** Both from the catalogue search, already filtered by the server for this person. Empty hides the row. */
  quick: RowDishes;
  rated: RowDishes;
  /** What their own orders support. Null, and everything in it that is null, leaves the page as it is for a new person. */
  forYou?: ForYou | null;
  /** For this hour and this weather. Null: not known yet. "none" leaves the row out, whatever the reason. */
  rightNow?: RightNow | "none" | null;
  /** An order is on its way: nobody has to be offered it again. */
  onItsWay?: boolean;
  onRetry?: () => void;
  /** The cart is being changed: one change at a time. */
  busy?: boolean;
  /** The dish that is being added. */
  adding?: string | null;
  composer: ComponentProps<typeof Composer>;
}) {
  const { send } = useChatActions();
  const half = rupees(Math.max(100, Math.round(me.profile.default_budget / 2 / 50) * 50));
  const again = forYou ? offers(forYou, now, onItsWay) : [];
  const ideas = forYou && ideasRow(forYou);
  const beside = [quick, ideas ? forYou!.ideas!.dishes : rated].flatMap((r) => (Array.isArray(r) ? r : []));
  const row = rightNow && rightNow !== "none" && quick !== null ? rightNowRow(rightNow, now, beside) : null;
  const waiting = rightNow === null || (rightNow !== "none" && quick === null);
  const chips = suggestions(me, now, cuisines, said.allergens);
  if (forYou?.delivered) chips.splice(-1, 1, UNTRIED);
  return (
    <div className="scroll-quiet @container min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-[84rem] px-5 pb-16 md:px-8 wide:px-12">
        {/* The dish fills the corner of the page; words and message box keep clear of it. */}
        <div className="relative md:-mr-8 wide:-mr-12 @3xl:grid @3xl:grid-cols-[minmax(0,13fr)_minmax(0,10fr)] @3xl:gap-8">
          <div aria-hidden className="relative -mx-5 h-44 overflow-hidden md:mr-0 md:-ml-8 md:h-52 @3xl:order-last @3xl:m-0 @3xl:h-auto @3xl:rounded-bl-stage @[84rem]:rounded-br-stage short:max-md:hidden">
            <PreloadPicture photo={hero} sizes={HERO} />
            <Picture photo={hero} sizes={HERO} focus="42% 46%" eager />
          </div>
          <div className="pt-6 md:pr-8 @3xl:flex @3xl:min-h-[29rem] @3xl:flex-col @3xl:pt-2 @3xl:pr-0 @3xl:pb-9 low:@3xl:min-h-[27rem]">
            <Facts me={me} said={said} className="mb-5 -ml-2.5 max-lg:hidden @max-6xl:[&>:last-child]:hidden" />
            <h1 tabIndex={-1} className="type-display text-display outline-none max-md:text-[2.625rem] max-md:leading-[1.05] @3xl:mt-auto low:text-[3.125rem] low:leading-[1.05]">
              {greeting(now)}
              {me.display_name && `, ${me.display_name}`}
            </h1>
            <p className="mt-3 max-w-[34ch] text-lead text-soft">Say what you feel like eating. Genie finds it, checks it and orders it.</p>
            <Composer {...composer} large className="mt-7 flex-none max-md:hidden" />
            <ul aria-label="Examples" className="mt-5 flex flex-wrap gap-2 md:mt-4 @3xl:mb-auto">
              {chips.map((text) => (
                <li key={text}>
                  <button type="button" onClick={() => send(text)} className="min-h-11 rounded-full bg-raised px-4 py-2 text-left text-small leading-snug text-soft transition-colors hover:bg-lifted hover:text-ink">
                    {text}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <Facts me={me} said={said} only="rules" className="mt-4 -ml-2.5 md:hidden" />

        {again.length > 0 && <PastOrders offers={again} busy={busy} />}

        {(waiting || row) && (
          <Row
            title={row?.title ?? `Right now in ${me.default_address?.city ?? "your city"}`}
            why={<Because row={row} />}
            dishes={row?.dishes ?? null}
            more={row?.more ?? ""}
            busy={busy}
            adding={adding}
          />
        )}

        <section className="mt-12 md:mt-10">
          <h2 className="type-heading text-lead">In the mood for</h2>
          <ul className="-mx-5 mt-4 flex gap-5 overflow-x-auto px-5 [scrollbar-width:none] md:mx-0 md:justify-between md:gap-2 md:px-0">
            {cuisines === null &&
              [0, 1, 2, 3, 4].map((i) => (
                <li key={i} aria-hidden className="flex shrink-0 animate-breathe flex-col items-center gap-2.5 md:flex-1">
                  <div className="size-20 rounded-full bg-panel @4xl:size-24" />
                  <div className="h-[1.4375rem] py-1"><div className="h-full w-14 rounded-chip bg-panel" /></div>
                </li>
              ))}
            {(cuisines === null ? [] : cuisinesFor(me.profile.diet, cuisines)).map(({ name, dish }) => (
              <li key={name} className="shrink-0 md:flex-1">
                <button type="button" onClick={() => send(askFor(name))} className="group mx-auto flex w-20 flex-col items-center gap-2.5 rounded-card text-small text-soft hover:text-ink @4xl:w-24">
                  <DishPicture dish={dish} sizes={CIRCLE} className="size-20 rounded-full ring-citrus ring-offset-4 ring-offset-ground transition-shadow group-hover:ring-2 @4xl:size-24" />
                  <span className="whitespace-nowrap">{name}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>

        {ideas && <Row {...ideas} dishes={forYou!.ideas!.dishes} busy={busy} adding={adding} />}
        <Row title={`Quickest to ${me.default_address?.label ?? "you"}`} dishes={quick} busy={busy} adding={adding} onRetry={onRetry} more="Something that arrives within 30 minutes" />
        {!ideas && <Row title={`Top rated under ${half}`} dishes={rated} busy={busy} adding={adding} onRetry={onRetry} more={`The best rated dish under ${half}`} />}

        <p className="mt-14 text-small text-faint">
          The pictures show the kind of dish, not a restaurant&apos;s own.{" "}
          <Link href="/credits" className="hit inline-block py-1 underline decoration-edge underline-offset-4 hover:text-ink">
            Photo credits
          </Link>
        </p>
      </div>
    </div>
  );
}
