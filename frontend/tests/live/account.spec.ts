import { expect, test, type APIResponse } from "@playwright/test";

import { visit } from "../helpers.ts";
import { ask, db, join, newEmail, one, PASSWORD, start, talk, tell, type, type Person } from "./real.ts";

test("sign up, log out, log in again; the token never reaches the page", async ({ page, context }) => {
  const seen: string[] = [];
  page.on("response", async (r) => {
    if (r.url().includes("/session/") || r.url().includes("/bff/me")) seen.push(await r.text().catch(() => ""));
  });
  const email = newEmail();
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Your name").fill("Meera");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByText("Vegetarian and egg", { exact: true }).click();
  await page.getByText("shellfish").click();
  await page.getByLabel("Something else").fill("Sesame");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: "₹800" }).click();
  await page.getByLabel("Address", { exact: true }).fill("4 Hill Road");
  await page.getByLabel("City").selectOption("Mumbai");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Meera");
  const [row] = db(`select p.diet, p.allergens, p.extra_allergens, p.default_budget, a.city from users u join user_profiles p on p.user_id = u.id join addresses a on a.user_id = u.id where u.email = '${email}'`);
  expect(row).toEqual(["eggetarian", "{shellfish}", "{sesame}", "800", "Mumbai"]);

  const [cookie] = await context.cookies();
  expect(cookie).toMatchObject({ name: "twiggy", httpOnly: true, sameSite: "Lax", path: "/" });
  const token = cookie!.value.split(".")[1]!;
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.join()).not.toContain(token);
  expect(await page.content()).not.toContain(token);
  expect(await page.evaluate(() => document.cookie + JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain(token);

  await page.getByRole("button", { name: /^Account of/ }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  expect(await context.cookies()).toEqual([]);
  expect(one(`select count(*) from auth_tokens t join users u on u.id = t.user_id where u.email = '${email}' and t.revoked_at is null`)).toBe("0");

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("wrong password");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Meera");
});

test("sign-up says what is wrong: a taken address, a bad one, nothing chosen", async ({ page, browser }) => {
  const { email } = await join(page);
  const other = await (await browser.newContext()).newPage();
  await other.goto("/signup");
  await other.getByRole("button", { name: "Create account" }).click();
  await expect(other).toHaveURL(/\/signup$/); // the browser itself asks for the missing fields
  const fill = async (address: string) => {
    await other.getByLabel("Your name").fill("Ravi");
    await other.getByLabel("Email").fill(address);
    await other.getByLabel("Password").fill(PASSWORD);
    await other.getByText("Jain", { exact: true }).click();
    await other.getByLabel("Address", { exact: true }).fill("x");
    await other.getByLabel("City").selectOption("Pune");
    await other.getByRole("button", { name: "Create account" }).click();
  };
  await fill(email);
  await expect(other.getByText("An account with this email already exists.")).toBeVisible();
  await fill("someone@localhost");
  await expect(other.getByText("Check the marked fields.")).toBeVisible();
  await expect(other.getByLabel("Email")).toHaveAttribute("aria-invalid", "true");
});

test("too many tries are explained", async ({ page }) => {
  await page.route("**/session/login", (r) => r.fulfill({ status: 429, json: { error: { code: "RATE_LIMITED", message: "x" } } }));
  await page.goto("/login");
  await page.getByLabel("Email").fill("a@example.com");
  await page.getByLabel("Password").fill("whatever");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByText(/Wait a minute/)).toBeVisible();
});

