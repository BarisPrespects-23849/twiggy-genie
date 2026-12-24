// Puts the pictures from tests/screens.spec.ts side by side: contact sheets, and before and after.
// Usage: npm run screenshots
import { existsSync, readFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const dir = new URL("../screenshots/", import.meta.url).pathname;
const browser = await chromium.launch({ args: ["--in-process-gpu"] });

async function sheet(out, cell, columns, pictures) {
  const page = await browser.newPage({ viewport: { width: columns * (cell + 24) + 24, height: 400 } });
  const figures = pictures
    .filter(([, file]) => existsSync(dir + file))
    .map(([title, file]) => `<figure>${title}<img src="data:image/png;base64,${readFileSync(dir + file, "base64")}"></figure>`);
  await page.setContent(
    `<style>body{margin:24px;background:#4a4a48;color:#fff;font:600 17px system-ui;display:grid;gap:28px 24px;
     grid-template-columns:repeat(${columns},${cell}px)}figure{margin:0}img{display:block;width:100%;margin-top:8px}</style>${figures.join("")}`,
    { waitUntil: "load" },
  );
  await page.screenshot({ path: `${dir}${out}.png`, fullPage: true });
  await page.close();
  console.log(`${out}: ${figures.length} pictures`);
}

const MAIN = {
  "01-welcome": "Welcome", "02-discovery": "Food discovery", "03-recommendations": "Recommendations", "04-conversation": "Active conversation",
  "05-cart": "Cart", "06-checkout": "Checkout", "07-approval": "Budget approval", "08-placed": "Order placed", "09-tracking": "Tracking",
  "10-cancelled": "Cancelled order", "11-allergy": "Allergy warning", "12-no-match": "No matching food",
}; // prettier-ignore
const EXTRA = {
  working: "Genie at work", "in-chat": "The order in the conversation", held: "A question while an order waits", maybe: "“Maybe” is not a yes",
  declined: "Not now: the cart stays", "two-approvals": "Second approval", expired: "The price ran out", delivered: "Delivered",
  "cut-off": "Reply cut off", trouble: "Something failed", offline: "Offline",
}; // prettier-ignore
const at = (size, names) => Object.entries(names).map(([name, title]) => [title, `${size}/${name}.png`]);
const mobile = Object.entries(MAIN).flatMap(([name, title]) => [[title, `390x844/${name}.png`], [`${title}, open`, `390x844/${name}-sheet.png`]]);

await sheet("contact-sheet-desktop", 960, 3, at("1440x789", MAIN));
await sheet("contact-sheet-desktop-more", 960, 3, at("1440x789", EXTRA));
await sheet("contact-sheet-mobile", 390, 7, mobile);
await sheet("contact-sheet-mobile-more", 390, 6, at("390x844", EXTRA));
const sizes = ["1280x800", "1440x900", "1920x1080", "1024x768", "768x1024", "430x932", "844x390"];
await sheet("contact-sheet-sizes", 640, 4, sizes.flatMap((size) => ["01-welcome", "03-recommendations", "06-checkout", "09-tracking"].map((n) => [`${size}, ${MAIN[n]}`, `${size}/${n}.png`])));

/** The same moment in the version before (Phase 5A.1). */
const pairs = { "01-welcome": "welcome", "03-recommendations": "recommendations", "04-conversation": "cart", "06-checkout": "checkout", "07-approval": "approval", "08-placed": "placed", "09-tracking": "on-the-way", "12-no-match": "alternatives" }; // prettier-ignore
const compare = (size, more = []) =>
  [...Object.entries(pairs), ...more].flatMap(([after, before]) => {
    const title = MAIN[after.replace("-sheet", "")] + (after.endsWith("-sheet") ? ", open" : "");
    return [[`Before: ${title}`, `before/${size}/${before}.png`], [`After: ${title}`, `${size}/${after}.png`]];
  });
await sheet("before-after-desktop", 1000, 2, compare("1440x900"));
await sheet("before-after-mobile", 390, 6, compare("390x844", [["06-checkout-sheet", "checkout-open"], ["07-approval-sheet", "approval-open"], ["05-cart", "cart-open"]]));
await browser.close();
