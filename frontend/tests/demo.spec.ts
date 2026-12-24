import { expect, test, type Page } from "@playwright/test";

import { accept, bar, only, openOrder, order, say, sound, visit, watchErrors, wide } from "./helpers.ts";

/** The interactive demo: nothing here uses an address of a prepared screen or a developer control. */
const NOT_ORDERED = /order placed|has been placed|is on its way/i;
const text = (page: Page) => page.locator("main").innerText();

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date("2026-12-23T14:05:00Z") }); // 7:35 pm in India: the examples follow the time of day
  await page.goto("/prototype");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Ananya");
});

test("a whole order, from hungry to on its way, without a developer control", async ({ page }) => {
  test.setTimeout(90_000);
  const errors = watchErrors(page);
  await sound(page, "welcome");
  await page.getByRole("button", { name: "Something spicy for dinner, within 40 minutes" }).click();
  await expect(page.getByRole("button", { name: /^Choose option/ })).toHaveCount(3);
  await sound(page, "options");
  await page.getByRole("button", { name: /^Choose option 1/ }).click();

  await openOrder(page);
  await expect(accept(page)).toHaveText("Place order");
  await sound(page, "review");
  await order(page).getByRole("button", { name: "Edit items" }).click();
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect(order(page).getByText(/no longer counts\. Nothing was ordered\./)).toBeVisible();
  await expect(accept(page)).toHaveCount(0);
  await sound(page, "cart");
  await order(page).getByRole("button", { name: "Review order" }).click();

  // Above the usual budget: the first yes places nothing, and no word on the page says it did.
  await expect(accept(page)).toHaveText("Confirm these items");
  await expect(accept(page)).toBeEnabled();
  // The words in between are up for less than half a second. So the clock stands still, and goes on in small steps.
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);
  await accept(page).click();
  const checking = page.locator("article").getByText("Checking your yes"); // not "Placing your order"
  for (let i = 0; i < 60 && !(await checking.isVisible()); i++) await page.clock.runFor(50);
  await expect(checking).toBeVisible();
  await page.clock.resume();
  await expect(accept(page)).toHaveText("Approve and place order");
  expect(await text(page)).not.toMatch(NOT_ORDERED);
  await expect(order(page).getByText("Step 2 of 2")).toBeVisible();
  await sound(page, "approval");
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();

  const status = page.getByRole("region", { name: "Order status" });
  await expect(status).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed");
  await sound(page, "order");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Accepted", { timeout: 15_000 });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Cooking", { timeout: 25_000 });
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0); // too late, so it is not offered

  await page.getByRole("button", { name: "Back to the conversation" }).click();
  await expect(page.getByRole("region", { name: "Conversation" })).toBeVisible();
  await expect(page.getByRole("region", { name: /^Order from/ })).toContainText("Cooking");
  await visit(page, "Orders");
  await expect(page.locator("main li")).toHaveCount(3);
  await sound(page, "orders");
  expect(errors).toEqual([]);
});

test("a dish from the start page: details, cart, another restaurant only after a yes", async ({ page }) => {
  only(page, "1440x789", "768x1024", "390x844");
  const add = page.getByRole("button", { name: /^Add .* to your cart$/ });
  const names = await add.evaluateAll((all) => all.map((b) => b.getAttribute("aria-label")!));
  await add.first().click();
  if (!wide(page)) await page.locator("main button:visible").filter({ hasText: "₹" }).filter({ hasText: /View cart|Cart/ }).or(page.getByRole("button", { name: /^Cart/ })).locator("visible=true").first().click();
  await expect(order(page).getByRole("heading", { name: "Your cart" }).or(page.getByRole("dialog", { name: "Your cart" })).first()).toBeVisible();
  const first = await order(page).getByRole("group", { name: /^Quantity of/ }).getAttribute("aria-label");
  if (!wide(page)) await page.keyboard.press("Escape");
  await add.nth(1).click(); // from another restaurant
  const ask = page.getByRole("dialog");
  await expect(ask).toBeVisible();
  await sound(page, `switch the cart (${names[1]})`);
  await page.keyboard.press("Escape");
  await openCartAgain(page);
  await expect(order(page).getByRole("group", { name: /^Quantity of/ })).toHaveCount(1);
  expect(await order(page).getByRole("group", { name: /^Quantity of/ }).getAttribute("aria-label")).toBe(first);
});
async function openCartAgain(page: Page) {
  if (wide(page)) return;
  await page.getByRole("button", { name: /^(Cart|View cart)/ }).locator("visible=true").first().click();
}

