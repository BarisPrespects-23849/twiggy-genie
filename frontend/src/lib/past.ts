/**
 * What the start page says about a person's own orders (GET /api/me/for-you). The server counts and checks; here are only
 * the sentences, each with the numbers it rests on, and the message each button sends. Genie then looks everything up
 * again and asks before anything is ordered.
 */
import type { ForYou, PastOrder } from "./contracts/rest.ts";
import { day, list, rupees } from "./format/index.ts";

export interface Offer {
  title: string;
  /** Dish names for the picture and the text. */
  dishes: string[];
  what: string;
  /** The restaurant, and what it costs today if it can be had. */
  where: string;
  why: string;
  /** Why it can't be had now. */
  problem: string | null;
  button: string;
  says: string;
}

const what = (o: PastOrder) => list(o.items.map((i) => (i.quantity > 1 ? `${i.quantity} × ${i.name}` : i.name)));
const basket = (o: PastOrder) => JSON.stringify(o.items.map((i) => [i.dish_id, i.quantity]).sort());

function today(total: number, o: PastOrder): string {
  const then = o.items.reduce((sum, i) => sum + i.price_then * i.quantity, 0);
  return then === total ? rupees(total) : `${rupees(total)} today, it was ${rupees(then)}`;
}

function problem(o: PastOrder): string | null {
  const gone = o.items.filter((i) => i.problem);
  // The same reason for every dish, a closed restaurant say, is told once.
  if (!gone.length) return null;
  return gone.length === o.items.length && gone.every((i) => i.problem === gone[0]!.problem) ? gone[0]!.problem! : `${gone[0]!.name}: ${gone[0]!.problem}`;
}

/** Their usual, and the last order unless that is the same or still on its way. */
export function offers({ usual, last }: ForYou, now: number, onItsWay: boolean): Offer[] {
  const offer = (o: PastOrder, title: string, why: string, button: string, says: string, like: string): Offer => ({
    title,
    dishes: o.items.map((i) => i.name),
    what: what(o),
    where: o.restaurant_name + (o.total === null ? "" : `, ${today(o.total, o)}`),
    why,
    problem: problem(o),
    button: o.available ? button : "Find something similar",
    says: o.available ? says : like,
  });
  return [
    ...(usual ? [offer(usual, "Your usual", `${usual.times} of your last ${usual.of} delivered orders`, "Order my usual", "Order my usual", "Something similar to my usual")] : []),
    ...(last && !onItsWay && !(usual && basket(usual) === basket(last)) ? [offer(last, "Order again", `Ordered ${day(last.placed_at, now)}`, "Order it again", "Repeat my last order", "Anything similar to my last order?")] : []),
  ];
}

export const UNTRIED = "Something I haven't tried yet";

/** The row of dishes they have not had lately, in the direction their orders point. */
export function ideasRow({ ideas }: ForYou): { title: string; why: string; more: string } | null {
  if (!ideas) return null;
  const { cuisine, times, of, spend } = ideas;
  const usually = spend === null ? "" : `usually spend around ${rupees(spend)}`;
  if (cuisine) {
    return {
      title: `More ${cuisine} to try`,
      why: `${times} of your last ${of} delivered orders were ${cuisine}${usually && `, and you ${usually}`}. You haven't had these lately.`,
      more: `Show me ${cuisine} food`,
    };
  }
  return { title: "New for you, at your usual spend", why: `You ${usually}. You haven't had these lately.`, more: UNTRIED };
}
