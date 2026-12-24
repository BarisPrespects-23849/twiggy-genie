import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer as createPlain, request, type RequestListener, type Server } from "node:http";
import { createServer } from "node:https";
import { tmpdir } from "node:os";
import { join as inside } from "node:path";

import { expect, test, type BrowserContext } from "@playwright/test";

import { db, join, newEmail, one, PASSWORD, type Person } from "./real.ts";

/**
 * The end of a session over https, as on the deployed site. Only there the cookie is `__Host-twiggy`, and only there a
 * browser ignores a Set-Cookie that deletes it without `Secure`: over plain http the same mistake cannot be seen.
 *
 *   browser -> https with a certificate made for this run -> this app's production server -> a door -> backend
 */
const [APP, HTTPS, DOOR] = [3250, 3251, 3252];
const ORIGIN = `https://localhost:${HTTPS}`;

const pass = (port: number): RequestListener => (req, res) => {
  const on = request({ host: port === APP ? "localhost" : "127.0.0.1", port, method: req.method, path: req.url, headers: req.headers }, (answer) => {
    res.writeHead(answer.statusCode!, answer.headers);
    answer.pipe(res);
  });
  on.on("error", () => res.writeHead(502).end());
  req.pipe(on);
};

let door: "open" | "shut" | "silent" = "open";
let app: ChildProcess;
const servers: Server[] = [];

test.use({ baseURL: ORIGIN, ignoreHTTPSErrors: true });
test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  test.setTimeout(60_000);
  const dir = mkdtempSync(inside(tmpdir(), "twiggy-https-"));
  const [key, cert] = [inside(dir, "key.pem"), inside(dir, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  const front = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, pass(APP));
  rmSync(dir, { recursive: true });
  const through = pass(8020);
  const back = createPlain((req, res) => {
    if (door === "open") through(req, res);
    else if (door === "shut") req.socket.destroy();
  });
  servers.push(front as unknown as Server, back);
  await Promise.all([
    new Promise<void>((up) => front.listen(HTTPS, "localhost", up)),
    new Promise<void>((up) => back.listen(DOOR, "127.0.0.1", up)),
  ]);
  app = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "--port", String(APP), "--hostname", "localhost"], {
    env: { ...process.env, TWIGGY_API_URL: `http://127.0.0.1:${DOOR}`, TWIGGY_APP_ORIGIN: ORIGIN, TWIGGY_CLIENT_IP_HEADER: "x-forwarded-for", TWIGGY_PROXY_SECRET: randomBytes(32).toString("hex") },
    stdio: "ignore",
  });
  await expect.poll(() => fetch(`http://localhost:${APP}/login`).then((r) => r.ok, () => false), { timeout: 40_000 }).toBe(true);
});

test.beforeEach(() => void (door = "open"));
test.afterAll(() => {
  app?.kill();
  for (const s of servers) {
    s.close();
    s.closeAllConnections();
  }
});

const names = async (context: BrowserContext) => (await context.cookies()).map((c) => c.name);
const live = (p: Person) => Number(one(`select count(*) from auth_tokens where user_id = '${p.id}' and revoked_at is null`));
const revoke = (p: Person) => db(`update auth_tokens set revoked_at = now() where user_id = '${p.id}'`);

test("logging out removes the cookie from the browser and ends the session", async ({ page, context }) => {
  const person = await join(page, {}, ORIGIN);
  expect(await context.cookies()).toMatchObject([{ name: "__Host-twiggy", secure: true, httpOnly: true, sameSite: "Lax", path: "/" }]);
  await page.goto("/");
  await page.getByRole("button", { name: /^Account of/ }).click();
  await page.getByRole("menuitem", { name: "Log out" }).click();
  await expect(page).toHaveURL(`${ORIGIN}/login`);
  expect(await names(context)).toEqual([]);
  expect(live(person)).toBe(0);
  await page.goto("/orders");
  await expect(page).toHaveURL(/\/login\?next=%2Forders$/);
});

for (const how of ["shut", "silent"] as const) {
  test(`logging out removes the cookie although the backend is ${how}`, async ({ page, context }) => {
    await join(page, {}, ORIGIN);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");
    door = how;
    await page.getByRole("button", { name: /^Account of/ }).click();
    await page.getByRole("menuitem", { name: "Log out" }).click();
    await expect(page.getByText("Logging out")).toBeVisible();
    await expect(page).toHaveURL(`${ORIGIN}/login`, { timeout: 25_000 });
    expect(await names(context)).toEqual([]);
  });
}

test("a session ended elsewhere: opening a page removes the cookie and keeps the way back", async ({ page, context }) => {
  const person = await join(page, {}, ORIGIN);
  revoke(person);
  await page.goto("/orders");
  await expect(page).toHaveURL(`${ORIGIN}/login?ended=1&next=%2Forders`);
  await expect(page.getByText("Log in again to go on")).toBeVisible();
  expect(await names(context)).toEqual([]);
});

test("a session that ends while the app is open: the next request removes the cookie", async ({ page, context }) => {
  const person = await join(page, {}, ORIGIN);
  await page.goto("/");
  await page.getByRole("button", { name: /^Add .* to your cart$/ }).first().waitFor();
  revoke(person);
  await page.getByRole("button", { name: /^Add .* to your cart$/ }).first().click();
  await expect(page).toHaveURL(`${ORIGIN}/login?ended=1`);
  expect(await names(context)).toEqual([]);
});

test("a backend that cannot be asked ends nothing, and no link signs anybody out", async ({ page, context }) => {
  const email = newEmail();
  const person = await join(page, { email }, ORIGIN);
  await page.goto("/session/ended?next=/orders"); // the session still counts
  await expect(page).toHaveURL(`${ORIGIN}/orders`);
  await page.goto("/session/ended?next=https://evil.example");
  await expect(page).toHaveURL(`${ORIGIN}/`);
  door = "shut";
  await page.goto("/session/ended");
  await expect(page).toHaveURL(`${ORIGIN}/login?ended=1`);
  expect(await names(context)).toEqual(["__Host-twiggy"]);
  expect(live(person)).toBe(1);
  door = "open";
  await page.goto("/login");
  await expect(page).toHaveURL(`${ORIGIN}/`);

  // Another site can neither log this browser out nor read anything.
  const foreign = await context.request.post("/session/logout", { headers: { Origin: "https://evil.example" } });
  expect([foreign.status(), foreign.headers()["set-cookie"]]).toEqual([403, undefined]);
  expect(live(person)).toBe(1);

  // Logging in again replaces the session: the old one ends.
  const again = await context.request.post("/session/login", { headers: { Origin: ORIGIN }, data: { email, password: PASSWORD } });
  expect(again.status()).toBe(200);
  expect(live(person)).toBe(1);
  expect(await names(context)).toEqual(["__Host-twiggy"]);
});
