import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { test } from "node:test";

import { KINDS } from "../../fixtures/kinds.ts";
import { streams, turns } from "../../fixtures/screens.ts";
import { foldEvents } from "../chat/reducer.ts";
import type { Me } from "../contracts/rest.ts";
import { suggestions } from "../suggestions.ts";
import { dishKey } from "./names.ts";
import { askFor, CUISINES, cuisinesFor } from "./cuisines.ts";
import { photoFor, photos } from "./photos.ts";
import { complete, reasonFor, sharedReceipt } from "./reason.ts";

const offered = (events = turns(streams.dinner, 1)) => {
  const chat = foldEvents(events);
  const block = chat.turns.at(-1)!.blocks.find((b) => b.kind === "options")!;
  return { data: block.data, dishes: block.data.options.map((o) => complete(o.dish, chat.dishes[o.dish.dish_id])) };
};

test("the photos are those of the catalogue's dishes, each with its credit and file", () => {
  const known = new Set(KINDS.map(dishKey));
  assert.equal(known.size, 46);
  for (const p of photos) {
    assert.ok(p.dishes.some((d) => known.has(d)), p.id);
    assert.ok(p.title && p.author && p.alt && p.licenceUrl.startsWith("http") && p.source.startsWith("https://"), p.id);
    assert.match(p.licence, /^(CC BY(-SA)? |CC0|Public domain)/); // changes and commercial use allowed
    assert.ok(existsSync(new URL(`../../../public/food/${p.id}.jpg`, import.meta.url)), p.id);
  }
  assert.equal(new Set(photos.map((p) => p.source)).size, photos.length); // no photo stands for two dishes
});

test("every kind of dish has a photo of its own", () => {
  assert.deepEqual(KINDS.filter((k) => !photoFor(k)), []);
  assert.equal(new Set(KINDS.map((k) => photoFor(k)!.id)).size, 46);
});

test("portions share a photo; an unknown or similar dish never borrows one", () => {
  assert.equal(photoFor("Aloo Paratha (Large)")?.id, "aloo-paratha");
  assert.equal(photoFor("Veg Thali (Coastal)")?.id, "veg-thali-coastal");
  assert.equal(photoFor("Paneer"), null);
  assert.equal(photoFor("Egg Dosa"), null);
});

test("options are completed from the search results, and say one true thing each", () => {
  const { data, dishes } = offered();
  assert.ok(dishes.every((d) => d.receipt.length && d.rating !== null));
  assert.deepEqual(sharedReceipt(dishes), ["veg", "no peanut", "no soy"]);
  const reasons = data.options.map((o) => reasonFor(o.index, data, dishes));
  assert.equal(new Set(reasons).size, 3);
  assert.ok(reasons.every((r) => !/mild/i.test(r))); // all three are hot
});

test("nothing is called cheapest or first when another option is equal", () => {
  const { data, dishes } = offered();
  const equal = dishes.map((d) => ({ ...d, price: 200, eta_minutes: 20 }));
  for (const o of data.options) assert.doesNotMatch(reasonFor(o.index, data, equal), /cheapest|first/i);
});

test("the start page offers the kinds of food that can be had, and falls back to the diet", () => {
  const names = (...args: Parameters<typeof cuisinesFor>) => cuisinesFor(...args).map((c) => c.name);
  assert.deepEqual(names("nonveg", ["Seafood", "Biryani", "Something new"]), ["Biryani", "Seafood"]);
  assert.deepEqual(names("veg", []), []);
  assert.equal(names("nonveg", "failed").length, 8);
  assert.ok(!names("veg", "failed").includes("Seafood"));
});

test("nothing is suggested that nobody here sells or that this person avoids", () => {
  const me = (diet: string, allergens: string[] = []) => ({ profile: { diet, allergens, default_budget: 500 } }) as unknown as Me;
  const [morning, night] = [Date.parse("2026-12-23T08:00:00+05:30"), Date.parse("2026-12-23T20:00:00+05:30")];
  const all = (...a: Parameters<typeof suggestions>) => suggestions(...a).join("; ");
  assert.match(all(me("veg"), night, ["Desserts"]), /Dessert/);
  assert.doesNotMatch(all(me("veg"), night, ["Biryani"]), /Dessert/);
  assert.doesNotMatch(all(me("veg"), night, null), /Dessert/); // not known yet
  assert.match(all(me("veg"), morning, ["South Indian"]), /masala dosa/);
  assert.doesNotMatch(all(me("veg"), morning, ["North Indian"]), /dosa/);
  for (const [who, said] of [[me("veg", ["dairy"]), []], [me("veg"), ["dairy"]]] as [Me, string[]][]) assert.doesNotMatch(all(who, night, ["North Indian"], said), /Paneer/);
  assert.doesNotMatch(all(me("jain"), night, ["South Indian"]), /Paneer/);
});

test("a kind of food is asked for in plain words", () => {
  assert.deepEqual(CUISINES.map((c) => askFor(c.name).slice(8)), ["North Indian food", "South Indian food", "biryani", "street food", "Chinese food", "desserts", "Healthy food", "seafood"]);
});
