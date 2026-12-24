import { ShieldCheck, Star } from "lucide-react";

import { cn } from "@/lib/cn";
import type { DishCard, VegType } from "@/lib/contracts/chat";
import { allergenName, list, receiptText, rupees } from "@/lib/format";

/** The square-and-dot mark Indian menus use. Shape differs as well as colour. */
export function VegMark({ type, className }: { type: VegType | string | null; className?: string }) {
  if (type !== "veg" && type !== "egg" && type !== "nonveg") return null;
  const look = {
    veg: { colour: "text-leaf", label: "Vegetarian", shape: <circle cx="8" cy="8" r="3.4" /> },
    egg: { colour: "text-saffron", label: "Contains egg", shape: <ellipse cx="8" cy="8" rx="2.8" ry="3.7" /> },
    nonveg: { colour: "text-chilli", label: "Not vegetarian", shape: <path d="M8 4.4 11.8 11H4.200Z" /> },
  }[type];
  return (
    <svg viewBox="0 0 16 16" role="img" aria-label={look.label} className={cn("size-4 shrink-0", look.colour, className)}>
      <rect x="1" y="1" width="14" height="14" rx="3" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <g fill="currentColor">{look.shape}</g>
    </svg>
  );
}

/** What the restaurant says is in it. A dish that lists nothing says so: silence would read as "free of all". */
export function Contains({ dish, className }: { dish: { veg_type: VegType | string | null; allergens: string[] }; className?: string }) {
  return (
    <p className={cn("flex items-start gap-2 text-small text-soft", className)}>
      <VegMark type={dish.veg_type} className="mt-[3.500px]" />
      {dish.allergens.length ? `Contains ${list(dish.allergens.map(allergenName))}` : "No allergens listed"}
    </p>
  );
}

/** Price, time and rating: the three numbers people compare, always in this order. */
export function Numbers({ dish, className }: { dish: Pick<DishCard, "price" | "eta_minutes" | "rating">; className?: string }) {
  return (
    <p className={cn("figures flex flex-wrap items-center gap-x-3 text-small text-soft", className)}>
      <span className="text-body font-[650] text-ink">{rupees(dish.price)}</span>
      {dish.eta_minutes !== null && <span>{dish.eta_minutes} min</span>}
      {dish.rating !== null && (
        <span className="inline-flex items-center gap-1">
          <Star aria-hidden className="size-3.5 fill-current" />
          <span className="sr-only">Rated </span>
          {dish.rating.toFixed(1)}
        </span>
      )}
    </p>
  );
}

/** Why the server let these dishes through, said once for all of them, with the limit of what it knows. */
export function Receipt({ receipt, className }: { receipt: string[]; className?: string }) {
  if (!receipt.length) return null;
  const allergens = receipt.some((r) => r.startsWith("no "));
  return (
    <p className={cn("flex items-start gap-2 text-small text-soft", className)}>
      <ShieldCheck aria-hidden className="mt-[2.500px] size-[18px] shrink-0 text-leaf" />
      <span>
        <span className="text-leaf">{receiptText(receipt)}.</span>
        {allergens && " Restaurant listings are not a guarantee."}
      </span>
    </p>
  );
}
