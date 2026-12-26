import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, order, wide } from "../helpers.ts";
import { ask, cart, db, one, orders, start, talk, tell, turn, type Person } from "./real.ts";

/** One truth on every screen: what changes outside a conversation is seen in it (phase 5B.1). */
const plus = (page: Page) => page.getByRole("button", { name: /^Add .* to your cart$/ });
const placed = (page: Page) => expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed", { timeout: 15_000 });
const review = (page: Page) => order(page).getByRole("button", { name: "Review order" });
const fresh = async (page: Page) => {
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await expect(page.locator("main article")).toHaveCount(0);
};
/** The cart on the start page of a phone. */
const openCart = async (page: Page) => {
  if (!wide(page) && !(await order(page).count())) await page.locator("main").getByRole("button", { name: /^View cart/ }).click();
};
const deliverTo = (page: Page, p: Person, line1: string, city: string) => ask(page, p, "POST", "me/addresses?make_default=true", { label: "Work", line1, city });

test("from a plus on the start page straight to a placed order", async ({ page }) => {
  const p = await start(page, { budget: 5000 });
  await plus(page).first().click();
  await expect.poll(() => cart(p).length).toBe(1);
  await openCart(page);
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect.poll(() => cart(p)[0]!.quantity).toBe(2);
  const [line] = cart(p);
  await turn(page, () => review(page).click());
  await expect(page.locator("main article").last()).not.toContainText(/empty/i);
  await openOrder(page);
  await expect(accept(page)).toHaveText("Place order");
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await placed(page);
  expect(orders(p)).toBe(1);
  expect(db(`select i.dish_id, i.quantity from order_items i join orders o on o.id = i.order_id where o.user_id = '${p.id}'`)).toEqual([[line!.dish, "2"]]);
});

test("the same allergy in the profile and in another chat never makes a yes impossible", async ({ page }) => {
  const p = await start(page, { diet: "nonveg", allergens: ["egg", "soy"], budget: 800 });
  await tell(page, "one egg fried rice please");
  const old = talk(page);
  await ask(page, p, "PATCH", "me/profile", { allergens: [] });
  await fresh(page);
  await tell(page, "Chinese food, I am allergic to soy");
  const dish = one("select d.id from dishes d join restaurants r on r.id = d.restaurant_id where r.city = 'Bengaluru' and r.is_open and d.price between 250 and 400 and d.allergens = '{}' order by d.id limit 1");
  await ask(page, p, "POST", "cart/items", { dish_id: dish, quantity: 4 });
  await page.goto(`/c/${old}`);
  await expect(page.locator("main article")).toHaveCount(1);
  await tell(page, "checkout");
  await tell(page, "yes"); // typed, not pressed
  expect(orders(p)).toBe(0);
  await openOrder(page);
  await expect(accept(page)).toHaveText("Approve and place order");
  if (!wide(page)) await page.keyboard.press("Escape");
  await page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true").fill("yes");
  await page.keyboard.press("Enter");
  await placed(page);
  expect(orders(p)).toBe(1);
  await page.goBack();
  await expect(page.locator("main article")).toHaveCount(4);
  const told = (await page.locator("main article").allInnerTexts()).join("\n").match(/another chat/g);
  expect(told).toHaveLength(1);
});

test("an order that another conversation overtook has no button, and one way back", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  const first = talk(page);
  await fresh(page);
  await tell(page, "show me desserts");
  await page.goto(`/c/${first}`);
  await expect(page.locator("main article")).toHaveCount(1);
  await openOrder(page).catch(() => undefined);
  await expect(review(page)).toBeEnabled();
  await expect(accept(page)).toHaveCount(0);
  await turn(page, () => review(page).click());
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await placed(page);
  expect(orders(p)).toBe(1);
});

test("a change from another device takes the button away without a touch", async ({ page }) => {
  test.skip(!wide(page), "one size is enough");
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await expect(accept(page)).toBeEnabled();
  await ask(page, p, "PATCH", `cart/items/${cart(p)[0]!.dish}`, { quantity: 3 });
  await expect(accept(page)).toHaveCount(0, { timeout: 20_000 });
  await expect(order(page).getByRole("group", { name: /^Quantity of/ })).toContainText("3");
  expect(orders(p)).toBe(0);
});

test("a yes to an order that changed meanwhile shows the new one and places nothing", async ({ page }) => {
  const p = await start(page, { budget: 5000 });
  await tell(page, "one gulab jamun please");
  await ask(page, p, "PATCH", `cart/items/${cart(p)[0]!.dish}`, { quantity: 3 });
  await tell(page, "yes");
  expect(orders(p)).toBe(0);
  await expect(page.locator("main article").last()).toContainText("Your cart changed since I showed that order");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await expect(order(page)).toContainText("3 ×");
  await accept(page).click();
  await placed(page);
  expect(one(`select i.quantity from order_items i join orders o on o.id = i.order_id where o.user_id = '${p.id}'`)).toBe("3");
});

