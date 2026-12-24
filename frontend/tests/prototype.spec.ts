import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { screens } from "../src/fixtures/screens.ts";
import { accept, only, openOrder, order, sound, watchErrors, wholeInView, wide } from "./helpers.ts";

/** Prepared moments, most of them recorded from the real backend. */
const NAMES = [...Object.keys(screens), "design", "screens"];
const sent = (page: Page) => page.evaluate(() => JSON.parse(document.documentElement.dataset.sent ?? "null"));

for (const name of NAMES) {
  test(`${name}: fits, is accessible, can be touched and logs no errors`, async ({ page }) => {
    const errors = watchErrors(page);
    await page.goto(`/prototype/${name}`);
    await expect(page.locator("main")).toBeVisible();
    await sound(page, name);
    expect(errors).toEqual([]);
  });
}

for (const name of ["checkout", "approval", "two-approvals"]) {
  test(`${name}: everything to know before a yes is in view with the yes`, async ({ page }) => {
    await page.goto(`/prototype/${name}`);
    await openOrder(page);
    await expect(accept(page)).toBeEnabled();
    await page.waitForTimeout(400); // the sheet arrives
    expect(await wholeInView(accept(page))).toBe(true);
    for (const text of [/^Allergen information comes from/, /^₹[\d,]+$/, name === "checkout" ? /above your usual/ : /(ahead at|to place a) ₹\S+( order)?[?.]$/]) {
      expect(await wholeInView(order(page).getByText(text).first()), String(text)).toBe(true);
    }
  });
}

test("no button promises an order while an approval is still to come", async ({ page }) => {
  only(page, "1440x789", "390x844");
  for (const [name, label] of [["checkout", "Confirm these items"], ["held", "Place order"], ["approval", "Approve and place order"], ["two-approvals", "Approve and place order"]]) {
    await page.goto(`/prototype/${name}`);
    await openOrder(page);
    await expect(accept(page)).toHaveText(label!);
  }
  await page.goto("/prototype/checkout");
  await openOrder(page);
  await expect(order(page).getByText("Nothing is placed yet. Genie asks about the amount next.")).toHaveCount(1);
});

test("on a laptop every option can be chosen without scrolling", async ({ page }) => {
  only(page, "1440x789", "1440x900", "1280x800", "1024x768", "1920x1080");
  for (const name of ["recommendations", "south", ...(page.viewportSize()!.width > 1024 ? ["cart"] : [])]) {
    await page.goto(`/prototype/${name}`);
    const choose = page.getByRole("button", { name: /^Choose option/ });
    await expect(choose).toHaveCount(3);
    // The page scrolls itself to the newest exchange a moment after the HTML is there.
    for (let i = 0; i < 3; i++) await expect.poll(() => wholeInView(choose.nth(i)), `${name} ${i + 1}`).toBe(true);
  }
});

test("open sheets are accessible", async ({ page }) => {
  only(page, "390x844", "844x390", "768x1024");
  for (const name of ["cart", "checkout", "approval", "expired"]) {
    await page.goto(`/prototype/${name}`);
    await openOrder(page);
    await page.waitForTimeout(500);
    await sound(page, name);
  }
  await page.goto("/prototype/checkout");
  await page.getByRole("button", { name: "Open the menu" }).click();
  await page.waitForTimeout(500);
  await sound(page, "menu");
});

test("an answer carries the id of the question it was given to", async ({ page }) => {
  only(page, "1440x900", "390x844");
  for (const [name, answer] of [["checkout", "yes"], ["approval", "yes"], ["maybe", "yes"], ["held", "no"]] as const) {
    const events = screens[name].events;
    const asked = events.findLast((e) => e.type === "confirmation.requested" || e.type === "approval.requested")!;
    const id = asked.type === "confirmation.requested" || asked.type === "approval.requested" ? asked.data.prompt_id : null;
    expect(id).toBeTruthy();
    await page.goto(`/prototype/${name}`);
    await openOrder(page);
    await (answer === "yes" ? accept(page) : order(page).getByRole("button", { name: "Not now", exact: true })).click();
    expect(await sent(page)).toEqual({ text: answer, in_reply_to: id });
  }
});

test("a dish nobody can check is added only by its own button, and an answer says no", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.goto("/prototype/reaction");
  await expect(page.getByText("An unexplained reaction: nothing is added without your decision.").first()).toBeVisible();
  await page.getByRole("button", { name: "Leave it out" }).click();
  expect(await sent(page)).toMatchObject({ text: "no", in_reply_to: expect.stringMatching(/./) });
});

test("a new question cannot be answered by the second half of a double click", async ({ page }) => {
  only(page, "1440x900");
  await page.clock.install();
  await page.goto("/prototype/checkout");
  await expect(accept(page)).toBeDisabled();
  await page.clock.runFor(600);
  await expect(accept(page)).toBeEnabled();
});

test("a price runs out on screen, and the yes goes with it", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.clock.install();
  await page.goto("/prototype/checkout");
  await page.clock.runFor(1000);
  await openOrder(page);
  await expect(accept(page)).toHaveCount(1);
  await page.clock.fastForward("08:30");
  await page.clock.runFor(1100);
  await expect(order(page).getByText(/more seconds/)).toBeVisible();
  await page.clock.fastForward("02:00");
  await page.clock.runFor(1100);
  await expect(accept(page)).toHaveCount(0);
  await order(page).getByRole("button", { name: "Get a new price" }).click();
  expect(await sent(page)).toEqual({ text: "checkout", in_reply_to: null });
});

