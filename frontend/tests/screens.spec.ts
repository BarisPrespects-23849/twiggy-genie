import { expect, test, type Page } from "@playwright/test";

import { openOrder, order, wide } from "./helpers.ts";

/** Writes the review pictures to screenshots/. Compares nothing: run it, then look at them. */
interface Shot {
  screen: string;
  /** What to do on the screen first. */
  then?: (page: Page) => Promise<void>;
  /** Also pictures the order where it is a sheet. */
  sheet?: boolean;
}
const SHOTS: Record<string, Shot> = {
  "01-welcome": { screen: "welcome" },
  "02-discovery": { screen: "", then: async (page) => page.locator("main .overflow-y-auto").first().evaluate((el) => void (el.scrollTop = el.clientHeight * 0.75)) },
  "03-recommendations": { screen: "recommendations" },
  "04-conversation": { screen: "cart" },
  "05-cart": {
    screen: "checkout",
    then: async (page) => {
      await openOrder(page);
      await order(page).getByRole("button", { name: "Edit items" }).click();
    },
  },
  "06-checkout": { screen: "checkout", sheet: true },
  "07-approval": { screen: "approval", sheet: true },
  "08-placed": { screen: "placed" },
  "09-tracking": { screen: "on-the-way" },
  "10-cancelled": { screen: "cancelled" },
  "11-allergy": { screen: "reaction" },
  "12-no-match": { screen: "alternatives" },
};
const EXTRA = ["working", "in-chat", "held", "maybe", "declined", "two-approvals", "expired", "delivered", "cut-off", "trouble", "offline", "design"];
for (const screen of EXTRA) SHOTS[screen] = { screen };

for (const [name, { screen, then, sheet }] of Object.entries(SHOTS)) {
  test(`picture of ${name}`, async ({ page }, { project }) => {
    test.skip(EXTRA.includes(name) && !["1440x789", "390x844"].includes(project.name), "main screens only at this size");
    if (!screen) await page.clock.install({ time: new Date("2026-12-23T14:05:00Z") });
    await page.goto(`/prototype/${screen}`, { waitUntil: "networkidle" });
    await page.evaluate(() => document.fonts.ready);
    await then?.(page);
    await page.waitForTimeout(700); // the button that agrees wakes up; sheets arrive
    const shot = (what: string) => page.screenshot({ path: `screenshots/${project.name}/${what}.png` });
    await shot(name);
    if (sheet && !wide(page)) {
      await openOrder(page);
      await page.waitForTimeout(500);
      await shot(`${name}-sheet`);
    }
    expect(await page.locator("main img").evaluateAll((all) => all.filter((i) => (i as HTMLImageElement).complete && !(i as HTMLImageElement).naturalWidth).length)).toBe(0);
  });
}
