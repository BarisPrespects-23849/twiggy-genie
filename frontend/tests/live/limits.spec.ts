import { spawn, type ChildProcess } from "node:child_process";
import { createHmac, randomBytes } from "node:crypto";
import { createServer, request, type Server } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test } from "@playwright/test";

import { newEmail, PASSWORD } from "./real.ts";

/**
 * The log-in limit along the whole deployed way, on this machine:
 *
 *   visitor -> [Vercel's edge] -> this app's production server -> [Railway's edge] -> backend
 *
 * The two in brackets are stand-ins that do what the hosts document: Vercel writes X-Forwarded-For and Railway writes
 * X-Real-IP over whatever was sent. Everything else is real. Only the limit is lower than the usual 20, to be quick.
 */
const LIMIT = 5;
const [API, APP] = [8040, 3240];
const ORIGIN = `http://localhost:${APP}`;
const SECRET = randomBytes(32).toString("hex");
const WEB_SERVER = "198.51.100.200"; // what Railway sees of Vercel

const started: ChildProcess[] = [];
const edges: Server[] = [];
let toBackend = "";

/** A host's edge as one client sees it: passes everything on, and writes that client's address over the header. */
async function edge(port: number, header: string, address: string): Promise<string> {
  const server = createServer((req, res) => {
    const headers = { ...req.headers, [header]: address };
    const on = request({ host: port === APP ? "localhost" : "127.0.0.1", port, method: req.method, path: req.url, headers }, (answer) => {
      res.writeHead(answer.statusCode!, answer.headers);
      answer.pipe(res);
    });
    on.on("error", () => res.writeHead(502).end());
    req.pipe(on);
  });
  await new Promise<void>((up) => server.listen(0, "127.0.0.1", up));
  edges.push(server);
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}
const visitor = (address: string) => edge(APP, "x-forwarded-for", address);
const direct = (address: string) => edge(API, "x-real-ip", address);

const post = async (url: string, body: unknown, headers: Record<string, string> = {}) =>
  (await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", Origin: ORIGIN, ...headers }, body: JSON.stringify(body) })).status;
const wrong = { email: "nobody-here@example.com", password: "wrong-password" };
const person = () => ({
  email: newEmail(), password: PASSWORD, display_name: "Asha", diet: "veg", allergens: [], default_budget: 500,
  address: { label: "Home", line1: "1 Test Road", city: "Bengaluru" },
});
const tries = async (n: number, one: (i: number) => Promise<number>) => {
  const codes: number[] = [];
  for (let i = 0; i < n; i++) codes.push(await one(i));
  return codes;
};
const used = [...Array<number>(LIMIT).fill(401), 429, 429];

async function up(url: string) {
  await expect.poll(() => fetch(url).then((r) => r.ok, () => false), { timeout: 60_000 }).toBe(true);
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  test.setTimeout(90_000);
  // Python directly, not through uv, so that stopping it stops the backend and not only its starter.
  started.push(
    spawn(".venv/bin/python", ["-m", "scripts.web_stack", "--db", "twiggy_web_test", "--port", String(API), "--auth-limit", String(LIMIT)], {
      cwd: "../backend",
      env: { ...process.env, WEB_PROXY_SECRET: SECRET, CLIENT_IP_HEADER: "X-Real-IP" },
      stdio: "ignore",
    }),
  );
  toBackend = await direct(WEB_SERVER);
  started.push(
    spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "--port", String(APP), "--hostname", "localhost"], {
      env: { ...process.env, TWIGGY_API_URL: toBackend, TWIGGY_APP_ORIGIN: ORIGIN, TWIGGY_CLIENT_IP_HEADER: "x-forwarded-for", TWIGGY_PROXY_SECRET: SECRET },
      stdio: "ignore",
    }),
  );
  await Promise.all([up(`http://127.0.0.1:${API}/ready`), up(`${ORIGIN}/login`)]);
});

test.afterAll(() => {
  for (const p of started) p.kill();
  for (const s of edges) {
    s.close();
    s.closeAllConnections();
  }
});

