import { expect, test, type Page } from "@playwright/test";

import { accept, order, sound } from "../helpers.ts";
import { cart, control, db, one, orders, start, talk, tell, turn, turns, type } from "./real.ts";

/** One after the other (one worker, see the config): each changes the model or the clock for everybody at this backend. */
test.beforeEach(() => control("/reset"));
test.afterAll(() => control("/reset"));

const articles = (page: Page) => page.locator("main article");
const settled = (page: Page, count: number) =>
  expect(articles(page))
    .toHaveCount(count)
    .then(() => expect(articles(page).last()).toHaveAttribute("aria-busy", "false", { timeout: 25_000 }));

test("the steps arrive while they happen, not all at the end", async ({ page }) => {
  const p = await start(page);
  await control("/model?mode=slow&seconds=6");
  const times = await page.evaluate(async (user) => {
    const headers = { "Content-Type": "application/json", "X-Twiggy-User": user };
    const made = (await (await fetch("/bff/conversations", { method: "POST", headers, body: "{}" })).json()) as { id: string };
    const began = performance.now();
    const answer = await fetch(`/bff/conversations/${made.id}/messages`, { method: "POST", headers, body: JSON.stringify({ client_message_id: "timed-message", text: "one gulab jamun please", in_reply_to: null }) });
    const reader = answer.body!.pipeThrough(new TextDecoderStream()).getReader();
    const seen: [string, number][] = [];
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return seen;
      for (const [, name] of value.matchAll(/^event: (.+)$/gm)) seen.push([name!, Math.round(performance.now() - began)]);
    }
  }, p.id);
  const at = (name: string) => times.find(([n]) => n === name)![1];
  expect(at("message.received")).toBeLessThan(1000);
  expect(at("tool.started")).toBeLessThan(1500);
  expect(at("turn.completed")).toBeGreaterThan(5500);
  expect(times.filter(([, ms]) => ms > 3000 && ms < 5800).length, "a sign of life in the middle").toBeGreaterThan(0);
});

