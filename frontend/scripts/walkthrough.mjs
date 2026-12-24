// Records the interactive demo from the first request to a followed order, on a laptop and on a phone.
// Usage: npm run walkthrough (the dev server must run). Writes screenshots/walkthrough-*.webm
import { mkdtempSync, renameSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "@playwright/test";

const url = process.env.BASE_URL ?? "http://127.0.0.1:3100";
const out = new URL("../screenshots/", import.meta.url).pathname;

async function film(name, width, height) {
  const phone = width < 700;
  const dir = mkdtempSync(join(tmpdir(), "walkthrough-"));
  const browser = await chromium.launch({ args: ["--in-process-gpu"] });
  const context = await browser.newContext({ viewport: { width, height }, isMobile: phone, hasTouch: phone, recordVideo: { dir, size: { width, height } } });
  const page = await context.newPage();
  await page.clock.install({ time: new Date("2026-12-23T14:05:00Z") }); // 7:35 pm in India
  // A video has no pointer of its own: a ring shows where the click goes.
  await page.addInitScript(() => {
    addEventListener("pointerdown", ({ clientX: x, clientY: y }) => {
      const ring = document.createElement("div");
      ring.style.cssText = `position:fixed;left:${x - 22}px;top:${y - 22}px;width:44px;height:44px;border-radius:50%;border:3px solid #fff;z-index:999;pointer-events:none`;
      document.documentElement.append(ring);
      ring.animate([{ transform: "scale(.4)", opacity: 1 }, { transform: "scale(1.2)", opacity: 0 }], { duration: 650 }).onfinish = () => ring.remove();
    }, true);
  });
  const look = (ms = 1500) => page.waitForTimeout(ms);
  const click = async (target) => {
    await target.click();
    await look(700);
  };
  const button = (label) => page.getByRole("button", { name: label }).locator("visible=true").first();
  const order = page.locator("[data-order]:visible");
  const inOrder = (label) => order.getByRole("button", { name: label }).first();
  const idle = async () => {
    await look(400);
    await page.locator("main").getByText("Genie is working on it").waitFor({ state: "detached", timeout: 20_000 });
    await look(500);
  };
  const say = async (text) => {
    const box = page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true");
    await box.pressSequentially(text, { delay: 45 });
    await box.press("Enter");
    await idle();
  };
  const openOrder = async () => phone && !(await order.count()) && click(page.locator("button.h-14.lg\\:hidden:visible"));
  const closeOrder = async () => phone && page.keyboard.press("Escape");
  const visit = async (label) => {
    if (phone) await click(button("Open the menu"));
    await click(button(label));
    await look();
  };

  await page.goto(`${url}/prototype`, { waitUntil: "networkidle" });
  await look(2000);
  const scroller = page.locator("main .overflow-y-auto").first();
  await scroller.evaluate((el) => el.scrollTo({ top: 560, behavior: "smooth" }));
  await look(2000);
  await scroller.evaluate((el) => el.scrollTo({ top: 0, behavior: "smooth" }));
  await look(900);
  await click(button("Something spicy for dinner, within 40 minutes"));
  await idle();
  await look();
  await click(button(/^Choose option 1/));
  await idle();
  await openOrder();
  await look(2000);
  await closeOrder();
  await look(400);
  await say("two aloo paratha please");
  await openOrder();
  await look();
  await click(inOrder("Edit items"));
  await click(inOrder(/^One more Kadai/));
  await look();
  await click(inOrder("Review order"));
  await idle();
  await look(2000);
  await click(inOrder("Confirm these items")); // the first yes: nothing is placed yet
  await idle();
  await look(2500);
  await click(inOrder("Approve and place order"));
  await page.getByRole("region", { name: "Order status" }).waitFor({ timeout: 20_000 });
  await page.getByRole("heading", { level: 1, name: "Cooking" }).waitFor({ timeout: 60_000 });
  await look();
  await click(button("Back to the conversation"));
  await look();
  await visit("Orders");
  await visit("Preferences");
  await context.close();
  await browser.close();
  renameSync(await page.video().path(), `${out}walkthrough-${name}.webm`);
  rmSync(dir, { recursive: true });
  console.log(`walkthrough-${name}.webm`);
}

await Promise.all([film("desktop", 1440, 789), film("mobile", 390, 844)]);
