import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, order, wide } from "../helpers.ts";
import { ask, cart, one, orders, start, talk, tell, turn } from "./real.ts";

const add = (page: Page) => page.getByRole("button", { name: /^Add .* to your cart$/ });
const quantity = (page: Page) => order(page).getByRole("group", { name: /^Quantity of/ });
/** The number the server has confirmed. Before that, the one that was pressed for shows at once, marked as busy. */
const settled = (page: Page, n: number) => expect(quantity(page).locator("[aria-live]").and(page.locator("[aria-busy=false]"))).toHaveText(String(n));
/** The cart, also when it is a sheet and nothing was said yet. */
async function openCart(page: Page) {
  if (wide(page) || (await order(page).count())) return;
  await page.locator("main").getByRole("button", { name: /^View cart/ }).click();
}

/** Adds dishes from the start page until one is from another restaurant than the cart. */
async function untilAsked(page: Page) {
  const dialog = page.getByRole("dialog", { name: "Start a new cart?" });
  await expect(add(page).nth(5)).toBeVisible();
  for (let i = 0; i < 6 && !(await dialog.count()); i++) {
    await add(page).nth(i).click();
    await page.waitForTimeout(400);
  }
  await expect(dialog).toBeVisible();
  return dialog;
}

test("add, change, remove and undo: the screen follows the server", async ({ page }) => {
  const p = await start(page);
  await add(page).first().click();
  await expect.poll(() => cart(p).length).toBe(1);
  await openCart(page);
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await settled(page, 2);
  expect(cart(p)[0]!.quantity).toBe(2);
  await order(page).getByRole("button", { name: /^One less/ }).click();
  await settled(page, 1);
  expect(cart(p)[0]!.quantity).toBe(1);
  await order(page).getByRole("button", { name: /^Remove/ }).click();
  await expect(order(page).getByText(/^Removed/)).toBeVisible();
  expect(cart(p)).toEqual([]);
  await order(page).getByRole("button", { name: "Undo" }).click();
  await expect(quantity(page)).toHaveCount(1);
  expect(cart(p)).toHaveLength(1);
  await page.reload();
  await openCart(page);
  await expect(quantity(page)).toHaveCount(1);
});

test("quick presses all count, show at once, and nothing can be ordered before the server has the last number", async ({ page }) => {
  const p = await start(page, { budget: 5000 });
  await add(page).first().click();
  await expect.poll(() => cart(p).length).toBe(1);
  await openCart(page);
  await settled(page, 1);
  const total = await order(page).getByText(/^₹/).last().innerText();
  let sent = 0;
  await page.route("**/bff/cart/items/*", async (r) => {
    sent++;
    await new Promise((go) => setTimeout(go, 400));
    await r.continue();
  });
  const more = order(page).getByRole("button", { name: /^One more/ });
  for (let i = 0; i < 4; i++) await more.click();
  await expect(quantity(page)).toContainText("5"); // at once, and marked as not confirmed
  await expect(quantity(page).locator("[aria-busy=true]")).toHaveCount(1);
  expect(await order(page).getByText(/^₹/).last().innerText()).toBe(total); // no price is worked out here
  await expect(order(page).getByRole("button", { name: "Review order" })).toBeDisabled();
  await settled(page, 5);
  expect([cart(p)[0]!.quantity, sent]).toEqual([5, 2]);
  await expect(order(page).getByRole("button", { name: "Review order" })).toBeEnabled();
});

test("a dish from another restaurant replaces the cart only after a yes", async ({ page }) => {
  const p = await start(page);
  await add(page).first().click();
  await expect.poll(() => cart(p).length).toBe(1);
  const before = cart(p);
  const dialog = await untilAsked(page);
  const kept = cart(p);
  expect(kept[0]!.dish).toBe(before[0]!.dish);
  await dialog.getByRole("button", { name: "Keep my cart" }).click();
  expect(cart(p)).toEqual(kept);
});