test("cancelling takes two steps, can be taken back, and shows only what happened", async ({ page }) => {
  only(page, "1440x789", "390x844");
  await say(page, "one masala dosa please");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await page.getByRole("button", { name: "Cancel order" }).click();
  const ask = page.getByRole("group", { name: "Cancel this order?" });
  await ask.getByRole("button", { name: /^Keep/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).not.toHaveText("Cancelled");
  await page.getByRole("button", { name: "Cancel order" }).click();
  await ask.getByRole("button", { name: /^(Yes, c|C)ancel/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Cancelled");
  const steps = page.getByRole("region", { name: "Order status" }).getByRole("listitem");
  const told = await steps.allInnerTexts();
  expect(told.at(-1)).toMatch(/^Cancelled/);
  expect(told.join()).not.toMatch(/Cooking|On the way|Delivered/);
  await sound(page, "cancelled");
});

test("a safe refusal, a reaction nobody can name, and what the demo does not know", async ({ page }) => {
  only(page, "1440x789", "390x844");
  await say(page, "veg hakka noodles, no soy please");
  await expect(page.getByRole("heading", { name: "Instead, you could have" })).toBeVisible();
  await say(page, "My throat closed up last time I ate out. One masala dosa please");
  await expect(page.getByRole("button", { name: "Add it anyway" })).toBeVisible();
  expect(await text(page)).toContain("I can't check Masala Dosa");
  await page.getByRole("button", { name: "Leave it out" }).click();
  await expect(page.getByRole("button", { name: "Add it anyway" })).toHaveCount(0);
  await expect(bar(page)).toHaveCount(0); // no cart
  await expect(order(page)).toHaveCount(0);
});

test("preferences are saved, and every later search keeps to them", async ({ page }) => {
  only(page, "1440x789", "768x1024", "390x844");
  await visit(page, "Preferences");
  await sound(page, "preferences");
  const save = page.getByRole("button", { name: "Save preferences" });
  await expect(save).toBeDisabled();
  await page.getByText("dairy", { exact: true }).click();
  await save.click();
  await expect(page.getByText("Preferences saved.")).toBeVisible();
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await say(page, "Something spicy for dinner");
  await expect(page.getByRole("button", { name: /^Choose option 1/ })).toBeVisible();
  await expect(page.locator("main ol").getByText(/Contains.*dairy/)).toHaveCount(0);
});

test("history: an order that waited still needs its own yes, and a new conversation starts empty", async ({ page }) => {
  only(page, "1440x789", "390x844");
  await say(page, "one masala dosa please");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  if (!wide(page)) await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Ananya");
  if (!wide(page)) await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("button", { name: /^one masala dosa please/i }).locator("visible=true").click();
  await openOrder(page);
  await expect(accept(page)).toHaveText("Place order");
});

test("every button on the start page and in the menus does something", async ({ page }) => {
  only(page, "1440x789");
  await page.getByRole("button", { name: /^Account of/ }).click();
  await expect(page.getByRole("menuitem", { name: /Log out/ })).toBeDisabled();
  await expect(page.getByRole("menuitem")).toHaveCount(4);
  await page.keyboard.press("Escape");
  const all = page.locator("main button:visible");
  const count = await all.count();
  for (let i = 0; i < count; i++) {
    const button = all.nth(i);
    const name = (await button.getAttribute("aria-label")) ?? (await button.innerText());
    if (await button.isDisabled()) continue;
    const before = await page.locator("body").innerHTML();
    await button.click();
    await expect.poll(async () => (await page.locator("body").innerHTML()) !== before, { message: `"${name}" does nothing` }).toBe(true);
    await page.goto("/prototype");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Ananya");
  }
});
