/**
 * Photos of dishes. The API has none, so the app matches a dish by its name to an openly licensed photo of that kind
 * of dish. It shows what the dish is, never what this restaurant serves: the dish window and the credits page say so.
 * A dish without a fitting photo gets a lettered tile (DishPicture), never a picture of something else.
 */
import credits from "./credits.json" with { type: "json" };
import { dishKey } from "./names.ts";

export interface FoodPhoto {
  /** File name in public/food, without extension. */
  id: string;
  /** Lower-case dish names it fits. */
  dishes: string[];
  alt: string;
  width: number;
  height: number;
  /** CSS object-position that keeps the food in view when cropped. */
  focus: string;
  title: string;
  author: string;
  licence: string;
  licenceUrl: string;
  source: string;
}

export const photos: FoodPhoto[] = credits;

const byDish = new Map(photos.flatMap((p) => p.dishes.map((d) => [d, p] as const)));

export const photoFor = (dishName: string): FoodPhoto | null => byDish.get(dishKey(dishName)) ?? null;