test("starting a new cart by saying yes", async ({ page }) => {
  const p = await start(page, { budget: 2000 });
  await tell(page, "one gulab jamun please");
  const [first] = cart(p);
  const elsewhere = one(`select d.id from dishes d join restaurants r on r.id = d.restaurant_id join carts c on c.user_id = '${p.id}' where r.city = 'Bengaluru' and r.is_open and d.veg_type = 'veg' and r.id <> c.restaurant_id limit 1`);
  const refused = await ask(page, p, "POST", "cart/items", { dish_id: elsewhere, quantity: 1 });
  expect([refused.status, refused.body.error.code]).toEqual([409, "CART_HAS_OTHER_RESTAURANT"]);
  expect(cart(p)).toEqual([first]);
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await (await untilAsked(page)).getByRole("button", { name: "Start a new cart" }).click();
  await expect.poll(() => cart(p).some((l) => l.dish === first!.dish)).toBe(false);
  expect(cart(p)).toHaveLength(1);
});

test("Genie changes the same cart the buttons change", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one masala dosa please");
  await tell(page, "make it two");
  expect(cart(p)[0]!.quantity).toBe(2);
  await openOrder(page);
  const back = order(page).getByRole("button", { name: "Edit items" });
  await back.click();
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect(quantity(page)).toContainText("3");
  expect(cart(p)[0]!.quantity).toBe(3);
  if (!wide(page)) await page.keyboard.press("Escape");
  await tell(page, "yes"); // meant for an order that no longer exists
  expect(orders(p)).toBe(0);
});

test("a limit that was said stays strict, and only its own button takes it back", async ({ page }) => {
  const p = await start(page);
  await tell(page, "Something under ₹150");
  const pick = page.getByRole("button", { name: /^Choose option 1/ });
  if (await pick.count()) await turn(page, () => pick.click());
  expect(one(`select max_total from carts where user_id = '${p.id}'`)).toBe("150");
  await openOrder(page);
  await order(page).getByRole("button", { name: "Edit items" }).click();
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect(page.locator(".bg-ink", { hasText: "150" })).toBeVisible(); // the server's refusal, in words
  expect(cart(p)[0]!.quantity).toBe(1);
  await order(page).getByRole("button", { name: "Remove this limit" }).click();
  await expect(order(page).getByText("You set a limit")).toHaveCount(0);
  expect(one(`select max_total is null from carts where user_id = '${p.id}'`)).toBe("t");
});

test("two tabs: a change in one shows in the other, and a yes to the old cart is not given", async ({ page, context }) => {
  test.skip(!wide(page), "tabs beside each other");
  const p = await start(page);
  await tell(page, "one masala dosa please");
  await expect(accept(page)).toBeEnabled();
  const second = await context.newPage();
  await second.goto(`/c/${talk(page)}`);
  await expect(accept(second)).toBeEnabled();
  await order(second).getByRole("button", { name: "Edit items" }).click();
  await order(second).getByRole("button", { name: /^One more/ }).click();
  await expect(quantity(second)).toContainText("2");
  await expect(accept(page)).toHaveCount(0);
  await expect(quantity(page)).toContainText("2");
  await tell(second, "make it three");
  await expect(page.locator("main article")).toHaveCount(2); // the exchange shows in both
  await expect(page.locator("main article").last()).toHaveAttribute("aria-busy", "false");
  expect(cart(p)[0]!.quantity).toBe(3);
  expect(orders(p)).toBe(0);
});

test("a change made on an old copy of the cart is refused and shown", async ({ page }) => {
  test.skip(!wide(page), "one size is enough");
  const p = await start(page);
  await add(page).first().click();
  await expect(quantity(page)).toContainText("1");
  const [line] = cart(p);
  await ask(page, p, "PATCH", `cart/items/${line!.dish}`, { quantity: 5 }); // another device
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect(page.getByText("Your cart was changed somewhere else.")).toBeVisible();
  await expect(quantity(page)).toContainText("5");
  expect(cart(p)[0]!.quantity).toBe(5);
});
