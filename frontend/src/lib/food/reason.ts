import type { ComparisonResult, DishCard } from "../contracts/chat.ts";
import { spiceLabel } from "../format/index.ts";

/** Options carry fewer fields than the search results they came from: fill the gaps from the full card. */
export function complete(brief: DishCard, known: DishCard | undefined): DishCard {
  if (!known) return brief;
  const given = Object.entries(brief).filter(([, v]) => v !== null && !(Array.isArray(v) && v.length === 0));
  return { ...known, ...Object.fromEntries(given) };
}

/**
 * The one line that says why this dish is here, from the numbers on the table and nothing else. "Mildest" is said
 * only of a dish that is mild, and nothing is "best" of a single option.
 */
export function reasonFor(index: number, data: ComparisonResult, dishes: DishCard[]): string {
  const dish = dishes[data.options.findIndex((o) => o.index === index)]!;
  const heat = dish.spice === null ? null : spiceLabel(dish.spice);
  if (data.options.length > 1) {
    // The server names one dish even when two are equal; a claim is only made if it is true of one.
    const only = (value: (d: DishCard) => number | null) =>
      value(dish) !== null && dishes.filter((d) => value(d) === value(dish)).length === 1;
    const cheap = data.cheapest === index && only((d) => d.price);
    const fast = data.fastest === index && only((d) => d.eta_minutes);
    if (cheap && fast) return "Cheapest, and here first";
    if (cheap) return "Cheapest of these";
    if (fast) return "Here first";
    const rated = dishes.map((d) => d.rating ?? 0);
    const best = Math.max(...rated);
    if (dish.rating === best && rated.filter((r) => r === best).length === 1) return "Best rated";
    if (data.mildest === index && (dish.spice ?? 5) <= 2 && only((d) => d.spice)) return "Mildest of these";
  }
  return heat ?? "";
}

/** One safety line for a whole group, if the server applied the same filters to every dish in it. */
export function sharedReceipt(dishes: DishCard[]): string[] | null {
  const [first] = dishes;
  const same = first && first.receipt.length > 0 && dishes.every((d) => d.receipt.join() === first.receipt.join());
  return same ? first.receipt : null;
}
