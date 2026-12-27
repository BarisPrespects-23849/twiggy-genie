import assert from "node:assert/strict";
import { test } from "node:test";

import { readConfig } from "./config.ts";
import { MAX_BODY, readJsonBody, sameOrigin } from "./guard.ts";
import { resolve } from "./routes.ts";
import { cookieName, cookieOptions, cookieValue, goneCookie, readSession, safeNext } from "./session.ts";
import { signVisitor, visitorAddress } from "./visitor.ts";

const ID = "5d098406-1111-4222-8333-444455556666";
const to = (method: string, url: string) => {
  const { pathname, searchParams } = new URL(url, "http://localhost:3000");
  return resolve(method, pathname, searchParams)?.target ?? null;
};

const SECRET = "k".repeat(32);
const WHO = { TWIGGY_CLIENT_IP_HEADER: "X-Forwarded-For", TWIGGY_PROXY_SECRET: SECRET };

test("a production server without its variables answers nothing", () => {
  assert.throws(() => readConfig({ NODE_ENV: "production" }), /TWIGGY_API_URL/);
  assert.throws(() => readConfig({ NODE_ENV: "production", TWIGGY_API_URL: "https://api.example.com" }), /TWIGGY_APP_ORIGIN/);
  assert.throws(() => readConfig({ TWIGGY_API_URL: "http://api.example.com" }), /https/);
  assert.throws(() => readConfig({ TWIGGY_API_URL: "https://user:pw@api.example.com" }), /origin only/);
  assert.throws(() => readConfig({ TWIGGY_API_URL: "https://api.example.com/v1" }), /origin only/);
  assert.deepEqual(readConfig({ NODE_ENV: "production", TWIGGY_API_URL: "https://api.example.com/", TWIGGY_APP_ORIGIN: "https://twiggy.example.com", ...WHO }), {
    api: "https://api.example.com",
    origin: "https://twiggy.example.com",
    secure: true,
    visitors: { header: "x-forwarded-for", secret: SECRET },
  });
});

test("a server that could not tell its visitors apart does not start, and says why without the secret", () => {
  const live = { NODE_ENV: "production", TWIGGY_API_URL: "https://api.example.com", TWIGGY_APP_ORIGIN: "https://twiggy.example.com" };
  assert.throws(() => readConfig(live), /TWIGGY_CLIENT_IP_HEADER/);
  assert.throws(() => readConfig({ ...live, ...WHO, TWIGGY_CLIENT_IP_HEADER: "x-anything" }), /TWIGGY_CLIENT_IP_HEADER/);
  assert.throws(() => readConfig({ ...live, ...WHO, TWIGGY_PROXY_SECRET: undefined }), /TWIGGY_PROXY_SECRET/);
  assert.throws(() => readConfig({ ...live, ...WHO, TWIGGY_PROXY_SECRET: "too-short" }), (e: Error) => /at least 32/.test(e.message) && !e.message.includes("too-short"));
  assert.throws(() => readConfig({ TWIGGY_CLIENT_IP_HEADER: "x-real-ip" }), /TWIGGY_PROXY_SECRET/); // half of it, on this machine
  assert.equal(readConfig({}).visitors, null);
});

test("the visitor's address is signed exactly as the backend checks it", () => {
  // The same example as in backend/tests/test_visitor.py.
  assert.equal(
    signVisitor(SECRET, "POST", "/api/auth/login", "203.0.113.7", 1_800_000_000_999),
    "v1;1800000000;203.0.113.7;2ecdfa93a37774bc993680710b12ef5bf8c6086fc8d946120febacb80ad09d37",
  );
});

test("an address counts only if the host wrote exactly one", () => {
  const from = (value: string) => visitorAddress(new Headers({ "X-Forwarded-For": value }), "x-forwarded-for");
  assert.equal(from(" 203.0.113.7 "), "203.0.113.7");
  assert.equal(from("2001:db8::7"), "2001:db8::7");
  for (const bad of ["6.6.6.6, 203.0.113.7", "", "unknown", "203.0.113.7:4711", "fe80::1%en0", "1.2.3"]) assert.equal(from(bad), null, bad);
  assert.equal(visitorAddress(new Headers({ "X-Real-IP": "6.6.6.6" }), "x-forwarded-for"), null);
});

