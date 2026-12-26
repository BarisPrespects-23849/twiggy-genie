import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, visit, wide } from "../helpers.ts";
import { ask, earlier, join, one, start, tell, type Person } from "./real.ts";

/** Orders that move on by themselves: pushed by the backend, through our own server, into the page and the chat. */

const EVENTS = /\/bff\/orders\/events$/;
async function buy(page: Page) {
  await tell(page, "one gulab jamun please");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page).toHaveURL(/\/orders\//);
}
/** An order that is being cooked, placed ten seconds ago. The one it was copied from is cancelled. */
async function cooking(page: Page, p: Person, steps: [number, number, number, number]) {
  await buy(page);
  const source = one(`select id from orders where user_id = '${p.id}'`);
  await ask(page, p, "POST", `orders/${source}/cancel`);
  return earlier(p, 10, { from: source, steps });
}
const requests = (page: Page) => {
  const asked: string[] = [];
  page.on("request", (r) => /\/bff\/orders/.test(r.url()) && asked.push(r.url().replace(/.*\/bff\//, "")));
  return asked;
};
const news = (page: Page, text: string) => page.getByRole("status").filter({ hasText: text });

test("the steps come into the chat through one stream, and nobody asks about the order", async ({ page }) => {
  await start(page);
  await buy(page); // accepted after 10 s here, cooked from 20
  await page.getByRole("button", { name: "Back to the conversation" }).click();
  await expect(page.locator("main article")).toHaveCount(2);
  await tell(page, "thanks");
  const lines = page.getByRole("list", { name: /^Your order from/ });
  const streams = page.waitForRequest(EVENTS);
  await page.reload();
  await streams;
  const about = (all: string[]) => all.filter((a) => /[0-9a-f]{8}-/.test(a));
  const asked = requests(page); // from here on
  await expect(lines.getByText(/accepted, /)).toBeVisible({ timeout: 20_000 });
  // Opening a conversation reads its order once, unless the stream is quicker. After that nobody asks, for any step.
  const opening = about(asked).length;
  expect(opening).toBeLessThanOrEqual(1);
  await expect(lines.getByText(/cooking, /)).toBeVisible({ timeout: 20_000 });
  await expect(news(page, "is cooking your food.")).toHaveClass("sr-only"); // read out once, not shown twice
  expect(about(asked).slice(opening)).toEqual([]);
});

test("a cancellation on another device is here at once", async ({ page, browser }) => {
  const p = await start(page);
  await buy(page);
  const h1 = page.getByRole("heading", { level: 1 });
  await expect(h1).toHaveText(/Order placed|Accepted/);
  const elsewhere = await browser.newContext({ storageState: await page.context().storageState() });
  const other = await elsewhere.newPage();
  await other.goto("/");
  const asked = requests(page);
  const id = one(`select id from orders where user_id = '${p.id}'`);
  expect((await ask(other, p, "POST", `orders/${id}/cancel`)).status).toBe(200);
  await expect(h1).toHaveText("Cancelled", { timeout: 3000 }); // asking would take up to half a minute
  expect(asked.filter((a) => a === `orders/${id}`)).toEqual([]);
  await elsewhere.close();
});

test("without a stream the steps still come, by asking when each is due", async ({ page }) => {
  const p = await start(page);
  await page.route(EVENTS, (r) => r.abort());
  const id = await cooking(page, p, [1, 2, 18, 24]);
  const asked = requests(page);
  await page.goto("/");
  await expect(news(page, "Your food has left")).toBeVisible({ timeout: 20_000 });
  await expect(news(page, "is delivered. Enjoy your meal.")).toBeVisible({ timeout: 15_000 });
  expect(asked.filter((a) => a === `orders/${id}`).length).toBeGreaterThan(1);
});

test("a connection that was lost for a while is taken up again, and no step is told twice", async ({ page, context }) => {
  const p = await start(page);
  await cooking(page, p, [1, 2, 20, 27]);
  const said: string[] = [];
  await page.exposeFunction("heard", (text: string) => said.push(text));
  await page.addInitScript(() => {
    // Every time such a message appears, also if the same one appears again later.
    let before = "";
    new MutationObserver(() => {
      const now = [...document.querySelectorAll("[role=status]")].map((e) => e.textContent ?? "").find((t) => /Your food has left|is delivered/.test(t)) ?? "";
      if (now && now !== before) void (window as unknown as { heard: (t: string) => void }).heard(now);
      before = now;
    }).observe(document, { subtree: true, childList: true, characterData: true });
  });
  const connected = page.waitForRequest(EVENTS);
  await page.goto("/");
  await connected;
  await context.setOffline(true);
  await page.waitForTimeout(3000);
  const again = page.waitForRequest(EVENTS);
  await context.setOffline(false);
  await again;
  await expect(news(page, "is delivered. Enjoy your meal.")).toBeVisible({ timeout: 30_000 });
  expect(said.filter((t) => t.includes("is delivered"))).toHaveLength(1);
  expect(said.filter((t) => t.includes("has left")).length).toBeLessThanOrEqual(1);
});

test("the stream through our server: open to the signed-in person only, private, piece by piece, and over with the log-out", async ({ page, browser }) => {
  test.skip(!wide(page), "the same on a phone");
  const p = await start(page);
  await cooking(page, p, [1, 2, 600, 900]);
  await page.goto("/orders");
  const first = page.evaluate(async (id) => {
    const answer = await fetch("/bff/orders/events", { headers: { "X-Twiggy-User": id } });
    const reader = answer.body!.pipeThrough(new TextDecoderStream()).getReader();
    const w = window as unknown as { heard: string; over: boolean };
    w.heard = "";
    w.over = false;
    void (async () => {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return void (w.over = true);
        w.heard += value;
      }
    })();
    return [answer.status, answer.headers.get("content-type"), answer.headers.get("cache-control")];
  }, p.id);
  expect(await first).toEqual([200, expect.stringContaining("text/event-stream"), "no-store, no-transform"]);
  const heard = () => page.evaluate(() => (window as unknown as { heard: string }).heard);
  await expect.poll(heard).toContain("event: order.status"); // while the stream is still open
  expect(await page.evaluate(() => (window as unknown as { over: boolean }).over)).toBe(false);
  expect((await heard()).toLowerCase()).not.toMatch(/bearer|cnf_|ack_|token/);

  const stranger = await (await browser.newContext({ baseURL: "http://localhost:3200" })).newPage();
  expect((await stranger.request.get("/bff/orders/events", { headers: { "X-Twiggy-User": p.id } })).status()).toBe(401);
  const them = await join(stranger, { name: "Ravi" });
  expect((await stranger.request.get("/bff/orders/events", { headers: { "X-Twiggy-User": p.id } })).status()).toBe(409);
  const theirs = await stranger.request.get("/bff/orders/events", { headers: { "X-Twiggy-User": them.id } });
  expect(await theirs.text()).toBe('event: stream.end\ndata: {"v":1,"type":"stream.end","data":{"reason":"nothing_on_the_way"}}\n\n');
  await stranger.context().close();

  // The session ends elsewhere: the backend closes the stream, and the page finds out without being touched.
  const [cookie] = await page.context().cookies();
  const raw = await fetch("http://localhost:3200/session/logout", { method: "POST", headers: { Origin: "http://localhost:3200", Cookie: `${cookie!.name}=${cookie!.value}` } });
  expect(raw.status).toBe(204);
  await expect(page).toHaveURL(/\/login\?ended=1/, { timeout: 5000 });
});

test("an order that was delivered while nobody looked is told on coming back, and its stream is not kept", async ({ page }) => {
  test.skip(!wide(page), "the same on a phone");
  const p = await start(page);
  await cooking(page, p, [1, 2, 3, 22]);
  await page.goto("/");
  await expect(page.locator("header").getByRole("button", { name: /around/ })).toContainText("On the way");
  await page.evaluate(() => Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" }));
  await page.waitForTimeout(14_000);
  await expect(news(page, "is delivered")).toHaveCount(0);
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(news(page, "is delivered. Enjoy your meal.")).toBeVisible();
  await visit(page, "Orders");
  await expect(page.locator("main li").filter({ hasText: "Delivered" })).toHaveCount(1);
});
