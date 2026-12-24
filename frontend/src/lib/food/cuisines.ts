import type { Diet } from "../contracts/rest.ts";

/** What the catalogue search can filter by, each with the dish that stands for it. */
export const CUISINES: { name: string; dish: string; veg: boolean }[] = [
  { name: "North Indian", dish: "Kadai Paneer", veg: true },
  { name: "South Indian", dish: "Medu Vada", veg: true },
  { name: "Biryani", dish: "Veg Dum Biryani", veg: true },
  { name: "Street Food", dish: "Pav Bhaji", veg: true },
  { name: "Chinese", dish: "Veg Hakka Noodles", veg: true },
  { name: "Desserts", dish: "Gulab Jamun", veg: true },
  { name: "Healthy", dish: "Quinoa Salad", veg: true },
  { name: "Seafood", dish: "Prawn Curry", veg: false },
];

/** What tapping a kind says to Genie: "Show me South Indian food", but "Show me biryani". */
export const askFor = (name: string) => `Show me ${/(Indian|Chinese|Healthy)$/.test(name) ? `${name} food` : name.toLowerCase()}`;

/**
 * The kinds to offer on the start page. `there`: what the search found for this person at this address. No city has
 * every kind, and a button that can only lead to "nobody serves that here" is not offered. Without an answer the diet
 * decides alone; what a person may eat is decided by the server in any case, dish by dish.
 */
export const cuisinesFor = (diet: Diet, there?: string[] | "failed") =>
  Array.isArray(there) ? CUISINES.filter((c) => there.includes(c.name)) : CUISINES.filter((c) => c.veg || diet === "nonveg");
