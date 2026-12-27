import assert from "node:assert/strict";
import { test } from "node:test";

import type { CatalogueDish, RightNow, RightNowDish } from "./contracts/rest.ts";
import { rightNowRow } from "./right-now.ts";
import { greeting, partOfDay } from "./suggestions.ts";

const at = (hour: number, minute = 0) => Date.parse(`2026-12-28T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00+05:30`);
let id = 0;
const dish = (name: string, kitchen: string, suits: RightNowDish["suits"] = "hour") => ({ id: `d${id++}`, name, kitchen, suits }) as RightNowDish;
const now = (more: Partial<RightNow> = {}): RightNow => ({
  city: "Pune",
  part: "dinner",
  weather: null,
  within: 500,
  joins: null,
  dishes: [dish("Dal", "North Indian"), dish("Dosa", "South Indian")],
  until: "",
  ...more,
});
const sky = (kind: "rain" | "hot" | "cool" | null, feels = 24) => ({ kind, feels, source: "open-meteo" as const });
const anytime = [dish("Roll", "Street Food", null), dish("Dal", "North Indian", null)];
const said = (r: RightNow, hour: number) => {
  const row = rightNowRow(r, at(hour), [])!;
  return [row.title, row.why, row.weather];
};

test("without a weather the hour is the heading, and no weather is made up", () => {
  assert.deepEqual(said(now({ part: "breakfast" }), 8), ["Breakfast in Pune", "Picked for the time of day. Each within ₹500.", null]);
  assert.deepEqual(said(now({ part: "lunch" }), 13), ["Lunch in Pune", "Picked for the time of day. Each within ₹500.", null]);
  assert.deepEqual(said(now({ part: "snack" }), 17), ["Snack time in Pune", "Picked for the time of day. Each within ₹500.", null]);
  assert.deepEqual(said(now(), 20), ["Dinner in Pune", "Picked for the time of day. Each within ₹500.", null]);
  assert.deepEqual(said(now({ part: "night", dishes: anytime }), 1), ["Late night in Pune", "Each within ₹500.", null]);
  assert.deepEqual(said(now({ part: "night", dishes: anytime }), 4), ["Early morning in Pune", "Each within ₹500.", null]);
});

test("the temperature is called what it is, and only a reason that holds is given", () => {
  const street = [dish("Pav Bhaji", "Street Food", "weather"), dish("Kadai Paneer", "North Indian", "weather"), dish("Dosa", "South Indian")];
  assert.deepEqual(said(now({ weather: sky("rain"), dishes: street }), 20), ["Rainy evening in Pune", "Feels like 24°C. Street food and North Indian food first, for the rain. Each within ₹500.", "rain"]);
  // It rains, and no kitchen here is the one for it: a fact, not a reason.
  assert.deepEqual(said(now({ weather: sky("rain") }), 8), ["Rainy morning in Pune", "Feels like 24°C. Picked for the time of day. Each within ₹500.", "rain"]);
  assert.deepEqual(said(now({ weather: sky("hot", 38), dishes: street }), 13), ["Hot afternoon in Pune", "Feels like 38°C. Mild dishes first, for the heat. Each within ₹500.", "other"]);
  assert.deepEqual(said(now({ weather: sky("cool", 12), dishes: [dish("Biryani", "Biryani", "weather")] }), 1), ["Cool night in Pune", "Feels like 12°C. Biryani first, for the cold. Each within ₹500.", "other"]);
  // Nothing worth mentioning is not "clear" or "sunny"
  assert.deepEqual(said(now({ weather: sky(null, 27) }), 20), ["Dinner in Pune", "Feels like 27°C. Picked for the time of day. Each within ₹500.", "other"]);
});

test("the heading never contradicts the greeting", () => {
  for (let hour = 0; hour < 24; hour++) {
    const part = partOfDay(at(hour, 30));
    const hello = greeting(at(hour, 30)).split(" ")[1];
    assert.ok(part === hello || (part === "night" && hello === "evening"), `${hour}: ${part}, ${hello}`);
  }
});

test("dishes of the rows around it come last, and four are enough", () => {
  const dishes = ["Dal (Large)", "Dosa", "Idli", "Upma", "Vada", "Roll"].map((n) => dish(n, "South Indian"));
  const beside = [{ name: "Dal" }, { name: "Idli (Combo)" }] as CatalogueDish[];
  assert.deepEqual(rightNowRow(now({ dishes }), at(20), beside)!.dishes.map((d) => d.name), ["Dosa", "Upma", "Vada", "Roll"]);
  assert.deepEqual(rightNowRow(now({ dishes: dishes.slice(0, 3) }), at(20), beside)!.dishes.map((d) => d.name), ["Dosa", "Dal (Large)", "Idli"]);
  assert.equal(rightNowRow(now({ dishes: [] }), at(20), beside), null);
});

test("beside a cart it speaks of that restaurant and of nothing else", () => {
  const row = rightNowRow(now({ joins: "Cafe 1", within: 180, weather: null }), at(20), [])!;
  assert.deepEqual([row.title, row.why, row.weather], ["More from Cafe 1", "These can join the order in your cart, for up to ₹180 each.", null]);
});
