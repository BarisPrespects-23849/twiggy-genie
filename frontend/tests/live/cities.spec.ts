import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, visit } from "../helpers.ts";
import { cart, db, newEmail, one, orders, PASSWORD, talk, tell, turn, type Person } from "./real.ts";

/** Every city of the dataset, from the sign-up form to a cancelled order, and then a move to the next city. */
const restaurants = JSON.parse(readFileSync(new URL("../../../twiggy_genie_v1/restaurants.json", import.meta.url), "utf8")) as { city: string }[];
const CITIES = [...new Set(restaurants.map((r) => r.city))].sort();

const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const mood = (page: Page) => page.locator("section", { has: page.getByRole("heading", { name: "In the mood for" }) }).getByRole("button");
const kinds = (city: string) =>
  db(`select distinct r.cuisine from restaurants r join dishes d on d.restaurant_id = r.id where r.city = '${city}' and r.is_open and d.veg_type = 'veg'`).flat().sort();
const offered = async (page: Page) => (await mood(page).allInnerTexts()).map((t) => t.trim()).sort();
/** Where the restaurants of everything Genie offered in this conversation are. */
const citiesShown = (conversation: string) =>
  db(`select distinct r.city from conversation_events e, jsonb_array_elements(e.data->'options') o join restaurants r on r.id = o->'dish'->>'restaurant_id' where e.conversation_id = '${conversation}' and e.type = 'results.comparison'`).flat();

for (const [i, city] of CITIES.entries()) {
  const next = CITIES[(i + 1) % CITIES.length]!;
  test(`${city}: sign up, look around, order, track and cancel, then move to ${next}`, async ({ page }) => {
    const email = newEmail();
    await page.goto("/signup");
    await page.getByLabel("Your name").fill("Meera");
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByText("Vegetarian", { exact: true }).click();
    await page.getByRole("button", { name: "₹800" }).click();
    await page.getByLabel("Address", { exact: true }).fill("4 Hill Road");
    await page.getByLabel("City").selectOption(city);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(heading(page)).toContainText("Meera");
    const p: Person = { id: one(`select id from users where email = '${email}'`), email };

    await expect(page.getByRole("button", { name: /Delivery address/ }).locator("visible=true").first()).toContainText(city);
    await expect(mood(page).first()).toBeVisible();
    expect(await offered(page)).toEqual(kinds(city));
    await page.screenshot({ path: `screenshots/integrated/cities/${city.toLowerCase()}.png` });

    // Every kind of food on offer leads to something here
    for (const kind of kinds(city)) {
      await turn(page, () => mood(page).filter({ hasText: kind }).click());
      await expect(page.getByRole("button", { name: /^Choose option/ }).first()).toBeVisible();
      expect(citiesShown(talk(page))).toEqual([city]);
      await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
      await expect(page.locator("main article")).toHaveCount(0);
    }

    const dish = one(`select lower(d.base_name) from dishes d join restaurants r on r.id = d.restaurant_id where r.city = '${city}' and r.is_open and d.veg_type = 'veg' group by 1 order by count(*) desc, 1 limit 1`);
    await tell(page, `one ${dish} please`);
    await openOrder(page);
    expect(cart(p)).toHaveLength(1);
    await accept(page).click();
    await expect(heading(page)).toHaveText("Order placed", { timeout: 15_000 });
    expect(orders(p)).toBe(1);
    expect(db(`select r.city, o.delivery_city from orders o join restaurants r on r.id = o.restaurant_id where o.user_id = '${p.id}'`)).toEqual([[city, city]]);
    await page.getByRole("button", { name: "Cancel order" }).click();
    await page.getByRole("group", { name: "Cancel this order?" }).getByRole("button", { name: "Cancel order" }).click();
    await expect(heading(page)).toHaveText("Cancelled");

    await visit(page, "Preferences");
    await page.getByRole("button", { name: "Add an address" }).click();
    const form = page.getByRole("dialog");
    await form.getByLabel("Name").fill("Work");
    await form.getByLabel("Address", { exact: true }).fill("9 Harbour Road");
    await form.getByLabel("City").selectOption(next);
    await form.getByRole("button", { name: "Deliver here from now on" }).click();
    await expect(form).toHaveCount(0);
    await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
    await expect.poll(() => offered(page)).toEqual(kinds(next));
    await tell(page, "something spicy for dinner");
    expect(citiesShown(talk(page))).toEqual([next]);
    await page.reload();
    await expect(page.locator("main article")).toHaveCount(1);
    expect(one(`select city from addresses where user_id = '${p.id}' and is_default`)).toBe(next);
  });
}