test("a reload in the middle of a reply shows the rest of it, once", async ({ page }) => {
  const p = await start(page);
  await control("/model?mode=slow&seconds=4");
  await type(page, "one gulab jamun please");
  await expect(page).toHaveURL(/\/c\//);
  await expect(page.getByText("Genie is working on it").first()).toBeVisible();
  await page.reload();
  await expect(articles(page)).toHaveCount(1);
  await expect(articles(page).last()).toHaveAttribute("aria-busy", "true");
  await settled(page, 1);
  await expect(accept(page)).toBeEnabled();
  expect([turns(p), cart(p)[0]!.quantity]).toEqual([1, 1]);
});

test("the network goes away in the middle of a reply and comes back", async ({ page, context }) => {
  const p = await start(page);
  await control("/model?mode=slow&seconds=5");
  await type(page, "one gulab jamun please");
  await expect(articles(page).last()).toHaveAttribute("aria-busy", "true");
  await page.waitForTimeout(800);
  await context.setOffline(true);
  await expect(page.getByText(/You are offline/)).toBeVisible();
  await page.waitForTimeout(6000); // the turn ends at the server meanwhile
  expect(one(`select status from conversation_turns where user_id = '${p.id}'`)).toBe("completed");
  await context.setOffline(false);
  await settled(page, 1);
  await expect(page.getByText(/You are offline/)).toHaveCount(0);
  await expect(accept(page)).toBeEnabled();
  expect([turns(p), cart(p)[0]!.quantity]).toEqual([1, 1]);
});

test("a stream that is cut again and again still ends in one whole reply", async ({ page }) => {
  const p = await start(page);
  await control("/model?mode=slow&seconds=3");
  // Every stream is cut in half by the proxy in between; each new one goes on from the last whole event.
  let cuts = 0;
  await page.route("**/bff/conversations/*/{messages,events}*", async (route) => {
    const answer = await route.fetch();
    const text = await answer.text();
    if (cuts++ > 3) return route.fulfill({ response: answer, body: text });
    return route.fulfill({ response: answer, body: text.slice(0, Math.ceil(text.length * 0.6)) });
  });
  await type(page, "one gulab jamun please");
  await settled(page, 1);
  await expect(accept(page)).toBeEnabled();
  expect(cuts).toBeGreaterThan(1);
  expect([turns(p), cart(p)[0]!.quantity]).toEqual([1, 1]);
});

test("a message that got no answer is sent again under the same id, and counts once", async ({ page }) => {
  const p = await start(page);
  const ids: string[] = [];
  await page.route("**/bff/conversations/*/messages", async (route) => {
    ids.push((route.request().postDataJSON() as { client_message_id: string }).client_message_id);
    if (ids.length === 1) {
      await route.fetch(); // it arrived, but its answer is lost
      return route.abort("connectionreset");
    }
    return route.continue();
  });
  await type(page, "one gulab jamun please");
  await settled(page, 1);
  expect(ids.length).toBeGreaterThan(1);
  expect(new Set(ids).size).toBe(1);
  expect([turns(p), cart(p)[0]!.quantity]).toEqual([1, 1]);
});

test("a second message during a reply waits, also from another conversation", async ({ page, context }) => {
  const p = await start(page);
  const second = await context.newPage();
  await second.goto("/");
  await control("/model?mode=slow&seconds=5");
  await type(page, "one gulab jamun please");
  await expect(articles(page).last()).toHaveAttribute("aria-busy", "true");
  await expect(page.getByRole("button", { name: "Send" }).locator("visible=true")).toBeDisabled();
  await expect.poll(() => turns(p)).toBe(1);
  await type(second, "show me desserts");
  await expect(second.getByText("Genie is still answering you in another conversation.")).toBeVisible();
  await expect(second.getByRole("textbox", { name: "Message Genie" }).locator("visible=true")).toHaveValue("show me desserts"); // nothing typed is lost
  expect(turns(p)).toBe(1);
  await settled(page, 1);
  await second.getByRole("textbox", { name: "Message Genie" }).locator("visible=true").press("Enter");
  await settled(second, 1);
  expect(turns(p)).toBe(2);
});

test("two tabs on one conversation: the reply runs in both", async ({ page, context }) => {
  await start(page);
  await tell(page, "one gulab jamun please");
  const second = await context.newPage();
  await second.goto(`/c/${talk(page)}`);
  await settled(second, 1);
  await control("/model?mode=slow&seconds=3");
  await type(page, "show me desserts");
  await expect(articles(second)).toHaveCount(2);
  await expect(articles(second).last()).toHaveAttribute("aria-busy", "true");
  await settled(second, 2);
  await settled(page, 2);
  expect(await articles(second).last().innerText()).toBe(await articles(page).last().innerText());
});

test("without a model Genie says so, keeps the cart and never guesses", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await expect(accept(page)).toBeEnabled();
  await control("/model?mode=down");
  await tell(page, "I want something with egg");
  await expect(articles(page).last()).toContainText(/can't read new requests/i);
  await expect(articles(page).last()).not.toContainText(/language model/i);
  // What it could not read may have been a change, so the order no longer waits for a yes.
  await expect(accept(page)).toHaveCount(0);
  expect([orders(p), cart(p).length]).toEqual([0, 1]);
  await control("/model?mode=ok");
  // Sending it again is one press, and then it is read.
  await turn(page, () => articles(page).last().getByRole("button", { name: "Send it again" }).click());
  await expect(articles(page).last().locator("h2").first()).toContainText("I want something with egg");
  await expect(page.getByRole("button", { name: "Send it again" })).toHaveCount(0);
  expect([orders(p), cart(p).length]).toEqual([0, 1]);
  await turn(page, () => order(page).getByRole("button", { name: "Review order" }).click());
  await expect(accept(page)).toBeEnabled();
});

test("a price that ran out on the screen gets no button, and one that ran out only at the server gets no order", async ({ page }) => {
  test.setTimeout(90_000);
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await expect(accept(page)).toBeEnabled();
  // The server's clock moves past the ten minutes. The screen does not know yet, so its button still works.
  await control("/clock?minutes=11");
  await turn(page, () => accept(page).click());
  expect(orders(p)).toBe(0);
  await expect(articles(page).last()).toContainText(/here's the updated order/);
  const waiting = one(`select count(*) from checkout_previews where user_id = '${p.id}' and used_at is not null`);
  expect(waiting).toBe("0");

  // And on the screen's own clock.
  await page.clock.install();
  await page.reload();
  await page.clock.runFor(1500);
  await settled(page, 2);
  await page.clock.fastForward("25:00");
  await page.clock.runFor(1500);
  await expect(accept(page)).toHaveCount(0);
  await expect(order(page).getByText("This price has run out.")).toBeVisible();
});

test("an order moves on by itself until it is delivered, and can't be cancelled once cooking", async ({ page }) => {
  test.setTimeout(90_000);
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  const h1 = page.getByRole("heading", { level: 1 });
  await expect(h1).toHaveText("Order placed", { timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Cancel order" })).toBeVisible();
  await control("/clock?minutes=1"); // six times as fast here: past the three minutes before the kitchen starts
  await page.getByRole("button", { name: "Cancel order" }).click(); // the screen has not heard yet
  await page.getByRole("group", { name: "Cancel this order?" }).getByRole("button", { name: "Cancel order" }).click();
  await expect(page.getByText("The kitchen has already started, so this order can no longer be cancelled.").first()).toBeVisible();
  await expect(h1).toHaveText(/Cooking|On the way/);
  expect(one(`select cancelled_at is null from orders where user_id = '${p.id}'`)).toBe("t");
  // The page asks when the server said the next step comes. A clock that jumps breaks that promise, so here the page is
  // looked at again; tests/live/past.spec.ts waits for real steps without any help.
  await control("/clock?minutes=30");
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await expect(h1).toHaveText("Delivered", { timeout: 20_000 });
  await expect(page.getByRole("button", { name: "Cancel order" })).toHaveCount(0);
  expect(db(`select 1 from orders where user_id = '${p.id}'`)).toHaveLength(1);
});

test("coming back to an order that was delivered meanwhile shows it, not a page that loads for ever", async ({ page }) => {
  await start(page);
  await tell(page, "one gulab jamun please");
  await accept(page).click();
  const h1 = page.getByRole("heading", { level: 1 });
  await expect(h1).toHaveText("Order placed", { timeout: 15_000 });
  await control("/clock?minutes=60");
  const listed = page.waitForResponse("**/bff/orders?limit=20"); // before the page itself asks about this order
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await listed;
  await expect(h1).toHaveText("Delivered");
  await page.waitForTimeout(500);
  await expect(h1).toHaveText("Delivered");
});

test("the backend is gone for a while: said plainly, nothing lost, back by itself", async ({ page }) => {
  const p = await start(page);
  await page.route("**/bff/**", (r) => r.fulfill({ status: 502, json: { error: { code: "BACKEND_UNREACHABLE", message: "Twiggy can't be reached right now." } } }));
  await type(page, "one gulab jamun please");
  await expect(page.getByText(/Your message is kept, and we are trying again/)).toBeVisible();
  await page.unroute("**/bff/**");
  await settled(page, 1);
  expect([turns(p), cart(p)[0]!.quantity]).toEqual([1, 1]);
});

test("an open request may lean on the weather, says so, and credits the source beside it", async ({ page }) => {
  await start(page);
  await control("/weather?feels=38");
  await tell(page, "surprise me");
  const reply = articles(page).last();
  await expect(reply).toContainText("It feels like 38°C in Bengaluru right now, so I started with a mild dish.");
  await expect(reply.getByRole("link", { name: "Weather data by Open-Meteo.com" })).toHaveAttribute("href", "https://open-meteo.com/");
  await sound(page, "the credit");
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/desktop-7-weather.png` });
  await tell(page, "one gulab jamun please"); // a request with a dish in it is nobody's weather
  await expect(articles(page).last()).toContainText("Added to your cart");
  await expect(articles(page).last().getByRole("link", { name: /Weather data/ })).toHaveCount(0);
});

test("the start page leans on the hour and the weather of the city it delivers to, and is whole without them", async ({ page }) => {
  const row = page.locator("section", { has: page.getByRole("link", { name: "Weather data by Open-Meteo.com" }) });
  await control("/weather?feels=24&rain=2");
  const p = await start(page, { city: "Delhi" });
  await expect(row.getByRole("heading", { level: 2 })).toHaveText(/^Rainy (morning|afternoon|evening|night) in Delhi$/);
  await expect(row).toContainText("Feels like 24°C.");
  await expect(row).toContainText(/(Street food|North Indian food).* first, for the rain\./);
  await sound(page, "a rainy start page");
  await control("/weather?feels=39");
  await page.reload();
  await expect(row.getByRole("heading", { level: 2 })).toHaveText(/^Hot (morning|afternoon|evening|night) in Delhi$/);
  await expect(row).toContainText("Mild dishes first, for the heat.");
  await expect(row).not.toContainText(/sun|clear|refreshing/i);
  await control("/weather?off");
  await page.reload();
  await expect(page.getByRole("heading", { level: 2, name: /^(Breakfast|Lunch|Snack time|Dinner|Late night|Early morning) in Delhi$/ })).toBeVisible();
  await expect(row).toHaveCount(0);
  await expect(page.getByText(/°C|rain|weather/i)).toHaveCount(0);
  expect([turns(p), cart(p).length], "looking at the page starts no turn and fills no cart").toEqual([0, 0]);
});
