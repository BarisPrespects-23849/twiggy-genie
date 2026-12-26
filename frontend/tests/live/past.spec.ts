import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, order, sound, visit, watchErrors, wide } from "../helpers.ts";
import { ask, cart, db, earlier, join, one, orders, start, talk, tell, turn, type Person } from "./real.ts";

/** What a person ordered before, on the start page and in the chat, and an order that moves on while they do something else. */

const DAY = 86_400;
const mine = (page: Page) => page.getByRole("list", { name: "From your orders" });
const card = (page: Page, title: string) => mine(page).getByRole("listitem").filter({ has: page.getByRole("heading", { name: title, exact: true }) });
const last = (page: Page) => page.locator("main article").last();
/** One real order, through the chat, as anybody makes it. */
async function buy(page: Page, text: string) {
  await tell(page, text);
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page).toHaveURL(/\/orders\//);
}
/** The real order moves back in time by leaving copies of it; the original is cancelled, so it counts for nothing. */
async function history(page: Page, p: Person, days: number[]) {
  const id = one(`select id from orders where user_id = '${p.id}' order by placed_at desc limit 1`);
  await ask(page, p, "POST", `orders/${id}/cancel`);
  const made = days.map((d) => earlier(p, d * DAY, { from: id }));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  return made;
}