test("one visitor uses up the tries, another signs up and logs in", async () => {
  const [a, b] = [await visitor("203.0.113.1"), await visitor("203.0.113.2")];
  expect(await tries(7, () => post(`${a}/session/login`, wrong))).toEqual(used);
  const someone = person();
  expect(await post(`${a}/session/signup`, someone)).toBe(429); // one limit for both
  expect(await post(`${b}/session/signup`, someone)).toBe(200);
  expect(await post(`${b}/session/login`, { email: someone.email, password: PASSWORD })).toBe(200);
});

test("a visitor who invents addresses is still one visitor", async () => {
  const at = await visitor("203.0.113.3");
  const forged = (i: number) => {
    const ip = `203.0.113.${100 + i}`;
    return { "X-Forwarded-For": ip, "X-Real-IP": ip, "X-Vercel-Forwarded-For": ip, Forwarded: `for=${ip}`, "X-Twiggy-Visitor": `v1;${Math.floor(Date.now() / 1000)};${ip};${"0".repeat(64)}` };
  };
  expect(await tries(7, (i) => post(`${at}/session/login`, wrong, forged(i)))).toEqual(used);
});

test("somebody who calls the backend directly can't pretend to be the web server", async () => {
  const at = await direct("192.0.2.66");
  const sign = (secret: string, ip: string, seconds = Math.floor(Date.now() / 1000)) =>
    `v1;${seconds};${ip};${createHmac("sha256", secret).update(`v1\n${seconds}\nPOST\n/api/auth/login\n${ip}`).digest("hex")}`;
  const headers: Record<string, string>[] = [
    {},
    { "X-Twiggy-Visitor": sign("guess".repeat(8), "203.0.113.20") },
    { "X-Twiggy-Visitor": sign(SECRET, "203.0.113.21", 1_700_000_000) }, // a real one, caught long ago
    { "X-Real-IP": "203.0.113.22", "X-Forwarded-For": "203.0.113.22" },
    { "X-Twiggy-Visitor": "203.0.113.23" },
    { "X-Twiggy-Visitor": sign("", "203.0.113.24") },
    {},
  ];
  expect(await tries(7, (i) => post(`${at}/api/auth/login`, wrong, headers[i]))).toEqual(used);
  // It cost nobody else anything: not the visitors it named, not the web server itself.
  expect(await post(`${await visitor("203.0.113.20")}/session/login`, wrong)).toBe(401);
  expect(await post(`${toBackend}/api/auth/login`, wrong)).toBe(401);
  // The graders' own way in has its own limit and isn't touched.
  expect(await post(`${at}/api/eval/token`, { diet: "veg", city: "Pune" })).toBe(200);
});

test("in the browser: one person is told to wait, the next one gets in", async ({ browser }) => {
  // The browser goes straight to the app here, so it brings the header that Vercel would write.
  const from = (address: string) => browser.newPage({ baseURL: ORIGIN, extraHTTPHeaders: { "X-Forwarded-For": address } });
  const someone = person();
  expect(await post(`${await visitor("203.0.113.30")}/session/signup`, someone)).toBe(200);
  const [first, second] = [await from("203.0.113.31"), await from("203.0.113.32")];
  for (const page of [first, second]) {
    await page.goto("/login");
    await page.getByLabel("Email").fill(someone.email);
    await page.getByLabel("Password").fill(page === first ? "wrong-password" : PASSWORD);
  }
  for (let i = 0; i <= LIMIT; i++) {
    const answered = first.waitForResponse("**/session/login");
    await first.getByRole("button", { name: "Log in" }).click();
    expect((await answered).status()).toBe(i < LIMIT ? 401 : 429);
  }
  await expect(first.getByText(/Wait a minute/)).toBeVisible();

  await second.getByRole("button", { name: "Log in" }).click();
  await expect(second.getByRole("heading", { level: 1 })).toContainText("Asha");
  await second.reload(); // the session is as good as any other
  await expect(second.getByRole("heading", { level: 1 })).toContainText("Asha");
  await first.close();
  await second.close();
});
