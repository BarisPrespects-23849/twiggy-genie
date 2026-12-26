import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, order, visit, watchErrors } from "../helpers.ts";
import { ask, cart, db, newEmail, one, orders, PASSWORD, start, talk, tell, turn } from "./real.ts";

const status = (page: Page) => page.getByRole("heading", { level: 1 });

test("from sign-up to a tracked and cancelled order, each step proven in the database", async ({ page }) => {
  test.setTimeout(90_000);
  const errors = watchErrors(page);
  const email = newEmail();
  await page.goto("/signup");
  await page.getByLabel("Your name").fill("Asha");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByText("Vegetarian", { exact: true }).click();
  await page.getByText("peanut").click();
  await page.getByLabel("Address", { exact: true }).fill("12 Lake Road");
  await page.getByLabel("City").selectOption("Bengaluru");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(status(page)).toContainText("Asha");
  const p = { email, id: one(`select id from users where email = '${email}'`) };

  // Set preferences: a smaller budget, so that the order needs its own approval.
  await visit(page, "Preferences");
  await page.getByRole("button", { name: "₹300" }).click();
  await page.getByRole("button", { name: "Save preferences" }).click();
  await expect(page.getByText("Preferences saved.")).toBeVisible();
  expect(one(`select default_budget from user_profiles where user_id = '${p.id}'`)).toBe("300");

  // Discover: the start page shows dishes from the catalogue that fit the person.
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await expect(page.getByRole("button", { name: /^Add .* to your cart$/ }).first()).toBeVisible();

  // Chat and choose.
  await tell(page, "Something spicy for dinner, within 40 minutes");
  await expect(page.getByRole("button", { name: /^Choose option/ })).toHaveCount(3);
  await turn(page, () => page.getByRole("button", { name: /^Choose option 1/ }).click());
  const [line] = cart(p);
  expect(line!.quantity).toBe(1);
  const [dish] = db(`select veg_type, allergens from dishes where id = '${line!.dish}'`);
  expect(dish![0]).toBe("veg");
  expect(dish![1]).not.toContain("peanut");
  expect(orders(p)).toBe(0);

  // Change the cart with its buttons: the order that was offered is gone.
  await openOrder(page);
  await order(page).getByRole("button", { name: "Edit items" }).click();
  await order(page).getByRole("button", { name: /^One more/ }).click();
  await expect(order(page).getByText(/no longer counts\. Nothing was ordered\./)).toBeVisible();
  expect(cart(p)).toEqual([{ dish: line!.dish, quantity: 2 }]);

  // Preview, confirm, approve. The first yes places nothing.
  await turn(page, () => order(page).getByRole("button", { name: "Review order" }).click());
  await openOrder(page);
  await expect(accept(page)).toHaveText("Confirm these items");
  await expect(accept(page)).toBeEnabled();
  await turn(page, () => accept(page).click());
  expect(orders(p)).toBe(0);
  await openOrder(page);
  await expect(accept(page)).toHaveText("Approve and place order");
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(status(page)).toHaveText("Order placed", { timeout: 15_000 });
  const [placed] = db(`select id, total, approvals::text, delivery_line1, item_count from orders where user_id = '${p.id}'`);
  expect(orders(p)).toBe(1);
  await expect(page).toHaveURL(new RegExp(`/orders/${placed![0]}$`));
  expect(placed![2]).toContain("OVER_BUDGET");
  expect([placed![3], placed![4]]).toEqual(["12 Lake Road", "2"]);
  await expect(page.getByText(`₹${Number(placed![1]).toLocaleString("en-IN")}`).first()).toBeVisible();
  expect(cart(p)).toEqual([]);

  // Track, then cancel while the kitchen has not started.
  await expect(status(page)).toHaveText("Accepted", { timeout: 20_000 });
  await page.getByRole("button", { name: "Cancel order" }).click();
  await page.getByRole("group", { name: "Cancel this order?" }).getByRole("button", { name: "Cancel order" }).click();
  await expect(status(page)).toHaveText("Cancelled");
  expect(one(`select cancelled_at is not null from orders where id = '${placed![0]}'`)).toBe("t");

  await visit(page, "Orders");
  await expect(page.locator("main li")).toHaveCount(1);
  await expect(page.locator("main li")).toContainText("Cancelled");
  expect(errors).toEqual([]);
});

