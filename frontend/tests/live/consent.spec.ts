import { expect, test } from "@playwright/test";

import { accept, openOrder, order, wide } from "../helpers.ts";
import { ask, cart, db, one, orders, start, talk, tell, turn, turns } from "./real.ts";

test("maybe is no yes; the order still waits and takes a clear one", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await tell(page, "maybe");
  expect(orders(p)).toBe(0);
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed", { timeout: 15_000 });
  expect(orders(p)).toBe(1);
});

test("no is no", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await openOrder(page);
  await turn(page, () => order(page).getByRole("button", { name: "Not now", exact: true }).click());
  await expect(accept(page)).toHaveCount(0);
  expect([orders(p), cart(p).length]).toEqual([0, 1]);
});

test("a double click is one yes and one order", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).dblclick();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed", { timeout: 15_000 });
  expect([orders(p), turns(p)]).toEqual([1, 2]);
});

test("two tabs that both say yes make one order", async ({ page, context }) => {
  test.skip(!wide(page), "tabs beside each other");
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  const second = await context.newPage();
  await second.goto(`/c/${talk(page)}`);
  await expect(accept(page)).toBeEnabled();
  await expect(accept(second)).toBeEnabled();
  await Promise.all([accept(page).click(), accept(second).click()]);
  await expect.poll(() => orders(p)).toBe(1);
  await page.waitForTimeout(1500);
  expect(orders(p)).toBe(1);
  await expect(accept(second)).toHaveCount(0);
});

test("above ₹2,000 and above the budget: two amounts, two approvals, each its own", async ({ page }) => {
  const p = await start(page, { budget: 500 });
  await tell(page, "12 masala dosa please");
  await openOrder(page);
  await expect(accept(page)).toHaveText("Confirm these items");
  const prompts: string[] = [];
  for (const label of ["Confirm these items", "Approve and continue"]) {
    await openOrder(page);
    await expect(accept(page)).toHaveText(label);
    await expect(accept(page)).toBeEnabled();
    await turn(page, () => accept(page).click());
    expect(orders(p)).toBe(0);
    prompts.push(one(`select awaiting_reply_to from conversations where user_id = '${p.id}'`));
  }
  expect(new Set(prompts).size).toBe(2);
  await openOrder(page);
  await expect(accept(page)).toHaveText("Approve and place order");
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed", { timeout: 15_000 });
  const [row] = db(`select total > 2000, (select count(*) from jsonb_object_keys(approvals::jsonb)) from orders where user_id = '${p.id}'`);
  expect(row).toEqual(["t", "2"]);
});

test("a yes for another question, or for none, places nothing", async ({ page }) => {
  test.skip(!wide(page), "one size is enough");
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  const id = talk(page);
  for (const [n, in_reply_to] of [["a", null], ["b", "q_00000000"]] as const)
    await page.evaluate(
      async ({ id, user, n, in_reply_to }) => {
        const answer = await fetch(`/bff/conversations/${id}/messages`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Twiggy-User": user },
          body: JSON.stringify({ client_message_id: `stale-answer-${n}`, text: "yes", in_reply_to }),
        });
        await answer.text();
      },
      { id, user: p.id, n, in_reply_to },
    );
  expect(orders(p)).toBe(0);
});

test("the same message sent twice is one turn", async ({ page }) => {
  test.skip(!wide(page), "one size is enough");
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  const id = talk(page);
  const prompt = one(`select awaiting_reply_to from conversations where id = '${id}'`);
  const answers = await page.evaluate(
    async ({ id, user, prompt }) => {
      const send = async () => {
        const answer = await fetch(`/bff/conversations/${id}/messages`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Twiggy-User": user },
          body: JSON.stringify({ client_message_id: "the-one-and-only", text: "yes", in_reply_to: prompt }),
        });
        return answer.text();
      };
      return [await send(), await send()];
    },
    { id, user: p.id, prompt },
  );
  expect(answers[0]).toContain("order.placed");
  expect(answers[1]).toContain("stream.replay");
  expect([orders(p), turns(p)]).toEqual([1, 2]);
});

test("a changed address withdraws the order that waits", async ({ page }) => {
  test.skip(!wide(page), "one size is enough");
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await expect(accept(page)).toBeEnabled();
  await page.getByRole("button", { name: "Preferences", exact: true }).click();
  await page.getByRole("button", { name: "Add an address" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Work");
  await dialog.getByLabel("Address", { exact: true }).fill("9 Office Lane");
  await dialog.getByLabel("City").selectOption("Bengaluru");
  await dialog.getByRole("button", { name: "Deliver here from now on" }).click();
  await expect(page.getByText("Your orders now go to the new address.")).toBeVisible();
  await page.goBack();
  await expect(page.locator("main article")).toHaveCount(1);
  await expect(accept(page)).toHaveCount(0);
  await turn(page, () => order(page).getByRole("button", { name: "Review order" }).click());
  await expect(order(page).getByText(/9 Office Lane/)).toBeVisible();
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order placed", { timeout: 15_000 });
  expect(one(`select delivery_line1 from orders where user_id = '${p.id}'`)).toBe("9 Office Lane");
  expect((await ask(page, p, "GET", "orders")).body.orders).toHaveLength(1);
});
