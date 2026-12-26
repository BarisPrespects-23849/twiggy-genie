import { expect, test, type Page } from "@playwright/test";

import { accept, openOrder, order, visit, wide } from "../helpers.ts";
import { ask, cart, db, join, newEmail, one, orders, PASSWORD, start, tell, turn, type } from "./real.ts";

/** Nothing the person did is lost, nothing happens twice, and the page moves only when they move it. */

const box = (page: Page) => page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true");
/** The page is there, its scripts are not yet: a slow phone. */
const slowScripts = (page: Page, ms: number) =>
  page.route("**/_next/static/**/*.js", async (route) => {
    await new Promise((r) => setTimeout(r, ms));
    await route.continue();
  });
const posts = (page: Page) => {
  const all: string[] = [];
  page.on("request", (r) => r.method() === "POST" && r.url().includes("/session/") && all.push(new URL(r.url()).pathname));
  return all;
};
const logOut = async (page: Page) => {
  if (!wide(page)) await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("button", { name: /^Account of/ }).locator("visible=true").click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
};

test("a log-in sent before the scripts run is kept, says so, and counts once", async ({ page, context }) => {
  const { email } = await join(page);
  await context.clearCookies();
  await slowScripts(page, 1500);
  const sent = posts(page);
  await page.goto("/login", { waitUntil: "commit" });
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.locator("button[type=submit]").click({ noWaitAfter: true });
  await page.locator("button[type=submit]").click({ noWaitAfter: true });
  await expect(page.getByRole("button", { name: "Logging in" })).toBeVisible();
  expect(sent, "the scripts are not there yet").toEqual([]);
  await expect(page.getByLabel("Email")).toHaveValue(email);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");
  expect(sent).toEqual(["/session/login"]);
});

test("a sign-up filled in and sent before the scripts run keeps every choice", async ({ page }) => {
  const email = newEmail();
  await slowScripts(page, 3000);
  const sent = posts(page);
  await page.goto("/signup", { waitUntil: "commit" });
  await page.getByLabel("Your name").fill("Asha");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByText("Jain", { exact: true }).click();
  await page.getByText(/^peanut$/i).click();
  await page.getByLabel("Something else").fill("Sesame"); // "Add" is never pressed
  await page.getByLabel("Usual budget in rupees").fill("777");
  await page.getByLabel("Address", { exact: true }).fill("1 Test Road");
  await page.getByLabel("City").selectOption("Chennai");
  await page.locator("button[type=submit]").click({ noWaitAfter: true });
  await expect(page.getByRole("button", { name: "Creating your account" })).toBeVisible();
  expect(sent, "the scripts are not there yet").toEqual([]);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha", { timeout: 15_000 });
  expect(sent).toEqual(["/session/signup"]);
  const me = (await ask(page, { id: one(`select id from users where email = '${email}'`), email }, "GET", "me")).body as { profile: Record<string, unknown>; default_address: { city: string } };
  expect(me.profile).toMatchObject({ diet: "jain", allergens: ["peanut"], extra_allergens: ["sesame"], default_budget: 777 });
  expect(me.default_address.city).toBe("Chennai");
});

test("an early log-in that is refused can be corrected", async ({ page }) => {
  await slowScripts(page, 1000);
  await page.goto("/login", { waitUntil: "commit" });
  await page.getByLabel("Email").fill("nobody@example.com");
  await page.getByLabel("Password").fill("wrong password");
  await page.locator("button[type=submit]").click({ noWaitAfter: true });
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Log in" })).toBeEnabled();
  await expect(page.getByLabel("Email")).toHaveValue("nobody@example.com");
});