test("a conversation comes back after a reload with its order still waiting", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  const before = await page.locator("main article").allInnerTexts();
  await page.reload();
  await expect(page.locator("main article")).toHaveCount(1);
  expect(await page.locator("main article").allInnerTexts()).toEqual(before);
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(status(page)).toHaveText("Order placed", { timeout: 15_000 });
  expect(orders(p)).toBe(1);

  // Opening the old conversation again shows it. It does not lead away to the order.
  await page.goBack();
  await expect(page.locator("main article")).toHaveCount(2);
  await page.reload();
  await expect(page.getByRole("region", { name: /^Order from/ })).toBeVisible();
  await page.waitForTimeout(800);
  await expect(page).toHaveURL(/\/c\//);
});

test("the list of conversations: titles, opening, deleting", async ({ page }) => {
  test.skip(page.viewportSize()!.width < 1024, "the list is in the drawer");
  const p = await start(page);
  await tell(page, "show me desserts");
  const first = talk(page);
  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").first().click();
  await expect(status(page)).toContainText("Asha");
  await tell(page, "one masala dosa please");
  await page.getByRole("button", { name: "Desserts", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(first));
  await expect(page.locator("main article h2")).toContainText("show me desserts");
  await page.getByRole("button", { name: "Delete One masala dosa" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("button", { name: "One masala dosa", exact: true })).toHaveCount(0);
  await expect.poll(() => one(`select count(*) from conversations where user_id = '${p.id}'`)).toBe("1");
});

test("diet and allergens hold everywhere: rows, options, direct requests", async ({ page }) => {
  const p = await start(page, { diet: "veg", allergens: ["dairy"] });
  await expect(page.getByRole("button", { name: /^Add .* to your cart$/ }).nth(4)).toBeVisible();
  const names = await page.getByRole("button", { name: /^Add .* to your cart$/ }).evaluateAll((all) => all.map((b) => b.closest("li")!.innerText));
  expect(names.length).toBeGreaterThan(3);
  expect(names.join()).not.toMatch(/dairy/i);
  await tell(page, "The best rated dish under ₹250");
  for (const text of await page.locator("main ol li").allInnerTexts()) expect(text).not.toMatch(/Contains.*dairy/i);
  // Around the screen, straight at the server.
  const answers = [await ask(page, p, "POST", "cart/items", { dish_id: "D0002", quantity: 1 })];
  const dairy = one("select d.id from dishes d join restaurants r on r.id = d.restaurant_id where r.city = 'Bengaluru' and r.is_open and d.veg_type = 'veg' and 'dairy' = any(d.allergens) limit 1");
  answers.push(await ask(page, p, "POST", "cart/items", { dish_id: dairy, quantity: 1 }));
  expect(answers.map((a) => [a.status, a.body.error.code])).toEqual([[422, "DIET_CONFLICT"], [422, "ALLERGEN_CONFLICT"]]);
  expect(cart(p)).toEqual([]);
});

test("egg: refused to a vegetarian and to an allergy, given to who eats it", async ({ page, browser }) => {
  const veg = await start(page, { diet: "veg" });
  await tell(page, "one egg fried rice please");
  expect(cart(veg)).toEqual([]);

  const second = await (await browser.newContext({ viewport: page.viewportSize() })).newPage();
  const allergic = await start(second, { diet: "nonveg", allergens: ["egg"] });
  await tell(second, "one egg fried rice please");
  expect(cart(allergic)).toEqual([]);

  const third = await (await browser.newContext({ viewport: page.viewportSize() })).newPage();
  const eats = await start(third, { diet: "eggetarian" });
  await tell(third, "one egg fried rice please");
  const pick = third.getByRole("button", { name: /^Choose option 1/ });
  if (await pick.count()) await turn(third, () => pick.click());
  const lines = cart(eats);
  expect(lines).toHaveLength(1);
  expect(one(`select veg_type from dishes where id = '${lines[0]!.dish}'`)).toBe("egg");
});

test("no match is said honestly, with what is possible instead", async ({ page }) => {
  const p = await start(page);
  await tell(page, "Chinese food, I am allergic to soy");
  expect(cart(p)).toEqual([]);
  await expect(page.locator("main article").last()).toContainText(/soy/i);
  await tell(page, "a pizza please");
  await expect(page.getByRole("heading", { name: "Instead, you could have" })).toBeVisible();
  expect(cart(p)).toEqual([]);
  await tell(page, "colourless green ideas");
  await expect(page.locator("main article").last()).toContainText(/can't read new requests/i); // the model did not read it, and Genie says so
});
