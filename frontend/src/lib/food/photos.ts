/**
 * Photos of dishes. The API has none, so the app matches a dish by its name to an openly licensed photo of that kind
 * of dish. It shows what the dish is, never what this restaurant serves: the dish window and the credits page say so.
 * A dish without a fitting photo gets a lettered tile (DishPicture), never a picture of something else.
 *
 * pictures.json is made by scripts/pictures.mjs from photos/ and credits.json. Authors and licences are only on the
 * credits page, so they are not sent with every page.
 */
import pictures from "./pictures.json" with { type: "json" };
import { dishKey } from "./names.ts";

export interface Picture {
  /** File name in photos/, without extension. */
  id: string;
  /** Of the files themselves, so a browser may keep them for ever. */
  hash: string;
  /** Shown until the photo is there. */
  colour: string;
}

export interface DishPhoto extends Picture {
  /** Lower-case dish names it fits. */
  dishes: string[];
  /** CSS object-position that keeps the food in view when cropped. */
  focus: string;
}

const { dish, hero: wide, fallback } = pictures.widths;

export const photos: DishPhoto[] = pictures.dishes;
export const hero: Picture = pictures.hero;

const byDish = new Map(photos.flatMap((p) => p.dishes.map((d) => [d, p] as const)));

export const photoFor = (dishName: string): DishPhoto | null => byDish.get(dishKey(dishName)) ?? null;

const file = ({ id, hash }: Picture, end: string) => `/food/${id}-${hash}-${end}`;

/** The addresses of a picture in every width it was made in, for `srcset`. */
export const srcSet = (p: Picture) => (p.id === hero.id ? wide : dish).map((w) => `${file(p, `${w}.avif`)} ${w}w`).join(", ");

/** One WebP for browsers that know no AVIF. */
export const plainSrc = (p: Picture) => file(p, `${fallback}.webp`);
