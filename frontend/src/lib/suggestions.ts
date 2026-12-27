import type { Me } from "./contracts/rest.ts";
import { rupees } from "./format/index.ts";

const hourInIndia = (now: number) => Number(new Intl.DateTimeFormat("en-IN", { hour: "numeric", hourCycle: "h23", timeZone: "Asia/Kolkata" }).format(now));

/**
 * Openers from facts we have: the hour in India, the profile and the kinds of food there are here (`there`, as in
 * cuisines.ts; null: not known yet). Each is a request Genie can act on, so nothing is suggested that nobody here
 * sells or that this person avoids.
 */
export function suggestions(me: Me, now: number, there?: string[] | null | "failed", avoids: string[] = []): string[] {
  const has = (kind: string) => (Array.isArray(there) ? there.includes(kind) : there !== null);
  const { diet, allergens } = me.profile;
  const paneer = ![...allergens, ...avoids].includes("dairy") && (diet !== "jain" || has("North Indian"));
  const hour = hourInIndia(now);
  const meal = hour < 11 ? "breakfast" : hour < 16 ? "lunch" : hour < 19 ? "a snack" : "dinner";
  const half = rupees(Math.max(100, Math.round(me.profile.default_budget / 2 / 50) * 50));
  return [
    `Something spicy for ${meal}, within 40 minutes`,
    `The best rated dish under ${half}`,
    ...(hour < 11 && has("South Indian") ? ["A masala dosa, please"] : paneer ? ["Paneer, but not too spicy"] : []),
    (hour >= 19 || hour < 4) && has("Desserts") ? "Dessert that arrives fast" : "Something that arrives within 30 minutes",
  ];
}

/** The word that goes with the greeting; at night there is a word but no greeting. */
export function partOfDay(now: number): "morning" | "afternoon" | "evening" | "night" {
  const hour = hourInIndia(now);
  return hour >= 23 || hour < 4 ? "night" : hour < 12 ? "morning" : hour < 17 ? "afternoon" : "evening";
}

export function greeting(now: number): string {
  const hour = hourInIndia(now);
  if (hour >= 4 && hour < 12) return "Good morning";
  if (hour >= 12 && hour < 17) return "Good afternoon";
  return "Good evening";
}
