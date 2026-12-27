/**
 * What the start of the app needs to know. The server asks for it together with the profile and draws the page with it,
 * so that nothing has to wait until the scripts have run. The browser asks in the same way later (LiveStore), and at
 * once for an answer that is missing.
 */
import type { CartOut, CatalogueDish, ChatRestrictions, ConversationSummary, ForYou, Me, OrderSummary, RightNow } from "../contracts/rest.ts";
import { splitName } from "../format/index.ts";

export const PATHS = { cart: "cart", conversations: "conversations?limit=50", orders: "orders?limit=20", restrictions: "chat/restrictions", forYou: "me/for-you", rightNow: "me/right-now" } as const;

export interface Answers {
  cart: CartOut;
  conversations: { conversations: ConversationSummary[] };
  orders: { orders: OrderSummary[]; next_cursor: string | null };
  restrictions: ChatRestrictions;
  quick: Found;
  rated: Found;
  /** Asked for only if there are orders: a new person has nothing to look back on. */
  forYou: ForYou;
  rightNow: RightNow | "none";
}

/** Null: it failed or took too long. */
export type First = { [K in keyof Answers]: Answers[K] | null };

/** The part of a catalogue search the start page shows. */
export interface Found {
  dishes: CatalogueDish[];
  cuisines: string[];
}

interface SearchAnswer {
  dishes: CatalogueDish[];
  restaurants: { restaurant: { id: string; name: string; cuisine: string } }[];
}

/** One dish of each kind: "Idli (Regular)" and "Idli (Large)" beside each other say the same thing twice. */
export function found({ dishes, restaurants }: SearchAnswer): Found {
  const kinds = new Set<string>();
  const one = dishes.filter((d) => !kinds.has(splitName(d.name).base) && kinds.add(splitName(d.name).base));
  // A dish of a search names its restaurant only by id: the name is on the restaurant's card.
  const names = new Map(restaurants.map((r) => [r.restaurant.id, r.restaurant.name]));
  return { dishes: one.slice(0, 4).map((d) => ({ ...d, restaurant_name: d.restaurant_name ?? names.get(d.restaurant_id) ?? null })), cuisines: [...new Set(restaurants.map((r) => r.restaurant.cuisine))] };
}

/** The two rows of the start page. The server applies the profile; what was said in chats is added. */
export function searches(me: Me, { allergens, diet }: ChatRestrictions): Record<"quick" | "rated", object> {
  const said = { exclude_allergens: allergens, ...(diet && { diet }), limit: 40 };
  const half = Math.max(100, Math.round(me.profile.default_budget / 2 / 50) * 50);
  return { quick: { ...said, sort: "fastest" }, rated: { ...said, sort: "top_rated", max_price: half } };
}
