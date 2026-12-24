/**
 * Does the way through our own server hold a reply that takes longer than Genie's 90 seconds, and does every event
 * arrive when it is sent? A stand-in for the backend sends one event a second at first, then only keepalives, then the
 * end. It also writes down what our server passes on. Usage: npm run build && node scripts/check-stream.mjs [seconds]
 */
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { setTimeout as sleep } from "node:timers/promises";

const LONG = Number(process.argv[2] ?? 100) * 1000;
const [API, APP] = [8031, 3231];
const USER = "5d098406-1111-4222-8333-444455556666";
const TOKEN = "t".repeat(43);
const seen = {};
let left = 0;

const api = createServer(async (req, res) => {
  seen[req.url] = req.headers;
  res.on("close", () => res.writableFinished || left++);
  res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
  const began = Date.now();
  const event = (seq) => res.write(`id: ${seq}\nevent: test\ndata: ${JSON.stringify({ seq, sent: Date.now() })}\n\n`);
  for (let i = 1; i <= 5; i++) {
    event(i);
    await sleep(1000);
  }
  while (Date.now() - began < LONG && !res.destroyed) {
    res.write(": keepalive\n\n");
    await sleep(Math.min(10_000, Math.max(0, LONG - (Date.now() - began))));
  }
  event(6);
  res.end();
}).listen(API, "127.0.0.1");

const app = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "--port", String(APP), "--hostname", "localhost"], {
  env: { ...process.env, TWIGGY_API_URL: `http://127.0.0.1:${API}`, TWIGGY_APP_ORIGIN: `http://localhost:${APP}`, TWIGGY_CLIENT_IP_HEADER: "x-forwarded-for", TWIGGY_PROXY_SECRET: "k".repeat(32) },
  stdio: "ignore",
});
const base = `http://localhost:${APP}`;
const headers = { Cookie: `twiggy=${USER}.${TOKEN}`, "X-Twiggy-User": USER, "X-Forwarded-For": "6.6.6.6", "X-Real-IP": "6.6.6.6", "X-Evil": "1", "X-Twiggy-Visitor": "v1;1;6.6.6.6;0", Authorization: "Bearer mine" };
const problems = [];
const check = (ok, what) => {
  console.log(`${ok ? "ok  " : "FAIL"} ${what}`);
  if (!ok) problems.push(what);
};

try {
  for (let i = 0; i < 40; i++) {
    if (await fetch(`${base}/credits`).then((r) => r.ok, () => false)) break;
    await sleep(250);
  }
  const url = `${base}/bff/conversations/${USER}/events?after=0`;

  // A browser that goes away ends the request behind it, so no connection is left over.
  const gone = new AbortController();
  const first = await fetch(url, { headers, signal: gone.signal });
  await first.body.getReader().read();
  gone.abort();
  await sleep(1500);
  check(left === 1, "leaving the page closes the connection to the backend");

  const passed = seen[`/api/conversations/${USER}/events?after=0`];
  check(passed.authorization === `Bearer ${TOKEN}`, "the token comes from the cookie, not from the browser's header");
  const extra = ["x-forwarded-for", "x-real-ip", "x-evil", "cookie", "x-twiggy-user", "x-twiggy-visitor"].filter((h) => h in passed);
  check(extra.length === 0, `no client header is passed on${extra.length ? `: ${extra}` : ""}`);

  const began = Date.now();
  const answer = await fetch(url, { headers });
  const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
  const late = [];
  for (let rest = ""; ; ) {
    const { done, value } = await reader.read();
    if (done) break;
    const parts = (rest + value).split("\n\n");
    rest = parts.pop();
    for (const p of parts) if (p.includes("data: ")) late.push(Date.now() - JSON.parse(p.split("data: ")[1]).sent);
  }
  const took = Date.now() - began;
  check(late.length === 6, `all 6 events came (${late.length})`);
  check(Math.max(...late) < 250, `each within 250 ms of being sent (slowest ${Math.max(...late)} ms)`);
  check(took >= LONG, `the stream stayed open for ${(took / 1000).toFixed(1)} s`);
} finally {
  app.kill();
  api.close();
  api.closeAllConnections();
}
process.exit(problems.length ? 1 : 0);