test("the paths the app needs are passed on", () => {
  assert.equal(to("GET", "/bff/me"), "/api/me");
  assert.equal(to("GET", "/bff/me/right-now"), "/api/me/right-now");
  assert.equal(to("GET", "/bff/me/right-now?city=Pune"), null); // only the server knows whose city it is
  assert.equal(to("GET", "/bff/orders/events"), "/api/orders/events");
  assert.equal(to("GET", `/bff/orders/events?user=${ID}`), null);
  assert.equal(to("POST", "/bff/orders/events"), null);
  assert.equal(to("GET", `/bff/conversations/${ID}/events?after=12`), `/api/conversations/${ID}/events?after=12`);
  assert.equal(to("DELETE", "/bff/cart/items/D0001?expected_version=3"), "/api/cart/items/D0001?expected_version=3");
  assert.equal(to("DELETE", "/bff/chat/restrictions?allergen=tree_nut"), "/api/chat/restrictions?allergen=tree_nut");
  assert.equal(to("DELETE", "/bff/cart/constraints?limit=max_total"), "/api/cart/constraints?limit=max_total");
});

test("nothing else is, however it is written", () => {
  for (const [method, path] of [
    ["POST", "/bff/me/tokens"],
    ["GET", "/bff/me/tokens"],
    ["POST", "/bff/auth/login"],
    ["POST", "/bff/eval/token"],
    ["POST", "/bff/checkout/place"],
    ["POST", "/bff/checkout/approve"],
    ["POST", "/bff/mcp"],
    ["GET", "/bff/docs"],
    ["GET", "/bff/me/../eval/token"],
    ["POST", "/bff/me/%2e%2e/eval/token"],
    ["GET", "/bff//me"],
    ["GET", "/bff/me/"],
    ["GET", "/bff/orders/123"],
    ["PUT", "/bff/me/profile"],
    ["DELETE", "/bff/cart"],
    // Dropping what is not on the list could widen a request, so it is refused instead.
    ["DELETE", "/bff/cart/constraints?all=true"],
    ["DELETE", "/bff/cart/constraints?limit=max_total&allergen=all"],
    ["DELETE", "/bff/chat/restrictions?all=true"],
    ["GET", "/bff/orders?user_id=1"],
  ] as const) assert.equal(to(method, path), null, `${method} ${path}`);
});

test("only this app's own pages may ask for a change", () => {
  const app = "http://localhost:3000";
  const h = (o: Record<string, string>) => new Headers(o);
  assert.equal(sameOrigin("POST", h({ origin: app, "sec-fetch-site": "same-origin" }), app), true);
  assert.equal(sameOrigin("GET", h({ "sec-fetch-site": "same-origin" }), app), true);
  assert.equal(sameOrigin("POST", h({}), app), false);
  assert.equal(sameOrigin("POST", h({ origin: "null" }), app), false);
  assert.equal(sameOrigin("POST", h({ origin: "http://localhost:3000.evil.example" }), app), false);
  assert.equal(sameOrigin("GET", h({ "sec-fetch-site": "cross-site" }), app), false);
  assert.equal(sameOrigin("POST", h({ origin: app, "sec-fetch-site": "same-site" }), app), false);
});

test("a body must be JSON by its type and may not be long", async () => {
  const send = (body: string, type = "application/json") => readJsonBody(new Request("http://x/", { method: "POST", body, headers: { "Content-Type": type } }));
  assert.equal(await send('{"a":"é"}'), '{"a":"é"}');
  assert.equal(await send("a=1", "application/x-www-form-urlencoded"), null); // what a foreign form could send
  assert.equal(await send("{}", "text/plain"), null);
  assert.equal(await send("x".repeat(MAX_BODY + 1)), null);
  assert.equal(await readJsonBody(new Request("http://x/")), "");
  assert.equal(await readJsonBody(new Request("http://x/", { method: "DELETE", body: new Blob([]).stream(), duplex: "half" } as RequestInit)), "");
});

test("the session cookie: closed to scripts, bound to this host over https, and read strictly", () => {
  const token = "a".repeat(43);
  assert.deepEqual(readSession(cookieValue({ userId: ID, token })), { userId: ID, token });
  for (const bad of [undefined, "", token, `${ID}.short`, `${ID}.${token}; x`, `${ID}.${token}\r\nX: y`]) assert.equal(readSession(bad), null);
  assert.equal(cookieName(true), "__Host-twiggy");
  const options = cookieOptions(true, new Date());
  assert.deepEqual([options.httpOnly, options.secure, options.sameSite, options.path], [true, true, "lax", "/"]);
  // Deleting needs the same attributes: a browser ignores a __Host- cookie without them (tests/live/session.spec.ts).
  assert.deepEqual(goneCookie(true), { ...options, expires: new Date(0) });
});

test("after the log-in only a page of this app comes next", () => {
  assert.equal(safeNext(`/c/${ID}`), `/c/${ID}`);
  assert.equal(safeNext("/orders"), "/orders");
  for (const bad of ["https://evil.example", "//evil.example", "/\\evil.example", "/orders/../login", "javascript:alert(1)", ["/orders"], undefined]) assert.equal(safeNext(bad), "/");
});
