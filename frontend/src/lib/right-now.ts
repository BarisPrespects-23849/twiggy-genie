/**
 * The row of the start page for this hour and this weather (GET /api/me/right-now). The server chose the dishes; here
 * are only the sentences. They say what was looked up and what came first because of it, and nothing about a dish that no
 * menu records: which one is warm, light or refreshing.
 */
import type { CatalogueDish, RightNow, RightNowDish } from "./contracts/rest.ts";
import { rupees, splitName } from "./format/index.ts";
import { partOfDay } from "./suggestions.ts";

export interface RightNowRow {
  title: string;
  why: string;
  weather: "rain" | "other" | null;
  dishes: RightNowDish[];
  more: string;
}

const FOOD: Record<string, string> = { "Street Food": "Street food", "North Indian": "North Indian food" };
const MEAL = { breakfast: "Breakfast", lunch: "Lunch", snack: "Snack time", dinner: "Dinner" } as const;

/** What put the first dish first? Only what is on screen counts. */
function because(kind: "rain" | "hot" | "cool" | null, shown: RightNowDish[]): string {
  if (shown[0]!.suits === "hour") return "Picked for the time of day.";
  if (!kind || !shown[0]!.suits) return "";
  if (kind === "hot") return "Mild dishes first, for the heat.";
  const foods = [...new Set(shown.filter((d) => d.suits === "weather").map((d) => FOOD[d.kitchen] ?? d.kitchen))];
  const said = foods.map((f, i) => (i && !f.startsWith("North") ? f.toLowerCase() : f));
  return `${said.join(" and ")} first, for the ${kind === "rain" ? "rain" : "cold"}.`;
}

/** Up to four dishes that none of the rows around them shows; what they repeat only fills up. */
function apart(dishes: RightNowDish[], beside: CatalogueDish[]): RightNowDish[] {
  const there = new Set(beside.map((d) => splitName(d.name).base));
  const repeats = (d: RightNowDish) => there.has(splitName(d.name).base);
  return [...dishes.filter((d) => !repeats(d)), ...dishes.filter(repeats)].slice(0, 4);
}

export function rightNowRow({ city, part, weather, within, joins, dishes }: RightNow, now: number, beside: CatalogueDish[]): RightNowRow | null {
  if (!dishes.length) return null;
  const shown = apart(dishes, beside);
  if (joins) {
    return { title: `More from ${joins}`, why: `These can join the order in your cart, for up to ${rupees(within)} each.`, weather: null, dishes: shown, more: "Surprise me" };
  }
  const hour = partOfDay(now);
  const kind = weather?.kind;
  const title = kind
    ? `${{ rain: "Rainy", hot: "Hot", cool: "Cool" }[kind]} ${hour} in ${city}`
    : part === "night"
      ? `${hour === "night" ? "Late night" : "Early morning"} in ${city}`
      : `${MEAL[part]} in ${city}`;
  const why = [weather && `Feels like ${weather.feels}°C.`, because(kind ?? null, shown), `Each within ${rupees(within)}.`];
  return { title, why: why.filter(Boolean).join(" "), weather: weather && (kind === "rain" ? "rain" : "other"), dishes: shown, more: "Surprise me" };
}
