/**
 * How the demo reads a message: a list of words it knows, nothing more. The product reads messages on the server, with
 * rules and a language model; none of this goes into the live app.
 */
import { cuisines, dishes } from "./catalogue.ts";

export interface Reading {
  kind: "yes" | "no" | "unclear" | "checkout" | "track" | "cancel" | "empty" | "pick" | "order" | "browse" | "remove" | "count" | "heat" | "address" | "unknown";
  pick?: number;
  items: { base: string; quantity: number }[];
  allergens: string[];
  /** A reaction to something nobody named. */
  reaction: boolean;
  diet: "veg" | "jain" | null;
  query: string | null;
  cuisine: string | null;
  maxPrice: number | null;
  maxEta: number | null;
  minSpice: number | null;
  maxSpice: number | null;
  sort: "rating" | "price" | "eta" | null;
  /** Compared with what was just offered. */
  than: "cheaper" | "faster" | "milder" | null;
  /** To go with what is in the cart. */
  withIt: boolean;
}

const NUMBERS: Record<string, number> = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, eight: 8, ten: 10, twelve: 12 };
const ALLERGENS: [RegExp, string[]][] = [
  [/\bsoya?\b/, ["soy"]],
  [/\b(dairy|milk|lactose)\b/, ["dairy"]],
  [/\b(gluten|wheat)\b/, ["gluten"]],
  [/\bpeanuts?\b|\bgroundnuts?\b/, ["peanut"]],
  [/\b(tree nuts?|cashews?|almonds?)\b/, ["tree_nut"]],
  [/(?<!pea)(?<!tree )\bnuts?\b/, ["peanut", "tree_nut"]],
  [/\beggs?\b/, ["egg"]],
  [/\b(shellfish|prawns?|shrimps?|crab)\b/, ["shellfish"]],
];
const AVOID = /\b(allerg\w*|avoid|without|intoleran\w*|can'?t (?:eat|have)|no)\b/;
/** Words that name a kind of dish without naming one. */
const KINDS = ["paneer", "biryani", "dosa", "rice", "noodles", "chicken", "chaat", "salad", "paratha", "pav", "dal", "thali", "curry"];

export const baseOf = (name: string) => name.replace(/ \((Regular|Large)\)$/, "");
const plain = (s: string) => s.toLowerCase().replace(/[^a-z0-9₹ ]+/g, " ").replace(/\s+/g, " ").trim();
const bases = [...new Set(dishes.map((d) => baseOf(d.name)))].sort((a, b) => b.length - a.length);

function named(part: string): string | null {
  const words = new Set(part.split(" ").flatMap((w) => [w, w.replace(/s$/, "")]));
  return bases.find((b) => plain(b).replace(/^veg | coastal$/g, "").split(" ").every((w) => words.has(w))) ?? null;
}

export function read(message: string): Reading {
  const text = plain(message);
  const r: Reading = {
    kind: "unknown", items: [], allergens: [], reaction: false, diet: null, query: null, cuisine: null, maxPrice: null, maxEta: null,
    minSpice: null, maxSpice: null, sort: null, than: null, withIt: /\b(with it|with that|on the side|also)\b/.test(text),
  }; // prettier-ignore
  const is = (kind: Reading["kind"]): Reading => ({ ...r, kind });

  if (/^(yes|yes please|haan|yep|place it|yes place it|go ahead)$/.test(text)) return is("yes");
  if (/^(no|nahi|nope|no thanks|stop|not now)$/.test(text)) return is("no");
  if (/^(maybe|i think so|probably|hmm+|i guess( so)?|not sure|ok|okay)$/.test(text)) return is("unclear");
  if (/^(checkout|check out|review( my| the)? order|place( my| the)? order)$/.test(text)) return is("checkout");
  if (/^cancel\b/.test(text)) return is("cancel");
  if (/\btrack\b|\bwhere is my (order|food)\b/.test(text)) return is("track");
  if (/^(clear|empty)\b.*\bcart$/.test(text)) return is("empty");
  if (/^\d$/.test(text)) return { ...r, kind: "pick", pick: Number(text) };
  if (/\bis (it|this|that) (very |too )?spicy\b|\bhow spicy\b/.test(text)) return is("heat");
  if (/\b(deliver|send) (it )?to\b|\bchange (the |my )?address\b/.test(text)) return is("address");

  if (AVOID.test(text)) {
    // "No soy, my friend is allergic" and "one dosa, no peanuts": only the words next to the avoiding word count.
    for (const part of message.toLowerCase().split(/[.,;!?]| but /))
      if (AVOID.test(part)) for (const [word, codes] of ALLERGENS) if (word.test(part)) r.allergens.push(...codes);
    r.allergens = [...new Set(r.allergens)];
  }
  r.reaction = !r.allergens.length && /\b(throat|swell\w*|swollen|rash|hives|reaction|itch\w*)\b/.test(text);
  if (/\bjain\b/.test(text)) r.diet = "jain";
  else if (/\b(vegetarian|pure veg)\b/.test(text)) r.diet = "veg";

  const eta = /\b(?:within|under|in|less than)? ?(\d{1,3}) ?(?:min|mins|minutes)\b/.exec(text);
  if (eta) r.maxEta = Number(eta[1]);
  const price = /\b(?:under|below|less than|up to|upto|within|max)\s*(?:rs )?₹? ?(\d{2,5})\b(?! ?min)/.exec(text);
  if (price) r.maxPrice = Number(price[1]);
  if (/\bless spicy\b|\bmilder\b/.test(text)) r.than = "milder";
  else if (/\bcheaper\b/.test(text)) r.than = "cheaper";
  else if (/\bfaster\b|\bquicker\b/.test(text)) r.than = "faster";
  if (/\b(mild|not (too |very )?spicy|no spice)\b/.test(text)) r.maxSpice = 2;
  else if (r.than !== "milder" && /\b(spicy|hot|fiery)\b/.test(text)) r.minSpice = 3;
  if (/\bbest\b|\btop rated\b|\bbest rated\b/.test(text)) r.sort = "rating";
  else if (/\bcheap(est)?\b/.test(text)) r.sort = "price";
  else if (/\bfast(est)?\b|\bquick(est)?\b/.test(text)) r.sort = "eta";
  r.cuisine = cuisines.find((c) => text.includes(c.toLowerCase())) ?? (/\bdesserts?\b|\bsweet\b/.test(text) ? "Desserts" : null);

  const removing = /^(remove|delete|take out|drop)\b/.test(text);
  for (const part of message.toLowerCase().split(/[,.;!?]| and | plus /).map(plain)) {
    const base = named(part);
    if (!base || r.items.some((i) => i.base === base)) continue;
    const n = /\b(\d{1,2}|a|an|one|two|three|four|five|six|eight|ten|twelve)\b/.exec(part.replace(/\d+ ?min\w*|₹ ?\d+|under \d+/g, ""));
    r.items.push({ base, quantity: n ? (NUMBERS[n[1]!] ?? Number(n[1])) : 1 });
  }
  if (removing && r.items.length) return is("remove");
  if (r.items.length) return is("order");
  const count = /^(?:make (?:it|that)|i want) (\d{1,2}|two|three|four|five|six)$/.exec(text);
  if (count) return { ...r, kind: "count", pick: NUMBERS[count[1]!] ?? Number(count[1]) };
  r.query = KINDS.find((k) => new RegExp(`\\b${k}\\b`).test(text)) ?? null;
  const wish = r.query || r.cuisine || r.maxPrice || r.maxEta || r.minSpice || r.maxSpice !== null || r.sort || r.than;
  if (wish || r.allergens.length || r.diet || /\b(hungry|dinner|lunch|breakfast|snack|something)\b/.test(text)) return is("browse");
  return r;
}