test("after an order the chat goes on; the order's page opened once and stays one press away", async ({ page }) => {
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await openOrder(page);
  await expect(accept(page)).toBeEnabled();
  await accept(page).click();
  await expect(page).toHaveURL(/\/orders\//);
  const [made] = db(`select id from orders where user_id = '${p.id}'`);
  await page.getByRole("button", { name: "Back to the conversation" }).click();
  await expect(page.locator("main article")).toHaveCount(2);
  const chat = page.url();
  expect(chat).toContain("/c/");
  for (const text of ["thanks", "something for dinner"]) {
    await tell(page, text);
    await page.waitForTimeout(500);
    expect(page.url(), text).toBe(chat);
    await expect(page.getByRole("heading", { name: `You: ${text}` })).toBeVisible();
  }
  await page.reload();
  await expect(page.getByRole("heading", { name: "You: something for dinner" })).toBeVisible();
  await page.waitForTimeout(500);
  expect(page.url()).toBe(chat);
  // Still followed, and it can still be cancelled.
  await page.locator("header").getByRole("button", { name: /around/ }).click();
  await expect(page).toHaveURL(new RegExp(`/orders/${made![0]}`));
  await page.getByRole("button", { name: "Cancel order" }).click();
  await page.getByRole("button", { name: "Cancel order" }).last().click();
  await expect(page.getByRole("heading", { level: 1, name: "Cancelled" })).toBeVisible();
  // What was said about this page is not said on the next.
  await expect(page.getByText("The order is cancelled.")).toBeVisible();
  await visit(page, "Orders");
  await expect(page.getByText("The order is cancelled.")).toHaveCount(0);
  expect([orders(p), cart(p).length]).toEqual([1, 0]);
});

test("a cart that comes by itself never pushes the page aside", async ({ page, context }) => {
  test.skip(!wide(page), "the panel stands beside the page from 1024 px");
  const p = await start(page);
  const other = await context.newPage();
  await other.goto("/");
  const add = other.getByRole("button", { name: /^Add .* to your cart$/ }).first();
  await expect(add).toBeEnabled();
  await page.evaluate(() => {
    const seen = ((window as unknown as { moved: number[] }).moved = []);
    new PerformanceObserver((l) => l.getEntries().forEach((e) => (seen as number[]).push((e as unknown as { value: number }).value))).observe({ type: "layout-shift" });
  });
  await add.click();
  await expect(other.locator("[data-order]")).toBeVisible();
  // The first tab learns of it. The page stays where it is, and the cart is in the bar.
  const shown = page.getByRole("button", { name: /^Cart ₹/ });
  await expect(shown).toBeVisible();
  await expect(order(page)).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { moved: number[] }).moved.reduce((a, b) => a + b, 0))).toBeLessThan(0.02);
  await shown.click();
  await expect(order(page)).toBeVisible();
  expect(cart(p)).toHaveLength(1);
});

test("a draft waits for its owner and is gone after a log-out", async ({ page }) => {
  const mine = await start(page);
  await box(page).fill("a secret wish");
  await page.reload();
  await expect(box(page)).toHaveValue("a secret wish");
  await logOut(page);
  expect(await page.evaluate(() => Object.keys(sessionStorage))).toEqual([]);
  // The session of the first ends without a log-out, and somebody else signs in in the same tab.
  await page.getByLabel("Email").fill(mine.email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");
  await expect(box(page)).toHaveValue("");
  await box(page).fill("another secret wish");
  await page.context().clearCookies();
  await start(page, { name: "Ravi" });
  await expect(box(page)).toHaveValue("");
  await expect.poll(() => page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain("secret");
});

test("a message that is refused comes back above what was written meanwhile", async ({ page }) => {
  await start(page);
  await tell(page, "one gulab jamun please");
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  await page.route("**/bff/conversations/*/messages", async (route) => {
    await held;
    await route.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({ error: { code: "VALIDATION_ERROR", message: "That did not work." } }) });
  });
  await type(page, "make it two");
  await box(page).fill("and be quick");
  release();
  await expect(box(page)).toHaveValue("make it two\nand be quick");
});

test("what cannot be had is said in passing; what an allergy forbids is a warning", async ({ page }) => {
  await start(page);
  await tell(page, "a pizza please");
  const last = page.locator("main article").last();
  await expect(last).toContainText("I haven't added anything");
  await expect(last.locator(".bg-saffron-wash")).toHaveCount(0);
  await last.locator("button[aria-expanded]").first().click();
  await expect(last).toContainText("No match for pizza"); // still in the steps
  await tell(page, "Chinese food, I am allergic to soy");
  await expect(last.locator(".bg-saffron-wash")).toContainText("contains soy");
});

test("a long message stays as it was written", async ({ page }) => {
  await start(page);
  await tell(page, "Something spicy for dinner, within 40 minutes");
  await turn(page, () => page.getByRole("button", { name: /^Choose option 1/ }).click());
  // The button sent a bare number, so the bubble names the dish.
  await expect(page.locator("main article").last()).toContainText("You replied 1");
  await tell(page, "20 masala dosa please");
  await expect(page.getByRole("heading", { name: "You: 20 masala dosa please" })).toBeVisible();
});