test("another city: new suggestions, the cart is kept but can't be ordered, and old options are closed", async ({ page }) => {
  const p = await start(page, { budget: 5000 });
  await tell(page, "show me desserts");
  await expect(page.getByRole("button", { name: /^Choose option/ }).first()).toBeEnabled();
  const talked = talk(page);
  const here = one("select d.id from dishes d join restaurants r on r.id = d.restaurant_id where r.city = 'Bengaluru' and r.is_open and d.veg_type = 'veg' order by d.id limit 1");
  await ask(page, p, "POST", "cart/items", { dish_id: here, quantity: 1 });
  await deliverTo(page, p, "2 Harbour Road", "Mumbai");

  await page.goto(`/c/${talked}`);
  await expect(page.locator("main article")).toHaveCount(1);
  await expect(page.getByRole("button", { name: /^Choose option/ }).and(page.locator(":enabled"))).toHaveCount(0);

  await page.goto("/");
  await expect(plus(page).nth(4)).toBeAttached();
  // The dishes come with the page, so what counts is what stands on it.
  const from = await page.locator("main li", { has: plus(page) }).locator("p.truncate").allInnerTexts();
  expect(from.length).toBeGreaterThan(4);
  const names = [...new Set(from)].map((n) => `'${n.replaceAll("'", "''")}'`).join();
  // Every name on the page, each found once: a name nobody knows or one of another city would show here.
  expect(db(`select city, count(*) from restaurants where name in (${names}) group by city`)).toEqual([["Mumbai", String(new Set(from).size)]]);
  await expect(page.getByRole("button", { name: /Delivery address/ }).locator("visible=true").first()).toContainText("Mumbai");
  const kinds = db("select distinct r.cuisine from restaurants r join dishes d on d.restaurant_id = r.id where r.city = 'Mumbai' and r.is_open and d.veg_type = 'veg' order by 1").flat();
  const offered = await page.locator("section", { has: page.getByRole("heading", { name: "In the mood for" }) }).getByRole("button").allInnerTexts();
  expect(offered.map((t) => t.trim()).sort()).toEqual(kinds);

  await openCart(page);
  expect(cart(p)).toEqual([{ dish: here, quantity: 1 }]);
  await expect(review(page)).toBeDisabled();
  await expect(order(page)).toContainText("your delivery address is in Mumbai");
  await expect(order(page)).not.toContainText(/About \d+ min/);
  expect(orders(p)).toBe(0);
});

test("what was said about an allergy stays in sight", async ({ page }) => {
  test.skip(!wide(page), "in the line above the conversation; on a phone it is in the preferences");
  await start(page, { diet: "nonveg" });
  await tell(page, "Chinese food, I am allergic to soy");
  const line = page.locator("header").getByRole("button", { name: /Diet and allergies/ });
  await expect(line).toContainText("no soy");
  await fresh(page);
  await expect(page.getByRole("button", { name: /Diet and allergies/ }).locator("visible=true").first()).toContainText("no soy");
});


test("an allergy of somebody who eats with them, typed in Hindi: this order only, on every way to the cart", async ({ page }) => {
  const p = await start(page, { diet: "nonveg", budget: 800 });
  const nutty = one("select d.id from dishes d join restaurants r on r.id = d.restaurant_id where r.city = 'Bengaluru' and r.is_open and d.allergens = '{peanut}' order by d.id limit 1");
  await tell(page, "मेरे बेटे को मूंगफली से एलर्जी है");
  expect(db(`select 1 from chat_restrictions where user_id = '${p.id}' and allergens <> '{}'`)).toEqual([]);
  await tell(page, "हाँ");
  const refused = await ask(page, p, "POST", "cart/items", { dish_id: nutty, quantity: 1 });
  expect(refused.body.error.code).toBe("ALLERGEN_CONFLICT");
  expect(cart(p)).toEqual([]);
  await page.goto("/preferences");
  await expect(page.getByRole("heading", { name: /next order only, for somebody who eats with you/ })).toBeVisible();
  expect(one(`select allergens from user_profiles where user_id = '${p.id}'`)).toBe("{}");
  await page.getByRole("button", { name: "Stop avoiding peanut" }).click();
  await expect(page.getByRole("heading", { name: /next order only/ })).toHaveCount(0);
  await ask(page, p, "POST", "cart/items", { dish_id: nutty, quantity: 1 });
  expect(cart(p)).toHaveLength(1);
});

test("words carried into a new conversation are sent once and do not stay in the box", async ({ page }) => {
  await start(page);
  await tell(page, "show me desserts");
  const box = page.getByRole("textbox", { name: "Message Genie" });
  await box.locator("visible=true").fill("one masala dosa please");
  await fresh(page);
  await expect(box.locator("visible=true")).toHaveValue("one masala dosa please");
  await turn(page, () => box.locator("visible=true").press("Enter"));
  for (const one of await box.all()) await expect(one).toHaveValue("");
});