test("a new person sees nothing about earlier orders, and nobody asks for them", async ({ page }) => {
  const asked: string[] = [];
  page.on("request", (r) => asked.push(r.url()));
  await start(page);
  await expect(page.getByRole("heading", { name: /^Top rated under/ })).toBeVisible();
  await expect(mine(page)).toHaveCount(0);
  await expect(page.getByText(/your last|usually|haven't (had|tried)/i)).toHaveCount(0);
  expect(asked.filter((u) => u.includes("for-you"))).toEqual([]);
});

test("one earlier order can be repeated, is not called a usual, and is placed only after the same yes", async ({ page }) => {
  const errors = watchErrors(page);
  const p = await start(page, { budget: 1500 });
  await buy(page, "two idli sambar please");
  await history(page, p, [1]);
  await expect(card(page, "Order again")).toContainText(/2 × Idli Sambar/);
  await expect(card(page, "Order again")).toContainText("Ordered yesterday");
  await expect(card(page, "Your usual")).toHaveCount(0);
  await sound(page, "start page with a last order");
  const before = db(`select dish_id, quantity from order_items i join orders o on o.id = i.order_id where o.user_id = '${p.id}' limit 1`)[0]!;
  await turn(page, () => card(page, "Order again").getByRole("button", { name: "Order it again" }).click());
  expect(cart(p)).toEqual([{ dish: before[0], quantity: 2 }]);
  expect(orders(p), "nothing is ordered by the press").toBe(2);
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page).toHaveURL(/\/orders\//);
  expect(orders(p)).toBe(3);
  expect(errors).toEqual([]);
});

test("three of the same are a usual, with the count; the row below follows the orders; nothing of it reaches another account", async ({ page }) => {
  const p = await start(page);
  await buy(page, "one idli sambar please");
  await history(page, p, [2, 5, 9]);
  await expect(card(page, "Your usual")).toContainText("3 of your last 3 delivered orders");
  await expect(card(page, "Order again")).toHaveCount(0); // it is the same one
  const kind = one(`select r.cuisine from orders o join restaurants r on r.id = o.restaurant_id where o.user_id = '${p.id}' limit 1`);
  await expect(page.getByRole("heading", { name: `More ${kind} to try` })).toBeVisible();
  await expect(page.getByText(new RegExp(`3 of your last 3 delivered orders were ${kind}`))).toBeVisible();
  await expect(page.getByRole("button", { name: "Something I haven't tried yet" })).toBeVisible();
  await sound(page, "start page with a usual");
  // The dishes offered are of that kind, and none is the one they always have.
  const row = page.locator("section").filter({ has: page.getByRole("heading", { name: `More ${kind} to try` }) });
  const names = await row.getByRole("heading", { level: 3 }).allTextContents();
  expect(names.length).toBeGreaterThan(1);
  expect(names.filter((n) => n.startsWith("Idli Sambar"))).toEqual([]);

  // Asking what it is adds nothing; the answer has a button that does.
  await tell(page, "What do I normally order?");
  await expect(last(page)).toContainText("3 of your last 3 delivered orders");
  expect(cart(p)).toEqual([]);
  await turn(page, () => last(page).getByRole("button", { name: "Add to cart" }).click());
  expect(cart(p)).toHaveLength(1);
  expect(orders(p)).toBe(4);

  // Somebody else at the same browser, without a log-out in between.
  const other = await join(page, { name: "Ravi" });
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Ravi");
  await expect(mine(page)).toHaveCount(0);
  expect((await ask(page, other, "GET", "me/for-you")).body).toEqual({ delivered: 0, usual: null, last: null, ideas: null });
  expect((await page.request.get("/")).headers()["cache-control"]).toMatch(/no-store/);
});

test("a dish that an allergy now forbids is not offered again, and the reason is there", async ({ page }) => {
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  await history(page, p, [1, 3, 4]);
  await expect(card(page, "Your usual").getByRole("button", { name: "Order my usual" })).toBeVisible();
  await ask(page, p, "PATCH", "me/profile", { allergens: ["dairy"] });
  await page.reload();
  await expect(card(page, "Your usual")).toContainText(/dairy/i);
  await expect(page.getByRole("button", { name: "Order my usual" })).toHaveCount(0);
  await tell(page, "Order my usual");
  expect([cart(p).length, orders(p)]).toEqual([0, 4]);
  await expect(last(page)).toContainText(/dairy/i);
});

test("a cart with something else in it is asked about before a usual takes its place", async ({ page }) => {
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  await history(page, p, [1, 3, 4]);
  await tell(page, "one paneer butter masala please");
  const before = cart(p);
  await tell(page, "mera usual order kar do");
  expect(cart(p)).toEqual(before);
  await expect(last(page).getByRole("button", { name: "Keep my cart" })).toBeVisible();
  await turn(page, () => last(page).getByRole("button", { name: "Replace my cart" }).click());
  expect(cart(p)).not.toEqual(before);
  expect(orders(p)).toBe(4);
});

test("a delivered order is one press from being ordered again, in a conversation of its own", async ({ page }) => {
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  const [newest, older] = await history(page, p, [1, 3]);
  await page.goto(`/orders/${older}`);
  await expect(page.getByRole("button", { name: "Order something else" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Order it again" })).toHaveCount(0); // "my last order" would be another one
  await visit(page, "Orders");
  await page.locator(`main li button`).nth(1).click();
  await expect(page).toHaveURL(new RegExp(newest!));
  const chats = Number(one(`select count(*) from conversations where user_id = '${p.id}'`));
  await turn(page, () => page.getByRole("button", { name: "Order it again" }).click());
  expect(talk(page)).not.toBe("");
  expect(Number(one(`select count(*) from conversations where user_id = '${p.id}'`))).toBe(chats + 1);
  expect([cart(p).length, orders(p)]).toEqual([1, 3]);
});

test("an order moves on in the bar, in the chat and in a message, without a page that jumps; then nothing is asked any more", async ({ page }) => {
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  const source = one(`select id from orders where user_id = '${p.id}'`);
  await ask(page, p, "POST", `orders/${source}/cancel`);
  const id = earlier(p, 10, { from: source, steps: [1, 2, 16, 22] }); // cooking now; on its way in 6 s, delivered in 12
  const asked: string[] = [];
  page.on("request", (r) => /\/bff\/orders/.test(r.url()) && asked.push(r.url().replace(/.*\/bff\//, "")));
  await page.goto("/");
  const pill = page.locator("header").getByRole("button", { name: /around|orders/ });
  await expect(pill).toContainText("Cooking");
  const here = page.url();
  const news = page.getByRole("status").filter({ hasText: "Your food has left" });
  await expect(news).toBeVisible({ timeout: 15_000 });
  await expect(pill).toContainText("On the way");
  await expect(page.getByRole("status").filter({ hasText: "is delivered. Enjoy your meal." })).toBeVisible({ timeout: 15_000 });
  await expect(pill).toHaveCount(0);
  expect(page.url()).toBe(here);
  const own = () => asked.filter((a) => a === `orders/${id}`).length;
  expect(own(), "one for the first look and one for each step").toBeLessThanOrEqual(4);
  const all = asked.length;
  await page.waitForTimeout(4000);
  expect(asked.length).toBe(all);
  // The message leads to the order, and only a press does.
  await page.getByRole("button", { name: "View order" }).click();
  await expect(page).toHaveURL(new RegExp(id));
  await expect(page.getByRole("heading", { level: 1, name: "Delivered" })).toBeVisible();
});

test("while the person goes on talking, the steps stand between the messages, and a reload shows the same", async ({ page }) => {
  await start(page);
  await buy(page, "one gulab jamun please"); // accepted after 10 s here, cooked from 20
  await page.getByRole("button", { name: "Back to the conversation" }).click();
  await expect(page.locator("main article")).toHaveCount(2);
  await tell(page, "thanks");
  const lines = page.getByRole("list", { name: /^Your order from/ });
  await expect(lines.getByText(/accepted, /)).toBeVisible({ timeout: 20_000 });
  await expect(lines.getByText(/cooking, /)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("status").filter({ hasText: "is cooking your food." })).toHaveClass("sr-only"); // read out, not shown twice
  const shown = await lines.getByRole("listitem").allTextContents();
  expect(shown).toHaveLength(2);
  await expect(lines.getByRole("button", { name: "Follow order" })).toHaveCount(1);
  await sound(page, "conversation with an order on its way");
  await page.reload();
  await expect(lines.getByRole("listitem")).toHaveText(shown);
  await lines.getByRole("button", { name: "Follow order" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Cooking" })).toBeVisible();
});

test("two tabs: a step is told once; two orders on their way have one button; a log-out ends it all", async ({ page, context }) => {
  test.skip(!wide(page), "the tabs share a browser either way");
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  const source = one(`select id from orders where user_id = '${p.id}'`);
  await ask(page, p, "POST", `orders/${source}/cancel`);
  earlier(p, 10, { from: source, steps: [1, 2, 18, 600] });
  earlier(p, 10, { from: source, steps: [1, 2, 700, 900] });
  await page.goto("/");
  const pill = page.locator("header").getByRole("button", { name: /2 orders, first around/ });
  await expect(pill).toBeVisible();
  const other = await context.newPage();
  await other.goto("/");
  await expect(other.locator("header").getByRole("button", { name: /2 orders/ })).toBeVisible();
  const told = (at: Page) => at.getByRole("status").filter({ hasText: "Your food has left" });
  await expect.poll(async () => (await told(page).count()) + (await told(other).count()), { timeout: 15_000 }).toBe(1);
  await page.waitForTimeout(1500);
  expect((await told(page).count()) + (await told(other).count())).toBe(1);
  await pill.click();
  await expect(page.getByRole("heading", { level: 1, name: "Orders" })).toBeVisible();
  await expect(page.locator("main li").filter({ hasText: /On the way|Cooking/ })).toHaveCount(2);
  await expect.poll(() => page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("told ")).length)).toBe(1);
  await page.getByRole("button", { name: /^Account of/ }).locator("visible=true").click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(other).toHaveURL(/\/login/);
  expect(await page.evaluate(() => [...Object.keys(localStorage), ...Object.keys(sessionStorage)])).toEqual([]);
  const asked: string[] = [];
  for (const at of [page, other]) at.on("request", (r) => r.url().includes("/bff/") && asked.push(r.url()));
  await page.waitForTimeout(3000);
  expect(asked).toEqual([]);
});

test("the network goes away while an order is on its way: afterwards the true step is there", async ({ page, context }) => {
  const p = await start(page);
  await buy(page, "one gulab jamun please");
  const source = one(`select id from orders where user_id = '${p.id}'`);
  await ask(page, p, "POST", `orders/${source}/cancel`);
  earlier(p, 10, { from: source, steps: [1, 2, 14, 17] });
  await page.goto("/");
  await expect(page.locator("header").getByRole("button", { name: /around/ })).toBeVisible();
  await context.setOffline(true);
  await page.waitForTimeout(8000);
  await expect(page.getByText(/is delivered/)).toHaveCount(0); // nothing is guessed
  await context.setOffline(false);
  await expect(page.getByRole("status").filter({ hasText: "is delivered" })).toBeVisible({ timeout: 10_000 });
  await expect(order(page)).toHaveCount(0);
});
