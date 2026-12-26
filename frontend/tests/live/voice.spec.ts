import { expect, test, type Page } from "@playwright/test";

import { sound, visit, watchErrors, wide } from "../helpers.ts";
import { cart, db, orders, start, talk, tell, turn, turns } from "./real.ts";

/**
 * Speaking and listening, with a stand-in for the browser's recogniser and voice. These tests show what the app does with
 * their events. They say nothing about how well a real browser understands a real person: that needs a person.
 */

declare global {
  interface Window {
    ears: { lang: string; onstart?: () => void; onresult?: (e: unknown) => void; onerror?: (e: unknown) => void; onend?: () => void; calls: string[] }[];
    said: SpeechSynthesisUtterance[];
    silenced: number;
  }
}

async function standIns(page: Page, { ears = true } = {}) {
  await page.addInitScript((ears) => {
    window.ears = [];
    window.said = [];
    window.silenced = 0;
    class Ear {
      calls: string[] = [];
      onstart?: () => void;
      onend?: () => void;
      lang = "";
      constructor() {
        window.ears.push(this);
      }
      start() {
        this.calls.push("start");
        setTimeout(() => this.onstart?.(), 20);
      }
      stop() {
        this.calls.push("stop");
        setTimeout(() => this.onend?.(), 20);
      }
      abort() {
        this.calls.push("abort");
      }
    }
    Object.defineProperty(window, "SpeechRecognition", { value: ears ? Ear : undefined, configurable: true });
    if (!ears) Object.defineProperty(window, "webkitSpeechRecognition", { value: undefined, configurable: true });
    const voice = { name: "Rishi", lang: "en-IN", localService: true, default: false };
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      value: class {
        text: string;
        constructor(text: string) {
          this.text = text;
        }
      },
    });
    Object.defineProperty(window, "speechSynthesis", {
      value: { speak: (u: SpeechSynthesisUtterance) => window.said.push(u), cancel: () => window.silenced++, getVoices: () => [voice], addEventListener: () => {} },
    });
  }, ears);
}
const box = (page: Page) => page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true");
const mic = (page: Page) => page.getByRole("button", { name: "Speak your message" }).locator("visible=true");
const stop = (page: Page) => page.getByRole("button", { name: "Stop listening" });
const listening = (page: Page) => expect(page.getByRole("status").getByText("Listening", { exact: true })).toBeVisible();
const hear = (page: Page, ...parts: string[]) => page.evaluate((parts) => window.ears.at(-1)!.onresult!({ results: parts.map((transcript) => [{ transcript }]) }), parts);
/** The first time: the note about the sound, then the microphone. */
async function begin(page: Page) {
  await mic(page).click();
  await page.getByRole("button", { name: "Start listening" }).click();
  await listening(page);
}

test("the first press says where the sound may go, and opens no microphone", async ({ page }) => {
  const errors = watchErrors(page);
  await standIns(page);
  await start(page);
  const height = async () => (await box(page).boundingBox())!.height;
  const one = await height();
  await box(page).fill("a");
  expect(await height()).toBe(one); // the hint fits on one line beside the microphone
  await box(page).fill("");
  await mic(page).click();
  await expect(page.getByText("may send the sound to its own speech service").locator("visible=true")).toBeVisible();
  expect(await page.evaluate(() => window.ears.length)).toBe(0);
  await sound(page, "the note");
  await page.getByRole("button", { name: "Not now" }).click();
  await expect(mic(page)).toBeFocused();
  await begin(page);
  await sound(page, "listening");
  await stop(page).click();
  await mic(page).click(); // told once
  await listening(page);
  expect(errors).toEqual([]);
});

test("speech goes behind the draft, can be corrected, and is sent by a press only", async ({ page }) => {
  await standIns(page);
  const p = await start(page);
  await box(page).fill("one");
  await begin(page);
  await hear(page, "gulab");
  await expect(box(page)).toHaveValue("one gulab");
  await expect(page.getByRole("button", { name: "Send" }).locator("visible=true")).toBeDisabled();
  await hear(page, "gulab jam");
  await box(page).press("Enter"); // ends the recording and sends nothing
  await expect(mic(page)).toBeVisible();
  await expect(box(page)).toHaveValue("one gulab jam");
  await page.waitForTimeout(300);
  expect(turns(p)).toBe(0);
  await box(page).fill("one gulab jamun please");
  await turn(page, () => page.getByRole("button", { name: "Send" }).locator("visible=true").click());
  expect(cart(p)).toHaveLength(1);
});

test("cancel forgets the speech and keeps what was written; typing keeps both", async ({ page }) => {
  await standIns(page);
  await start(page);
  await box(page).fill("For lunch");
  await begin(page);
  await hear(page, "two dosas");
  await expect(box(page)).toHaveValue("For lunch two dosas");
  await box(page).press("Escape");
  await expect(box(page)).toHaveValue("For lunch");
  await mic(page).click();
  await listening(page);
  await hear(page, "two dosas");
  await box(page).press("End");
  await box(page).pressSequentially("!");
  await expect(box(page)).toHaveValue("For lunch two dosas!");
  await expect(stop(page)).toHaveCount(0);
  expect(await page.evaluate(() => window.ears.at(-1)!.calls)).toEqual(["start", "abort"]);
  await page.reload();
  await expect(box(page)).toHaveValue("For lunch two dosas!"); // a draft like any other
});

