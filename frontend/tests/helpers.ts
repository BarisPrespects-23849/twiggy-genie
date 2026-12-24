import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";

export const wide = (page: Page) => page.viewportSize()!.width >= 1024;
export const only = (page: Page, ...sizes: string[]) => {
  const { width, height } = page.viewportSize()!;
  test.skip(!sizes.includes(`${width}x${height}`), "one size is enough");
};

export const order = (page: Page) => page.locator("[data-order]:visible");
export const bar = (page: Page) => page.locator("button.h-14.lg\\:hidden:visible");
/** Opens the order where it lives in a sheet. */
export async function openOrder(page: Page) {
  if (wide(page) || (await order(page).count())) return;
  await bar(page).click();
  await expect(order(page)).toBeVisible();
}
/** The button that agrees to the order or to an amount. There is one place for it. */
export const accept = (page: Page) => order(page).getByRole("button", { name: /^(Place order|Confirm these items|Approve and)/ });
export const idle = (page: Page) => expect(page.locator("main").getByText("Genie is working on it")).toHaveCount(0, { timeout: 15_000 });
export const say = async (page: Page, text: string) => {
  const box = page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true");
  // A message typed under one question is held back if another question came meanwhile. So wait, as a person would.
  await idle(page);
  await box.fill(text);
  await box.press("Enter");
};
/** A main page: in the sidebar, or in the drawer on small screens. */
export async function visit(page: Page, name: "Orders" | "Preferences") {
  if (!wide(page)) await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("button", { name, exact: true }).locator("visible=true").click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** Not covered, cut off by a scroll box, or outside the window. */
export const wholeInView = (target: Locator) =>
  target.evaluate((el) => {
    const { top, bottom } = el.getBoundingClientRect();
    for (let box = el.parentElement; box; box = box.parentElement) {
      const edge = box.getBoundingClientRect();
      if (getComputedStyle(box).overflowY !== "visible" && (top < edge.top - 1 || bottom > edge.bottom + 1)) return false;
    }
    return top >= 0 && bottom <= window.innerHeight;
  });

export function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (m) => m.type() === "error" && errors.push(`${m.text()} ${m.location().url}`));
  page.on("pageerror", (e) => errors.push(e.message));
  return errors;
}

/** Nothing sticks out sideways, everything can be touched, axe finds nothing. */
export async function sound(page: Page, what: string) {
  await page.waitForTimeout(400); // what slides in has arrived
  const outside = await page.evaluate(() => {
    // Rows that scroll sideways on purpose hold what is outside them.
    const scrolls = (el: Element | null): boolean => !!el && (/(auto|scroll|hidden)/.test(getComputedStyle(el).overflowX) || scrolls(el.parentElement));
    return [...document.querySelectorAll("body, main, main *, aside, aside *, [role=dialog], [role=dialog] *")]
      .filter((el) => el.getClientRects().length > 0 && (el.getBoundingClientRect().right > window.innerWidth + 1 || el.getBoundingClientRect().left < -1) && !scrolls(el.parentElement))
      .map((el) => el.outerHTML.slice(0, 120));
  });
  expect(outside, `${what}: outside the window`).toEqual([]);
  // A larger hit area drawn with ::before counts: that is what the finger meets.
  const small = await page.locator("main button:visible, aside button:visible, nav button:visible, main a:visible, [role=dialog] button:visible").evaluateAll((all) =>
    all
      .map((b) => {
        const before = getComputedStyle(b, "::before");
        const extra = before.position === "absolute" ? -2 * parseFloat(before.top) : 0;
        // Or one drawn over the whole card.
        const after = getComputedStyle(b, "::after");
        if (after.position === "absolute" && parseFloat(after.height) >= 44) return { name: "", height: 44 };
        return { name: b.getAttribute("aria-label") ?? b.textContent, height: b.getBoundingClientRect().height + extra };
      })
      .filter(({ height }) => height < 43.5)
      .map(({ name, height }) => `${name}: ${height}`),
  );
  expect(small, `${what}: too small to touch`).toEqual([]);
  // With a dialog open, the dimmed page behind it is not there to be read.
  const dialog = await page.locator("[role=dialog]").count();
  const axe = new AxeBuilder({ page });
  if (dialog) axe.include("[role=dialog]");
  const { violations } = await axe.withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa", "best-practice"]).analyze();
  expect(violations.map((v) => `${what}: ${v.id}: ${v.nodes.map((n) => n.target).join(" | ")}`)).toEqual([]);
}
