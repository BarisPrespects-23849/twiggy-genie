import { expect, test } from "@playwright/test";

import { start, tell } from "./real.ts";

test.use({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true });

test("only the picture on top hurries, every other one waits, and each comes in one fitting size", async ({ page }) => {
  const asked: string[] = [];
  page.on("request", (r) => r.url().includes("/food/") && asked.push(new URL(r.url()).pathname));
  await page.goto("/login");
  await page.waitForLoadState("networkidle");
  expect(asked).toEqual([]); // its photo is only on wide screens

  await start(page, { diet: "nonveg" });
  await page.locator("main img").nth(8).waitFor({ state: "attached" });
  const all = await page.locator("main img").evaluateAll((list) => list.map((i) => ({ hero: i.getAttribute("src")!.includes("/hero-"), loading: i.getAttribute("loading"), priority: i.getAttribute("fetchpriority"), names: i.getAttributeNames() })));
  expect(all.length).toBeGreaterThan(8);
  for (const i of all) {
    expect([i.loading, i.priority]).toEqual(i.hero ? ["eager", "high"] : ["lazy", null]);
    expect(i.names.indexOf("loading")).toBeLessThan(i.names.indexOf("src")); // Safari and Firefox need this order
  }
  // The same when the app draws them by itself, without a page from the server.
  await tell(page, "show me vegetarian food");
  await page.goBack();
  await expect(page.locator("main img").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(asked.filter((p) => !p.endsWith(".avif"))).toEqual([]); // never the fallback as well
  expect(new Set(asked).size).toBe(asked.length); // none twice
  expect(asked.filter((p) => p.includes("/hero-"))).toHaveLength(1);

  asked.length = 0;
  await page.goto("/credits");
  await page.waitForLoadState("networkidle");
  const photos = await page.locator("main img").count();
  expect(asked.length).toBeLessThan(photos); // what is far below is not fetched
  await page.locator("main img").last().scrollIntoViewIfNeeded();
  await expect.poll(() => page.locator("main img").last().evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0)).toBe(true);
});

test("a picture may be kept for ever; nothing else may", async ({ page }) => {
  await start(page);
  const src = await page.locator("main img").first().getAttribute("src");
  expect((await page.request.get(src!)).headers()["cache-control"]).toBe("public, max-age=31536000, immutable");
  for (const path of ["/", "/login", "/orders", "/credits", "/bff/cart", "/session/ended"]) expect((await page.request.get(path, { maxRedirects: 0 })).headers()["cache-control"], path).toContain("no-store");
});