test("Hindi is written in the letters Genie reads, and a spoken allergy is on for every search", async ({ page }) => {
  await standIns(page);
  const p = await start(page);
  await begin(page);
  await page.getByRole("button", { name: "हिन्दी" }).click();
  await expect.poll(() => page.evaluate(() => window.ears.map((e) => e.lang))).toEqual(["en-IN", "hi-IN"]);
  await listening(page);
  await hear(page, "मुझे मूंगफली से एलर्जी है");
  await expect(box(page)).toHaveValue("mujhe moongphali se allergy hai");
  await stop(page).click();
  await turn(page, () => page.getByRole("button", { name: "Send" }).locator("visible=true").click());
  expect(db(`select allergens from chat_restrictions where user_id = '${p.id}'`)[0]?.[0]).toContain("peanut");
});

test("a spoken yes places nothing until it is sent", async ({ page }) => {
  await standIns(page);
  const p = await start(page);
  await tell(page, "one gulab jamun please");
  await begin(page);
  await hear(page, "yes");
  await stop(page).click();
  await expect(box(page)).toHaveValue("yes");
  await page.waitForTimeout(500);
  expect(orders(p)).toBe(0);
  await box(page).press("Enter");
  await expect(page).toHaveURL(/\/orders\//);
  expect(orders(p)).toBe(1);
});

test("a blocked microphone, silence and a missing service are explained, and typing goes on", async ({ page }) => {
  await standIns(page);
  await start(page);
  await box(page).fill("For lunch");
  await begin(page);
  for (const [error, text] of [
    ["not-allowed", "The microphone is blocked for this page."],
    ["no-speech", "Nothing was heard."],
    ["network", "speech service can't be reached"],
  ] as const) {
    await page.evaluate((error) => (window.ears.at(-1)!.onerror!({ error }), window.ears.at(-1)!.onend!()), error);
    await expect(page.getByRole("status").getByText(text)).toBeVisible();
    await expect(box(page)).toHaveValue("For lunch");
    if (error === "not-allowed") await sound(page, "blocked");
    await mic(page).click();
    await listening(page);
  }
  await box(page).fill("something else");
  await expect(page.getByRole("status").getByText("can't be reached")).toHaveCount(0);
});

test("a browser without speech recognition has no microphone button and works as before", async ({ page }) => {
  await standIns(page, { ears: false });
  await start(page);
  await expect(page.getByRole("button", { name: "Send" }).locator("visible=true")).toBeVisible();
  await expect(mic(page)).toHaveCount(0);
  await tell(page, "one gulab jamun please");
});

test("another conversation, or a log-out, ends both and leaves nothing behind", async ({ page }) => {
  await standIns(page);
  await start(page);
  await tell(page, "one gulab jamun please");
  const first = talk(page);
  await begin(page);
  await hear(page, "cancel my");
  await page.evaluate(() => {
    const e = window.ears.at(-1)!;
    Object.assign(window, { late: e.onresult, over: e.onend });
  });
  await visit(page, "Orders");
  const after = () => page.evaluate(() => ((window as never as { late: (e: unknown) => void }).late({ results: [[{ transcript: "cancel my order" }]] }), window.ears.at(-1)!.calls.at(-1)));
  expect(await after()).toBe("abort");
  await page.goto(`/c/${first}`);
  await expect(box(page)).toHaveValue("");

  await page.getByRole("button", { name: "Listen to this reply" }).last().click();
  await expect(page.getByRole("button", { name: "Stop reading" })).toBeVisible();
  await visit(page, "Orders");
  expect(await page.evaluate(() => window.silenced)).toBeGreaterThan(1);

  await page.goto(`/c/${first}`);
  await mic(page).click();
  await listening(page);
  await hear(page, "a secret");
  if (!wide(page)) await page.getByRole("button", { name: "Open the menu" }).click();
  await page.getByRole("button", { name: /^Account of/ }).locator("visible=true").click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login/);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});

test("a reply is read on request only, with prices as words and without the street", async ({ page }) => {
  await standIns(page);
  await start(page);
  await tell(page, "one gulab jamun please");
  expect(await page.evaluate(() => window.said.length)).toBe(0);
  const listen = page.getByRole("button", { name: "Listen to this reply" });
  await listen.click();
  const words = await page.evaluate(() => window.said.map((u) => u.text).join(" "));
  expect(words).toContain("rupees");
  expect(words).toContain("delivered to Home");
  expect(words).not.toMatch(/₹|~|Test Road|×/);
  await page.getByRole("button", { name: "Stop reading" }).click();
  await expect(listen).toBeVisible();
  await listen.click(); // again, from the beginning
  await begin(page); // the microphone must not hear Genie
  await expect(page.getByRole("button", { name: "Stop reading" })).toHaveCount(0);
});