test("a page that needs a log-in comes back after it", async ({ page, context }) => {
  const { email } = await join(page);
  await context.clearCookies();
  await page.goto("/orders");
  await expect(page).toHaveURL(/\/login\?next=%2Forders$/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Orders" })).toBeVisible();
});

test("a session that runs out leads to the log-in, and the unsent words wait there", async ({ page }) => {
  const person = await start(page);
  await tell(page, "one gulab jamun please");
  const url = page.url();
  db(`update auth_tokens set created_at = now() - interval '2 hours', expires_at = now() - interval '1 minute' where user_id = '${person.id}'`);
  await type(page, "make it two");
  await expect(page.getByText("Log in again to go on")).toBeVisible();
  await page.getByLabel("Email").fill(person.email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(url);
  await expect(page.getByRole("textbox", { name: "Message Genie" })).toHaveValue("make it two");
  expect(one(`select count(*) from conversation_turns where user_id = '${person.id}'`)).toBe("1");
});

test("two people never see each other's data", async ({ page, browser }) => {
  const a = await start(page, { name: "Asha" });
  await tell(page, "one gulab jamun please");
  const conversation = talk(page);
  const other = await (await browser.newContext()).newPage();
  const b = await start(other, { name: "Bela", diet: "nonveg" });
  await other.goto(`/c/${conversation}`);
  await expect(other.getByRole("heading", { name: "This conversation is gone" })).toBeVisible();
  await expect(other.getByText("gulab jamun")).toHaveCount(0);
  for (const [method, path, body] of [
    ["GET", `conversations/${conversation}`],
    ["GET", `conversations/${conversation}/events?after=0`],
    ["DELETE", `conversations/${conversation}`],
    ["POST", `conversations/${conversation}/messages`, { client_message_id: "aaaaaaaaaaaa", text: "yes", in_reply_to: null }],
  ] as const) expect((await ask(other, b, method, path, body)).status, `${method} ${path}`).toBe(404);
  expect((await ask(other, b, "GET", "cart")).body.items).toEqual([]);
  expect(one(`select user_id from conversations where id = '${conversation}'`)).toBe(a.id);
});

test("the first answers in a page belong to who asked, also when two people ask at the same time", async ({ page, browser }) => {
  const other = await (await browser.newContext({ baseURL: "http://localhost:3200" })).newPage();
  const [a, b] = [await start(page, { name: "Asha" }), await start(other, { name: "Bela", city: "Mumbai" })];
  await tell(page, "one gulab jamun please"); // a conversation and a cart that only one of them has
  const conversation = talk(page);
  // Four at once: about 50 requests in one moment would stop the backend, which is another matter (docs/frontend-performance.md).
  const asked: { mine: Person; answer: APIResponse }[] = [];
  for (let round = 0; round < 6; round++) asked.push(...(await Promise.all([page, other, page, other].map(async (p) => ({ mine: p === page ? a : b, answer: await p.request.get("/") })))));
  for (const { mine, answer } of asked) {
    const text = await answer.text();
    const theirs = mine === a ? b : a;
    expect([text.includes(mine.id), text.includes(mine.email), text.includes(theirs.id), text.includes(theirs.email), text.includes(conversation)]).toEqual([true, true, false, false, mine === a]);
    expect(answer.headers()["cache-control"]).toMatch(/private.*no-store/);
  }
  expect((await ask(page, a, "GET", "cart")).status).toBe(200);
  for (const [path, id] of [["cart", a.id], ["me", a.id]]) {
    const kept = await page.evaluate(async ([path, id]) => (await fetch(`/bff/${path}`, { headers: { "X-Twiggy-User": id! } })).headers.get("Cache-Control"), [path, id]);
    expect(kept).toBe("no-store");
  }
});

test("a log-out ends every tab at once, and nothing comes back with the back button", async ({ page, context }) => {
  await start(page);
  await tell(page, "one gulab jamun please");
  const second = await context.newPage();
  await second.goto("/");
  await second.getByRole("button", { name: /^Account of/ }).click();
  await second.getByRole("menuitem", { name: "Log out" }).click();
  await expect(second).toHaveURL(/\/login$/);
  await expect(page).toHaveURL(/\/login\?ended=1/); // nobody touched it
  for (const tab of [page, second]) {
    await tab.goBack();
    await expect(tab.getByRole("button", { name: "Log in" })).toBeVisible();
    await expect(tab.getByText(/gulab jamun/i)).toHaveCount(0);
  }
});

test("a tab left open cannot act for the person who signed in after it", async ({ page, context }) => {
  const a = await start(page, { name: "Asha" });
  const second = await context.newPage();
  await join(second, { name: "Bela" }); // the same browser, another person
  const answer = await ask(page, a, "POST", "cart/items", { dish_id: "D0001", quantity: 1 });
  expect([answer.status, answer.body.error.code]).toEqual([409, "SESSION_CHANGED"]);
  await page.getByRole("button", { name: /^Add .* to your cart$/ }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Bela");
  expect(db(`select 1 from cart_items i join carts c on c.id = i.cart_id where c.user_id = '${a.id}'`)).toEqual([]);
});

test("the way to the backend is narrow", async ({ page, request }) => {
  const a = await start(page);
  expect((await request.get("/bff/me")).status()).toBe(401);
  for (const path of ["me/tokens", "checkout/place", "checkout/approve", "eval/token", "auth/login"]) expect((await ask(page, a, "POST", path, {})).status, path).toBe(404);
  const { cookies } = await page.context().storageState();
  const cookie = `${cookies[0]!.name}=${cookies[0]!.value}`;
  const patch = (headers: Record<string, string>) => request.fetch("/bff/me/profile", { method: "PATCH", headers: { Cookie: cookie, "X-Twiggy-User": a.id, ...headers }, data: { diet: "nonveg" } });
  expect((await patch({ Origin: "https://evil.example" })).status()).toBe(403);
  expect((await patch({})).status()).toBe(403);
  expect((await patch({ Origin: "http://localhost:3200", "X-Twiggy-User": "x" })).status()).toBe(409);
  expect(one(`select diet from user_profiles where user_id = '${a.id}'`)).toBe("veg");
  expect((await request.get("/prototype")).status()).toBe(404);
});

test("preferences and addresses are the server's; a chat's allergy is listed and can be ended", async ({ page }) => {
  const a = await start(page, { allergens: ["peanut", "sesame"] });
  await visit(page, "Preferences");
  await page.getByText("dairy", { exact: true }).click();
  await page.getByRole("button", { name: "Save preferences" }).click();
  await expect(page.getByText("Preferences saved.")).toBeVisible();
  expect(db(`select allergens, extra_allergens from user_profiles where user_id = '${a.id}'`)).toEqual([["{dairy,peanut}", "{sesame}"]]);
  await expect(page.getByText("Preferences saved.")).toHaveCount(0, { timeout: 9000 }); // and it goes by itself

  await page.getByRole("button", { name: "Add an address" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Work");
  await dialog.getByLabel("Address", { exact: true }).fill("9 Office Lane");
  await dialog.getByLabel("City").selectOption("Chennai");
  await dialog.getByRole("button", { name: "Deliver here from now on" }).click();
  await expect(page.getByRole("button", { name: /Work, 9 Office Lane/ })).toBeVisible();
  expect(one(`select city from addresses where user_id = '${a.id}' and is_default`)).toBe("Chennai");

  await page.getByRole("button", { name: "New conversation" }).locator("visible=true").click();
  await tell(page, "Chinese food, I am allergic to soy");
  expect(one(`select allergens from chat_restrictions where user_id = '${a.id}'`)).toContain("soy");
  await visit(page, "Preferences");
  await page.getByRole("button", { name: "Stop avoiding soy" }).click();
  await expect(page.getByText("Genie no longer avoids soy.")).toBeVisible();
  expect(one(`select allergens from chat_restrictions where user_id = '${a.id}'`)).not.toContain("soy");
  expect(one(`select allergens from user_profiles where user_id = '${a.id}'`)).toBe("{dairy,peanut}");
});
