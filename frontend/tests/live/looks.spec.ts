import { expect, test, type Page } from "@playwright/test";

import { openOrder, sound, visit, watchErrors } from "../helpers.ts";
import { start, tell, turn } from "./real.ts";

/** Every real page at every width: fits, can be touched, axe finds nothing. With SHOTS=folder it also takes pictures. */
const SIZES = [
  [1440, 900],
  [1024, 768],
  [768, 1024],
  [430, 932],
  [390, 844],
  [360, 800],
] as const;

for (const [width, height] of SIZES) {
  test(`all pages at ${width}x${height}`, async ({ browser }) => {
    test.setTimeout(120_000);
    const phone = width < 1000;
    const context = await browser.newContext({ viewport: { width, height }, reducedMotion: "reduce", ...(phone && { hasTouch: true, isMobile: true, deviceScaleFactor: 2 }) });
    const page = await context.newPage();
    const errors = watchErrors(page);
    let n = 0;
    const look = async (what: string, on: Page = page) => {
      await sound(on, what);
      if (process.env.SHOTS) await on.screenshot({ path: `${process.env.SHOTS}/${width}-${String(++n).padStart(2, "0")}-${what}.png` });
    };
    await page.goto("/login");
    await look("login");
    await page.goto("/signup");
    await look("signup");
    await start(page, { allergens: ["peanut"], budget: 300 });
    await expect(page.getByRole("button", { name: /^Add .* to your cart$/ }).nth(4)).toBeVisible();
    await look("welcome");
    await tell(page, "Something spicy for dinner, within 40 minutes");
    await expect(page.getByRole("button", { name: /^Choose option/ })).toHaveCount(3);
    await look("options");
    await turn(page, () => page.getByRole("button", { name: /^Choose option 1/ }).click());
    await openOrder(page);
    await look("review");
    if (phone) await page.keyboard.press("Escape");
    await tell(page, "a pizza please");
    await look("alternatives");
    await tell(page, "colourless green ideas");
    await look("not-understood");
    await visit(page, "Preferences");
    await look("preferences");
    await page.getByRole("button", { name: "Add an address" }).click();
    await look("address");
    await page.keyboard.press("Escape");
    await visit(page, "Orders");
    await look("orders-empty");
    await page.goto("/c/00000000-0000-4000-8000-000000000000");
    await expect(page.getByRole("heading", { name: "This conversation is gone" })).toBeVisible();
    await look("gone");
    await page.goto("/no/such/page");
    await expect(page.getByRole("heading", { name: "There is no page here" })).toBeVisible();
    await look("no-page");
    expect(errors.filter((e) => !e.includes("404"))).toEqual([]); // the browser reports the missing conversation itself
    await context.close();
  });
}
