/**
 * Makes the pictures the app shows from the photos in photos/: `npm run pictures`, after a photo was added or changed.
 *
 * They are made once and committed, not converted when somebody asks for them. Converting on request cost every first
 * visitor half a second a picture, and Vercel tells browsers to ask again for such a picture on every visit. Here the
 * name holds a hash of what is in the files, so a browser may keep them for ever (next.config.ts): whatever changes a
 * picture, the photo, a setting here or the library, gives it a new address.
 */
import { createHash } from "node:crypto";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";

import sharp from "sharp"; // comes with Next.js

/** Every width a dish is shown at, from a small circle to the dish window on a sharp screen. */
const DISH = [160, 320, 640, 960];
const HERO = [640, 960, 1280, 1920];
/** For the few browsers without AVIF (Safari before 16.4). */
const FALLBACK = 640;
const AVIF = { quality: 50, effort: 4, chromaSubsampling: "4:2:0" };
const WEBP = { quality: 78 };

const root = new URL("..", import.meta.url);
const credits = JSON.parse(readFileSync(new URL("src/lib/food/credits.json", root), "utf8"));
const out = new URL("public/food/", root);
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });

async function make(file, widths) {
  const photo = readFileSync(new URL(`photos/${file}`, root));
  const id = file.replace(/\.jpg$/, "");
  const { width } = await sharp(photo).metadata();
  const files = [];
  for (const w of widths) files.push([`${w}.avif`, await sharp(photo).resize({ width: Math.min(w, width) }).avif(AVIF).toBuffer()]);
  files.push([`${FALLBACK}.webp`, await sharp(photo).resize({ width: FALLBACK }).webp(WEBP).toBuffer()]);
  const all = createHash("sha256");
  for (const [end, data] of files) all.update(`${end} ${data.length} `).update(data);
  const hash = all.digest("hex").slice(0, 8);
  for (const [end, data] of files) writeFileSync(new URL(`${id}-${hash}-${end}`, out), data);
  // One quiet colour of the photo, shown until it is there.
  const [r, g, b] = await sharp(photo).resize(1, 1).modulate({ brightness: 0.55 }).removeAlpha().raw().toBuffer();
  return { hash, colour: `#${[r, g, b].map((n) => n.toString(16).padStart(2, "0")).join("")}` };
}

const files = readdirSync(new URL("photos/", root)).filter((f) => f.endsWith(".jpg")).sort();
const made = {};
for (const file of files) made[file.replace(/\.jpg$/, "")] = await make(file, file === "hero.jpg" ? HERO : DISH);

// Only what the browser needs. Titles, authors and licences stay with the credits page.
const dishes = credits.map(({ id, dishes, focus }) => ({ id, ...made[id], dishes, focus }));
writeFileSync(new URL("src/lib/food/pictures.json", root), `${JSON.stringify({ widths: { dish: DISH, hero: HERO, fallback: FALLBACK }, hero: { id: "hero", ...made.hero }, dishes }, null, 1)}\n`);
console.log(`${files.length} photos, ${readdirSync(out).length} pictures`);
