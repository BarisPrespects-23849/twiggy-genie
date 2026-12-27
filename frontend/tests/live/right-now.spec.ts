import { expect, test, type Page } from "@playwright/test";

import { order, sound, visit, watchErrors, wide } from "../helpers.ts";
import { cart, db, join, one, start, turns } from "./real.ts";

/** The row of the start page for this hour: whose it is, where its dishes come from, and that it changes nothing by itself. */
const HOUR = /^(Breakfast|Lunch|Snack time|Dinner|Late night|Early morning) in /;
const row = (page: Page, title: string | RegExp = HOUR) => page.locator("section", { has: page.getByRole("heading", { level: 2, name: title }) });
const home = async (page: Page) => {
  if (!wide(page)) await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
};
const plus = (page: Page, title?: string | RegExp) => row(page, title).getByRole("button", { name: /^Add .* to your cart$/ });
/** Where each dish on show comes from, by the database: the screen names the restaurant. */
const cities = async (page: Page, title?: string | RegExp) => {
  const places = await row(page, title).locator("li p.truncate").allInnerTexts();
  expect(places.length).toBeGreaterThan(1);
  return [...new Set(places.flatMap((n) => db(`select city from restaurants where name = '${n.replaceAll("'", "''")}'`).flat()))];
};

test("it stands above the kinds of food, comes with the page and starts nothing", async ({ page }) => {
  const errors = watchErrors(page);
  const sent: string[] = [];
  page.on("request", (r) => r.url().includes("/bff/") && sent.push(`${r.method()} ${new URL(r.url()).pathname}`));
  const p = await start(page, { city: "Mumbai" });
  await expect(row(page).getByRole("heading", { level: 2 })).toHaveText(/ in Mumbai$/);
  const [here, mood] = await Promise.all([row(page).boundingBox(), page.getByRole("heading", { name: "In the mood for" }).boundingBox()]);
  expect(here!.y + here!.height).toBeLessThan(mood!.y);
  expect(await cities(page)).toEqual(["Mumbai"]);
  await sound(page, "the start page with the row");
  expect(sent.filter((s) => !s.startsWith("GET"))).toEqual([]);
  expect([turns(p), cart(p).length]).toEqual([0, 0]);
  expect(errors).toEqual([]);
});

test("a dish opens and goes into the cart like any other, by keyboard too; then only that restaurant is offered", async ({ page }) => {
  const p = await start(page, { budget: 1500 });
  const first = row(page).getByRole("listitem").first();
  const place = await first.locator("p.truncate").innerText();
  await first.getByRole("button").first().focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  expect(cart(p)).toEqual([]);
  await plus(page).first().focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => cart(p).length).toBe(1);
  await expect(row(page, `More from ${place}`)).toBeVisible();
  const others = await row(page, `More from ${place}`).locator("li p.truncate").allInnerTexts();
  expect(new Set(others)).toEqual(new Set([place]));
  expect(cart(p)).toHaveLength(1);
  if (await order(page).count()) await sound(page, "the row beside a cart");
});

test("another address: the new city's dishes, never the old one's", async ({ page }) => {
  await start(page, { city: "Pune" });
  expect(await cities(page)).toEqual(["Pune"]);
  await page.route("**/bff/me/right-now", async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  await visit(page, "Preferences");
  await page.getByRole("button", { name: "Add an address" }).click();
  const form = page.getByRole("dialog");
  await form.getByLabel("Name").fill("Work");
  await form.getByLabel("Address", { exact: true }).fill("9 Harbour Road");
  await form.getByLabel("City").selectOption("Chennai");
  await form.getByRole("button", { name: "Deliver here from now on" }).click();
  await expect(form).toHaveCount(0);
  await home(page);
  await expect(page.getByRole("status", { name: "Loading: Right now in Chennai" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: / in Pune$/ })).toHaveCount(0);
  await expect(row(page).getByRole("heading", { level: 2 })).toHaveText(/ in Chennai$/);
  expect(await cities(page)).toEqual(["Chennai"]);
});

test("the next person at this browser sees their own city and their own rules", async ({ page, context }) => {
  await start(page, { city: "Delhi", diet: "nonveg", name: "Asha" });
  await expect(row(page).getByRole("heading", { level: 2 })).toHaveText(/ in Delhi$/);
  await context.clearCookies();
  await join(page, { city: "Hyderabad", diet: "jain", allergens: ["dairy", "gluten"], name: "Bela" });
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Bela");
  await expect(row(page).getByRole("heading", { level: 2 })).toHaveText(/ in Hyderabad$/);
  await expect(page.getByText(/Delhi/)).toHaveCount(0);
  await expect(row(page)).not.toContainText(/dairy|gluten/);
  const names = (await row(page).getByRole("heading", { level: 3 }).allInnerTexts()).map((n) => n.replace(/ \((Regular|Large|Special|Combo)\)$/, ""));
  for (const n of names) expect(one(`select bool_and(jain_friendly and veg_type = 'veg') from dishes where base_name = '${n}'`)).toBe("t");
});

test("a server that does not have it yet, or fails: the start page is as it was", async ({ page }) => {
  const errors = watchErrors(page);
  await page.route("**/bff/me/right-now", (r) => r.fulfill({ status: 404, json: { detail: "Not Found" } }));
  await start(page);
  await visit(page, "Preferences");
  await page.getByRole("button", { name: "₹800" }).click();
  await page.getByRole("button", { name: "Save preferences" }).click();
  await expect(page.getByText("Preferences saved.")).toBeVisible();
  await home(page); // the row is asked for again, by the browser this time
  await expect(row(page)).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");
  await expect(page.getByRole("heading", { name: "In the mood for" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /^Quickest to/ })).toBeVisible();
  expect(errors.filter((e) => !e.includes("404"))).toEqual([]);
});