test("changing the cart withdraws the order for good; a removed dish can come back", async ({ page }) => {
  only(page, "1440x900", "1024x768", "390x844", "844x390");
  await page.goto("/prototype/checkout");
  await openOrder(page);
  const panel = order(page);
  await panel.getByRole("button", { name: "Edit items" }).click();
  await panel.getByRole("button", { name: "Back to the order" }).click();
  await expect(accept(page)).toBeEnabled();
  await panel.getByRole("button", { name: "Edit items" }).click();
  await panel.getByRole("button", { name: /(One more|One less) Aloo Paratha/ }).first().click();
  await expect(panel.getByText("the order you were shown no longer counts. Nothing was ordered.")).toBeVisible();
  await expect(panel.getByRole("button", { name: "Back to the order" })).toHaveCount(0);
  await panel.getByRole("button", { name: "Remove Jeera Rice" }).click();
  await expect(panel.getByText("Removed Jeera Rice")).toBeVisible();
  await panel.getByRole("button", { name: "Undo" }).click();
  await expect(panel.getByRole("heading", { name: "Jeera Rice", exact: true })).toBeVisible();
  await expect(accept(page)).toHaveCount(0); // the same cart again is still a new order
});

test("a hidden order can be brought back, and still waits", async ({ page }) => {
  only(page, "1440x789", "1024x768");
  await page.goto("/prototype/checkout");
  await page.getByRole("button", { name: "Hide the order" }).click();
  await expect(order(page)).toHaveCount(0);
  await page.getByRole("button", { name: /^Your order/ }).click();
  await expect(accept(page)).toBeEnabled();
});

test("alternatives do not look like the answer", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.goto("/prototype/alternatives");
  await expect(page.locator("article").getByText("contains soy, which you avoid")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Instead, you could have" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Choose instead/ })).toHaveCount(3);
  await expect(page.getByRole("button", { name: /^Choose option/ })).toHaveCount(0);
});

test("a cancelled order shows only what happened", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.goto("/prototype/cancelled");
  await expect(page.getByRole("region", { name: "Order status" }).getByRole("listitem")).toHaveText([/^Order placed/, /^Cancelled/]);
});

test("offline: nothing can be sent, writing goes on", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.goto("/prototype/offline");
  await expect(page.getByText("You are offline. You can keep writing")).toBeVisible();
  await page.getByRole("textbox", { name: "Message Genie" }).fill("one more rice");
  await expect(page.getByRole("button", { name: "Send" })).toBeDisabled();
  await openOrder(page);
  await page.waitForTimeout(700);
  await expect(accept(page)).toBeDisabled();
});

test("missed events arrive, and someone reading further up is left there", async ({ page }) => {
  only(page, "1440x900", "390x844");
  await page.clock.install();
  await page.goto("/prototype/missed");
  await page.clock.runFor(1000);
  await expect(page.getByText("Connection lost for a moment")).toBeVisible();
  const box = page.getByRole("region", { name: "Conversation" });
  await box.evaluate((el) => (el.scrollTop = 40));
  await page.clock.runFor(6000);
  await expect(page.getByText("Connection lost for a moment")).toHaveCount(0);
  expect(await box.evaluate((el) => el.scrollTop)).toBe(40);
  await page.getByRole("button", { name: "New from Genie" }).click();
  expect(await box.evaluate((el) => el.scrollTop)).toBeGreaterThan(200);
  await expect(page.getByRole("button", { name: "New from Genie" })).toHaveCount(0);
});

test("a screen reader hears the warning and then the reply", async ({ page }) => {
  only(page, "1440x900");
  await page.goto("/prototype/alternatives");
  await expect(page.locator('p[role="status"].sr-only')).toHaveText(/^No match for hakka noodles; nothing was added\. Every match/);
});

test("keyboard: skip to the order, answer it, open what Genie did", async ({ page }) => {
  only(page, "1440x900");
  await page.goto("/prototype/checkout");
  await page.getByRole("link", { name: "Skip to your order" }).focus();
  await page.keyboard.press("Enter");
  await expect(accept(page)).toBeEnabled();
  for (let i = 0; i < 5 && !(await accept(page).evaluate((b) => b === document.activeElement)); i++) await page.keyboard.press("Tab");
  await expect(accept(page)).toBeFocused();
  await page.goto("/prototype/recommendations");
  const fold = page.getByRole("button", { name: /^Read your profile/ });
  await fold.press("Enter");
  await expect(fold).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByText("Genie's full reply")).toBeVisible();
});

test("keyboard: the drawer gives focus back; a dish dialog closes with Escape", async ({ page }) => {
  only(page, "390x844", "768x1024", "1440x900");
  await page.goto("/prototype/recommendations");
  const dish = page.getByRole("button", { name: "Kadai Paneer", exact: true });
  await dish.press("Enter");
  await expect(page.getByRole("dialog", { name: "Kadai Paneer" })).toBeVisible();
  await page.waitForTimeout(400);
  const { violations } = await new AxeBuilder({ page }).include('[role="dialog"]').analyze();
  expect(violations.map((v) => v.id)).toEqual([]);
  await page.keyboard.press("Escape");
  await expect(dish).toBeFocused();
  if (wide(page)) return;
  const menu = page.getByRole("button", { name: "Open the menu" });
  await menu.press("Enter");
  await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(menu).toBeFocused();
});

test("every dish of the catalogue has its own photograph, and none is broken", async ({ page }) => {
  only(page, "1440x900");
  await page.goto("/credits");
  const photos = page.locator("main img");
  expect(await photos.count()).toBeGreaterThanOrEqual(46);
  for (let i = 0; i < (await photos.count()); i++) await photos.nth(i).scrollIntoViewIfNeeded();
  await expect.poll(() => photos.evaluateAll((all) => all.filter((p) => !(p as HTMLImageElement).naturalWidth).length)).toBe(0);
});
