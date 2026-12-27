import assert from "node:assert/strict";
import { afterEach, test, type TestContext } from "node:test";

import { streams } from "../../fixtures/screens.ts";
import { decide } from "../chat/decision.ts";
import { foldEvents } from "../chat/reducer.ts";
import type { CartOut, ForYou, Me, Order, RightNow } from "../contracts/rest.ts";
import { bringBack, draftKey, dropOthers, rejoin } from "./draft.ts";
import { found, searches, type First } from "./first.ts";
import { type Browser, LiveStore } from "./store.ts";
import { firstToTell, forgetTold, isNew } from "./told.ts";

const [A, B] = ["5d098406-1111-4222-8333-444455556666", "5d098406-1111-4222-8333-444455557777"];
const { dinner } = streams;
const talk = dinner.filter((e) => e.turn_id === dinner[0]!.turn_id);
const wire = (events: typeof talk) => events.map((e) => `id: ${e.seq}\nevent: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`).join("");
const me = { id: "u", profile: { diet: "veg", allergens: [], extra_allergens: [], default_budget: 500 }, default_address: null } as unknown as Me;
const cart = (version: number, quantity: number): CartOut => ({
  version,
  restaurant: quantity ? { id: "R", name: "Cafe" } : null,
  items: quantity ? [{ dish: { id: "D", name: "Idli", price: 100, veg_type: "veg", allergens: [] } as unknown as CartOut["items"][0]["dish"], quantity, unit_price: 100, line_total: 100 * quantity, problems: [] }] : [],
  spending: { total: 100 * quantity },
  eta_minutes: 20,
  constraints: { diet: null, avoid_allergens: [], avoid_other: [], max_total: null, max_total_exclusive: false, max_eta_minutes: null, max_spice: null },
  checkout: { ready: true, blocking: [], confirmations_required: [] },
  last_action: null,
});

/** A store on a server that answers with `on`, after `ms`. Everything asked is written down. */
function open(path: string, on: (call: string, body: unknown, init: RequestInit) => unknown, first: Partial<First> = {}, tell: Browser["firstToTell"] = () => Promise.resolve(true), who = me) {
  const asked: string[] = [];
  let key: string | null = null;
  let told = 0;
  const left: string[] = [];
  const drafts: (string | null)[] = [];
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const body = init.body ? (JSON.parse(init.body as string) as unknown) : undefined;
    const call = `${init.method} ${url.replace("/bff/", "")}`;
    asked.push(call);
    const its = new Headers(init.headers).get("Idempotency-Key");
    await new Promise((r) => setTimeout(r, 5));
    if (init.signal?.aborted) throw new Error("aborted");
    key = its;
    const answer = await on(call, body, init);
    if (answer instanceof Response) return answer;
    if (answer !== undefined) return Response.json(answer);
    if (call.includes("/events?after=")) return new Response(wire(talk.filter((e) => e.seq > Number(call.split("after=")[1]))));
    if (call.includes("?limit=1")) return Response.json({ id: A, last_seq: talk.at(-1)!.seq, running_turn_id: null, awaiting_reply_to: null });
    if (call.startsWith("GET cart")) return Response.json(cart(1, 0));
    if (call.includes("conversations")) return Response.json({ conversations: [] });
    if (call === "GET orders/events") return Response.json({ error: { code: "NOT_FOUND", message: "Order not found." } }, { status: 404 }); // a server without it
    if (call.includes("orders")) return Response.json({ orders: [], next_cursor: null });
    if (call.includes("restrictions")) return Response.json({ allergens: [], diet: null });
    return Response.json({ dishes: [], restaurants: [] });
  }) as typeof fetch;
  let here = path;
  let seen = true;
  const store = new LiveStore(who, { path: () => here, push: (to) => ((here = to), store.visit(to)), leave: (url) => void left.push(url), online: () => true, visible: () => seen, tell: () => told++, draft: (text) => void drafts.push(text), firstToTell: tell }, first);
  const go = (to: string) => ((here = to), store.visit(to));
  const until = async (what: () => boolean) => {
    for (let i = 0; i < 400 && !what(); i++) await new Promise((r) => setTimeout(r, 5));
    assert.ok(what(), "it never came to that");
  };
  running.push(store);
  return { store, asked, go, until, left, drafts, told: () => told, key: () => key, look: (at: boolean) => void (seen = at) };
}
const running: LiveStore[] = [];
const real = globalThis.fetch;
afterEach(() => {
  for (const s of running.splice(0)) s.stop();
  globalThis.fetch = real;
});

test("opening a conversation asks for its events, its state and the cart at once, and for nothing else", async () => {
  const t = open("/", () => undefined);
  t.store.start();
  await t.until(() => t.store.getSnapshot().quick !== null && t.store.getSnapshot().rated !== null);
  t.asked.length = 0;
  t.go(`/c/${A}`);
  assert.deepEqual([...t.asked].sort(), [`GET cart`, `GET conversations/${A}/events?after=0`, `GET conversations/${A}?limit=1`]);
  assert.deepEqual(t.store.chat().turns, []); // nothing of it before all of it is there
  await t.until(() => t.store.getSnapshot().ready);
  assert.deepEqual(t.store.chat().turns, foldEvents(talk).turns);
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(t.asked.length, 3);
});

test("going back shows a conversation as it was left, checks it, and asks only for what is new", async () => {
  const t = open(`/c/${A}`, () => undefined);
  t.store.start();
  await t.until(() => t.store.getSnapshot().ready);
  t.go("/");
  t.asked.length = 0;
  t.go(`/c/${A}`);
  assert.equal(t.store.getSnapshot().ready, false); // so nothing in it can be pressed yet
  assert.equal(t.store.link.getSnapshot().kept, true);
  assert.equal(t.store.chat().turns.length, foldEvents(talk).turns.length);
  assert.ok(t.asked.includes(`GET conversations/${A}/events?after=${talk.at(-1)!.seq}`));
  await t.until(() => t.store.getSnapshot().ready);
  await t.store.deleteConversation(A);
  t.go(`/c/${A}`);
  assert.equal(t.store.link.getSnapshot().kept, false);
});

test("a question that was closed elsewhere is closed before a remembered conversation can be used again", async () => {
  const asking = dinner.findIndex((e) => e.type === "confirmation.requested");
  assert.ok(asking > 0);
  const turn = dinner.filter((e) => e.seq <= dinner.filter((x) => x.turn_id === dinner[asking]!.turn_id).at(-1)!.seq);
  const seq = turn.at(-1)!.seq;
  const prompt = foldEvents(turn).promptId;
  assert.ok(prompt);
  let waiting: string | null = prompt;
  const its = foldEvents(turn).cart!;
  const t = open(`/c/${B}`, (call) => {
    if (call.includes("/events?after=")) return new Response(wire(turn.filter((e) => e.seq > Number(call.split("after=")[1]))));
    if (call.includes(`${B}?limit=1`)) return { id: B, last_seq: seq, running_turn_id: null, awaiting_reply_to: waiting };
    if (call === "GET cart") return { ...cart(its.cart_version, 1) };
    return undefined;
  });
  t.store.start();
  await t.until(() => t.store.getSnapshot().ready);
  assert.equal(t.store.chat().promptId, prompt);
  t.go("/");
  waiting = null;
  t.go(`/c/${B}`);
  let first: string | null | undefined; // the question at the first moment it could be answered
  const stop = t.store.subscribe(() => {
    if (first === undefined && t.store.getSnapshot().ready) first = t.store.chat().promptId;
  });
  await t.until(() => t.store.getSnapshot().ready);
  stop();
  assert.equal(first, null);
  assert.equal(t.store.chat().promptId, null);
  const decision = decide(t.store.chat(), Date.now());
  assert.ok(!decision || !("promptId" in decision)); // no button left
});

test("quick presses on a number: the last one counts, one request at a time, and the total stays the server's", async () => {
  const bodies: unknown[] = [];
  let version = 1;
  const t = open("/", (call, body) => {
    if (call === "GET cart") return cart(version, 1);
    if (!call.startsWith("PATCH")) return undefined;
    bodies.push(body);
    return cart(++version, (body as { quantity: number }).quantity);
  });
  t.store.start();
  await t.until(() => t.store.chat().cart?.items[0]?.quantity === 1);
  const done = t.store.setQuantity("D", 2);
  void t.store.setQuantity("D", 3);
  void t.store.setQuantity("D", 4);
  void t.store.setQuantity("other", 9); // another dish waits its turn, as before
  const { saving, wanted } = t.store.getSnapshot();
  assert.deepEqual([saving, wanted], [true, { dishId: "D", quantity: 4 }]);
  assert.equal(t.store.chat().cart!.total, 100);
  await done;
  assert.deepEqual(bodies, [{ quantity: 2, expected_version: 1 }, { quantity: 4, expected_version: 2 }]);
  assert.deepEqual([t.store.getSnapshot().saving, t.store.getSnapshot().wanted, t.store.chat().cart!.total], [false, null, 400]);
});

test("a number the server refuses goes back, and what was pressed meanwhile is not sent", async () => {
  let tries = 0;
  const t = open("/", (call) => {
    if (call === "GET cart") return cart(1, 1);
    if (!call.startsWith("PATCH")) return undefined;
    tries++;
    return Response.json({ error: { code: "MAX_QUANTITY", message: "Not that many." } }, { status: 409 });
  });
  t.store.start();
  await t.until(() => t.store.chat().cart !== null);
  const done = t.store.setQuantity("D", 2);
  void t.store.setQuantity("D", 3);
  await done;
  assert.equal(tries, 1);
  assert.deepEqual([t.store.getSnapshot().toast, t.store.getSnapshot().wanted, t.store.chat().cart!.items[0]!.quantity], ["Not that many.", null, 1]);
});

test("an old answer that arrives late never takes the number back", async () => {
  let version = 1;
  let late: Promise<void> | null = null;
  const t = open("/", async (call, body) => {
    if (call.startsWith("PATCH")) return cart(++version, (body as { quantity: number }).quantity);
    if (call !== "GET cart") return undefined;
    const then = cart(version, 1);
    await late;
    return then;
  });
  t.store.start();
  await t.until(() => t.store.chat().cart !== null);
  let arrive = () => {};
  late = new Promise((go) => (arrive = go));
  t.store.refresh(); // asked before the change, answered after it
  await new Promise((r) => setTimeout(r, 20));
  await t.store.setQuantity("D", 5);
  arrive();
  await new Promise((r) => setTimeout(r, 30));
  const { items, total, cart_version } = t.store.chat().cart!;
  assert.deepEqual([items[0]!.quantity, total, cart_version], [5, 500, 2]);
});

test("a change without an answer is repeated under one key; then the screen shows what the server has, and no more is sent", async () => {
  const keys: (string | null)[] = [];
  let [has, version] = [1, 1];
  const t = open("/", (call, body) => {
    if (call === "GET cart") return cart(version, has);
    if (!call.startsWith("PATCH")) return undefined;
    if (!keys.length) [has, version] = [(body as { quantity: number }).quantity, 2]; // it arrived; only the answer is lost
    keys.push(t.key());
    return Response.json({}, { status: 502 });
  });
  t.store.start();
  await t.until(() => t.store.chat().cart !== null);
  const done = t.store.setQuantity("D", 2);
  void t.store.setQuantity("D", 7);
  assert.equal((await t.store.send("yes", "q")).ok, false); // no yes while the total is unknown
  await done;
  assert.equal(keys.length, 3);
  assert.equal(new Set(keys).size, 1);
  await t.until(() => t.store.chat().cart!.items[0]!.quantity === 2);
  assert.deepEqual([t.store.getSnapshot().wanted, t.store.getSnapshot().saving, t.store.chat().cart!.total], [null, false, 200]);
  assert.ok(!t.asked.some((c) => c.includes("messages")));
});

test("the end of a session, whichever way, clears what was remembered and leaves once; a log-out tells the other tabs", async () => {
  for (const [code, status, goal] of [["UNAUTHORIZED", 401, "/login?ended=1"], ["SESSION_CHANGED", 409, "/"], ["", 204, "/login"]] as const) {
    let over = false;
    const t = open(`/c/${A}`, (call) => {
      if (call === "POST /session/logout") return new Response(null, { status: 204 });
      return over && status !== 204 ? Response.json({ error: { code, message: "x" } }, { status }) : undefined;
    });
    t.store.start();
    await t.until(() => t.store.getSnapshot().ready);
    t.go("/");
    const before = t.told();
    over = true;
    if (status === 204) await t.store.logOut();
    else t.store.wake();
    await t.until(() => t.left.length > 0);
    await new Promise((r) => setTimeout(r, 30));
    assert.deepEqual(t.left, [goal]);
    assert.equal(t.told() - before, status === 204 ? 1 : 0);
    t.go(`/c/${A}`);
    assert.deepEqual([t.store.link.getSnapshot().kept, t.store.chat().turns], [false, []]);
    await new Promise((r) => setTimeout(r, 30));
    t.store.stop();
  }
});

test("answers that came with the page are used once; a missing one is asked for", async () => {
  const quick = { dishes: [], cuisines: ["Desserts"] };
  const t = open("/", () => undefined, {
    cart: cart(3, 2), conversations: { conversations: [] }, orders: null, restrictions: { allergens: [], diet: null }, quick, rated: null,
  });
  assert.deepEqual([t.store.chat().cart!.cart_version, t.store.getSnapshot().cuisines], [3, ["Desserts"]]); // in the first drawing already
  t.store.start();
  await t.until(() => t.store.getSnapshot().rated !== null && t.store.getSnapshot().orders !== null);
  assert.deepEqual([...t.asked].sort(), ["GET orders?limit=20", "POST catalogue/search"]);
  assert.deepEqual([t.store.chat().cart!.cart_version, t.store.getSnapshot().cuisines], [3, ["Desserts"]]);
  t.store.refresh();
  assert.ok(t.asked.includes("GET cart"));
});

test("the start page's searches carry the chat's restrictions, and show one dish of each kind", () => {
  assert.deepEqual(searches(me, { allergens: ["soy"], diet: "jain" }).rated, { exclude_allergens: ["soy"], diet: "jain", limit: 40, sort: "top_rated", max_price: 250 });
  const dish = (name: string, restaurant_id: string) => ({ name, restaurant_id, restaurant_name: null }) as never;
  const from = (id: string, name: string) => ({ restaurant: { id, name, cuisine: "A" } });
  const some = found({ dishes: [dish("Idli (Large)", "1"), dish("Idli", "1"), dish("Dabeli", "2")], restaurants: [from("1", "One"), from("2", "Two")] });
  assert.deepEqual([some.dishes.map((d) => [d.name, d.restaurant_name]), some.cuisines], [[["Idli (Large)", "One"], ["Dabeli", "Two"]], ["A"]]);
});

test("a cart that comes by itself after the page waits behind its button; one the person made or was shown does not", async () => {
  const late = open("/", (call) => (call === "GET cart" ? cart(3, 1) : undefined));
  late.store.start();
  await late.until(() => late.store.chat().cart !== null);
  assert.equal(late.store.getSnapshot().quietCart, true);
  late.store.showPanel();
  late.store.wake(); // the same cart once more
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(late.store.getSnapshot().quietCart, false);

  const early = open("/", (call) => (call === "GET cart" ? cart(3, 1) : undefined), { cart: cart(3, 1) });
  early.store.start();
  early.store.wake();
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual([early.store.getSnapshot().quietCart, early.store.chat().cart?.total], [false, 100]);

  const added = open("/", (call) => (call === "POST cart/items" ? cart(2, 1) : undefined));
  added.store.start();
  await added.store.addDish({ dish_id: "D", name: "Idli" });
  assert.deepEqual([added.store.getSnapshot().quietCart, added.store.chat().cart?.total], [false, 100]);
});

test("a message on its way when the session ends is kept for after the log-in; a log-out keeps nothing", async () => {
  let over = false;
  const t = open("/", (call) => {
    if (call === "POST /session/logout") return new Response(null, { status: 204 });
    return over ? Response.json({ error: { code: "UNAUTHORIZED", message: "x" } }, { status: 401 }) : undefined;
  });
  t.store.start();
  await t.until(() => t.store.getSnapshot().quick !== null);
  over = true;
  void t.store.send("two masala dosas please");
  await t.until(() => t.left.length > 0);
  assert.deepEqual([t.left, t.drafts], [["/login?ended=1"], ["two masala dosas please"]]);
  t.store.keepUnsent(); // the page goes away: not a second time
  assert.equal(t.drafts.length, 1);

  const out = open("/", (call) => (call === "POST /session/logout" ? new Response(null, { status: 204 }) : undefined));
  out.store.start();
  await out.store.logOut();
  assert.deepEqual([out.left, out.drafts], [["/login"], [null]]);
});

test("a message about one page is gone on the next", async () => {
  const t = open("/", () => undefined);
  t.store.start();
  await t.until(() => t.store.getSnapshot().rated !== null && t.store.getSnapshot().orders !== null);
  t.store.say("The order is cancelled.");
  t.go("/orders");
  assert.equal(t.store.getSnapshot().toast, null);
  await new Promise((r) => setTimeout(r, 30));
});

test("drafts: what comes back stands above what was written since, and another account's are dropped", () => {
  assert.equal(rejoin("one dosa", null), "one dosa");
  assert.equal(rejoin("one dosa", "one dosa"), "one dosa");
  assert.equal(rejoin("one dosa", "and a chai"), "one dosa\nand a chai");
  assert.equal(rejoin("one dosa", "one dosa\nand a chai"), "one dosa\nand a chai");
  const kept = new Map<string, string>([[draftKey("a"), "mine"], [draftKey("b"), "secret"], ["other", "x"]]);
  const store = {
    get length() {
      return kept.size;
    },
    key: (i: number) => [...kept.keys()][i] ?? null,
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
    removeItem: (k: string) => void kept.delete(k),
  };
  dropOthers(store, "a");
  assert.deepEqual([...kept], [[draftKey("a"), "mine"], ["other", "x"]]);
  bringBack(store, draftKey("a"), "sent");
  assert.equal(kept.get(draftKey("a")), "sent\nmine");
});

// ---- Orders on their way ----------------------------------------------------------------------------------------------

const O = "5d098406-1111-4222-8333-444455558888";
const orderAt = (status: Order["status"], nextInMs: number | null, more: Partial<Order> = {}): Order => ({
  order_id: O,
  status,
  cancellable: status === "PLACED" || status === "ACCEPTED",
  placed_at: "2026-12-26T10:00:00Z",
  restaurant: { id: "R", name: "Cafe" },
  items: [],
  item_count: 1,
  total: 100,
  eta_minutes: 20,
  estimated_delivery_at: null,
  delivery_address: { label: "Home", line1: "1", city: "Pune" },
  timeline: [],
  next_update_at: nextInMs === null ? null : new Date(Date.now() + nextInMs).toISOString(),
  ...more,
});
const summary = (o: Order) => ({ order_id: o.order_id, status: o.status, placed_at: o.placed_at, restaurant: o.restaurant, total: o.total, item_count: 1, estimated_delivery_at: null });
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
const reads = (asked: string[]) => asked.filter((a) => a === `GET orders/${O}`).length;
/** These tests are about time, so it is a simulated one: nobody waits for it. */
const clock = (t: TestContext) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: Date.now() });
  return async (ms: number) => {
    for (let passed = 0; passed < ms; passed += 5) {
      t.mock.timers.tick(5);
      for (let i = 0; i < 3; i++) await new Promise((r) => setImmediate(r));
    }
  };
};

test("an order on its way is read when the server said it moves on, told once, and then left alone", async (ctx) => {
  const wait = clock(ctx);
  const steps = [orderAt("PREPARING", 2500), orderAt("OUT_FOR_DELIVERY", 4500), orderAt("DELIVERED", null)];
  let n = 0;
  const t = open("/", (call) => (call.startsWith("GET orders?") ? { orders: [summary(steps[0]!)], next_cursor: null } : call === `GET orders/${O}` ? steps[Math.min(n++, 2)] : undefined));
  t.store.start();
  await wait(1800);
  assert.equal(reads(t.asked), 1); // what the list does not say
  assert.equal(t.store.getSnapshot().news, null); // it was so before the page came
  await wait(1300);
  assert.equal(reads(t.asked), 2);
  assert.deepEqual(t.store.getSnapshot().news, { order: O, text: "Your food has left Cafe.", shown: false });
  await wait(2200);
  assert.equal(reads(t.asked), 3);
  assert.match(t.store.getSnapshot().news!.text, /^Your order from Cafe is delivered/);
  const all = t.asked.length;
  await wait(1700);
  assert.equal(t.asked.length, all, "nothing is asked after the end");
});

/** The stream of orders as the server sends it, one connection after the other. */
function pushing() {
  const encoder = new TextEncoder();
  const lines: { send: (text: string) => void; end: () => void; after: string | null; over: () => boolean }[] = [];
  return {
    lines,
    connect: (init: RequestInit): Response => {
      let over = false;
      const body = new ReadableStream<Uint8Array>({
        start(to) {
          const stop = (how: () => void) => () => void (over || ((over = true), how()));
          init.signal?.addEventListener("abort", stop(() => to.error(new DOMException("aborted", "AbortError"))));
          lines.push({ send: (text) => void (over || to.enqueue(encoder.encode(text))), end: stop(() => to.close()), after: new Headers(init.headers).get("Last-Event-ID"), over: () => over });
        },
        cancel: () => void (over = true),
      });
      return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
    },
  };
}
const step = (o: Order, id: number) => `id: ${id}\nevent: order.status\ndata: ${JSON.stringify({ v: 1, type: "order.status", data: o })}\n\n`;
const theEnd = (reason: string) => `event: stream.end\ndata: ${JSON.stringify({ v: 1, type: "stream.end", data: { reason } })}\n\n`;
const listens = (asked: string[]) => asked.filter((a) => a === "GET orders/events").length;
const withStream = (path = "/", list = () => orderAt("ACCEPTED", 60_000), whole = list) => {
  const push = pushing();
  const t = open(path, (call, _, init) =>
    call.startsWith("GET orders?") ? { orders: [summary(list())], next_cursor: null } : call === "GET orders/events" ? push.connect(init) : call === `GET orders/${O}` ? whole() : undefined,
  );
  return { ...t, push };
};

test("a pushed step is shown at once and told once; the same step again changes nothing; nothing is asked besides", async (ctx) => {
  const wait = clock(ctx);
  const t = withStream();
  t.store.start();
  await wait(50);
  assert.equal(t.push.lines.length, 1);
  const line = t.push.lines[0]!;
  assert.equal(line.after, null);
  line.send(step(orderAt("ACCEPTED", 60_000), 1));
  await wait(20);
  assert.equal(t.store.getSnapshot().news, null); // it was so before
  line.send(step(orderAt("PREPARING", 60_000), 2));
  await wait(20);
  assert.match(t.store.getSnapshot().news!.text, /cooking your food/);
  t.store.said();
  line.send(step(orderAt("PREPARING", 60_000), 2));
  await wait(20);
  assert.equal(t.store.getSnapshot().news, null);
  for (let i = 0; i < 6; i++) {
    line.send(": keep-alive\n\n");
    await wait(9000);
  }
  assert.equal(reads(t.asked), 0, "half a minute without a question, twice");
  line.send(step(orderAt("DELIVERED", null), 3) + theEnd("nothing_on_the_way"));
  await wait(20);
  assert.match(t.store.getSnapshot().news!.text, /is delivered/);
  const all = t.asked.length;
  await wait(40_000);
  assert.equal(t.asked.length, all, "and no new stream");
  assert.equal(listens(t.asked), 1);
});

test("a stream that breaks is taken up from the last step; until then the order is asked for as before", async (ctx) => {
  const wait = clock(ctx);
  let now = orderAt("OUT_FOR_DELIVERY", 3000);
  const t = withStream("/", () => now);
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(now, 77));
  await wait(20);
  t.push.lines[0]!.end();
  await wait(1300);
  assert.deepEqual(t.push.lines.map((l) => l.after), [null, "77"]);
  // The second connection stays silent, as behind a proxy that holds everything back: the step is asked for when due.
  now = orderAt("DELIVERED", null);
  await wait(2500);
  assert.equal(t.store.getSnapshot().orders![0]!.status, "DELIVERED");
  assert.equal(reads(t.asked), 1);
  assert.equal(t.push.lines[1]!.over(), true);
});

test("a step that does not come through a living stream is asked for ten seconds after its time", async (ctx) => {
  const wait = clock(ctx);
  let now = orderAt("OUT_FOR_DELIVERY", 2000);
  const t = withStream("/", () => now);
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(now, 1));
  now = orderAt("DELIVERED", null);
  await wait(9000);
  assert.equal(reads(t.asked), 0);
  await wait(4000);
  assert.equal(reads(t.asked), 1);
  assert.equal(t.store.getSnapshot().orders![0]!.status, "DELIVERED");
});

test("the agreed end of a stream is no loss; silence is; and an answer from before never takes a step back", async (ctx) => {
  const wait = clock(ctx);
  const t = withStream(`/orders/${O}`, () => orderAt("ACCEPTED", 60_000));
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(orderAt("PREPARING", 600_000), 5) + theEnd("time_limit"));
  await wait(20);
  assert.equal(t.push.lines.length, 2);
  assert.equal(t.push.lines[1]!.after, "5");
  t.push.lines[1]!.send(step(orderAt("PREPARING", 600_000), 5));
  t.store.wake(); // the list and the order are read again, and both are older
  await wait(50);
  assert.equal(t.store.getSnapshot().orders![0]!.status, "PREPARING");
  assert.equal(t.push.lines.length, 2);
  await wait(25_100 + 1200);
  assert.equal(t.push.lines[1]!.over(), true);
  assert.equal(t.push.lines.length, 3);
});

test("a page nobody looks at gives its stream up, says nothing, and catches up when it is looked at", async (ctx) => {
  const wait = clock(ctx);
  let now = orderAt("PREPARING", 60_000);
  const t = withStream("/", () => now);
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(now, 1));
  await wait(20);
  t.look(false);
  now = orderAt("OUT_FOR_DELIVERY", 60_000);
  t.push.lines[0]!.send(step(now, 2));
  await wait(20);
  assert.equal(t.push.lines[0]!.over(), true);
  assert.equal(t.store.getSnapshot().news, null);
  await wait(35_000);
  assert.equal(t.push.lines.length, 1);
  t.look(true);
  t.store.wake();
  await wait(100);
  assert.match(t.store.getSnapshot().news!.text, /has left Cafe/);
  assert.equal(t.push.lines.length, 2);
});

test("a device without a network drops the stream at once, and connects again as soon as it is back", async (ctx) => {
  const wait = clock(ctx);
  const t = withStream();
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(orderAt("ACCEPTED", 60_000), 9));
  await wait(20);
  t.store.lost();
  assert.equal(t.push.lines[0]!.over(), true);
  t.store.wake();
  await wait(50);
  assert.deepEqual(t.push.lines.map((l) => l.after), [null, "9"]);
});

test("the end of the session ends the stream, and so does leaving the page", async (ctx) => {
  const wait = clock(ctx);
  const t = withStream();
  t.store.start();
  await wait(50);
  t.push.lines[0]!.send(step(orderAt("ACCEPTED", 60_000), 1));
  await wait(20);
  await Promise.all([t.store.logOut(), wait(50)]);
  assert.equal(t.push.lines[0]!.over(), true);
  await wait(40_000);
  assert.equal(t.push.lines.length, 1);
  // The server ends it: the next connection learns that the session is over, once.
  let ended = false;
  const push = pushing();
  const other = open("/", (call, _, init) => {
    if (ended) return Response.json({ error: { code: "UNAUTHENTICATED", message: "Sign in." } }, { status: 401 });
    return call.startsWith("GET orders?") ? { orders: [summary(orderAt("ACCEPTED", 60_000))], next_cursor: null } : call === "GET orders/events" ? push.connect(init) : undefined;
  });
  other.store.start();
  await wait(50);
  push.lines[0]!.send(step(orderAt("ACCEPTED", 60_000), 1));
  await wait(20);
  ended = true;
  push.lines[0]!.send(theEnd("signed_out"));
  await wait(1300);
  assert.deepEqual(other.left, ["/login?ended=1"]);
  await wait(40_000);
  assert.equal(listens(other.asked), 2);
});

test("nobody is asked about orders if none is on its way, and nothing goes on after the page has gone", async (ctx) => {
  const wait = clock(ctx);
  const t = open("/", (call) => (call.startsWith("GET orders?") ? { orders: [summary(orderAt("DELIVERED", null))], next_cursor: null } : undefined));
  t.store.start();
  await wait(1800);
  assert.equal(reads(t.asked), 0);
  const active = open("/", (call) => (call.startsWith("GET orders") ? (call.includes("?") ? { orders: [summary(orderAt("PLACED", 10))], next_cursor: null } : orderAt("PLACED", 10)) : undefined));
  active.store.start();
  await wait(100);
  assert.equal(active.store.getSnapshot().orders?.length, 1);
  active.store.stop();
  await wait(1800);
  assert.equal(reads(active.asked), 0);
});

test("a step that another tab told already is not told again, and one the page shows is only read out", async (ctx) => {
  const wait = clock(ctx);
  const run = async (path: string, told?: Browser["firstToTell"]) => {
    let now = orderAt("PREPARING", 60_000);
    const t = open(path, (call) => (call.startsWith("GET orders?") ? { orders: [summary(now)], next_cursor: null } : call === `GET orders/${O}` ? now : undefined), {}, told);
    t.store.start();
    await wait(1600);
    now = orderAt("OUT_FOR_DELIVERY", 60_000);
    t.store.wake();
    await wait(50);
    assert.equal(t.store.getSnapshot().orders![0]!.status, "OUT_FOR_DELIVERY");
    return t.store.getSnapshot().news;
  };
  assert.equal(await run("/", () => Promise.resolve(false)), null);
  assert.equal((await run("/"))!.shown, false);
  assert.equal((await run(`/orders/${O}`))!.shown, true);
});

test("why a cancellation was refused stays on screen when the order's new step arrives with it", async () => {
  let now = orderAt("ACCEPTED", 60_000);
  const t = open(`/orders/${O}`, (call) => {
    if (call.startsWith("GET orders?")) return { orders: [summary(now)], next_cursor: null };
    if (call === `GET orders/${O}`) return now;
    if (!call.endsWith("/cancel")) return undefined;
    now = orderAt("PREPARING", 60_000);
    return Response.json({ error: { code: "CANCEL_NOT_ALLOWED", message: "No." } }, { status: 409 });
  });
  t.store.start();
  t.store.visit(`/orders/${O}`);
  await t.until(() => "timeline" in (t.store.getSnapshot().orders?.[0] ?? {}));
  await t.store.cancelOrder(O);
  await t.until(() => t.store.getSnapshot().orders![0]!.status === "PREPARING" && t.store.getSnapshot().news !== null);
  assert.match(t.store.getSnapshot().toast!, /^The kitchen has already started/);
  t.store.said();
  assert.deepEqual([t.store.getSnapshot().toast, t.store.getSnapshot().news!.shown], [null, true]);
});

test("what tabs have told is kept for each account apart, holds only ids, and ends with the log-out", async (ctx) => {
  const kept = new Map<string, string>();
  const shelf = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k), key: (i: number) => [...kept.keys()][i] ?? null, get length() { return kept.size; } };
  assert.equal(isNew(shelf, "a", O, "ACCEPTED"), true);
  assert.equal(isNew(shelf, "a", O, "ACCEPTED"), false);
  assert.equal(isNew(shelf, "a", O, "PREPARING"), true);
  assert.equal(isNew(shelf, "b", O, "PREPARING"), true);
  kept.set("told a", "not json");
  assert.equal(isNew(shelf, "a", O, "PREPARING"), true);
  for (let i = 0; i < 30; i++) isNew(shelf, "a", `order ${i}`, "PLACED");
  assert.equal(Object.keys(JSON.parse(kept.get("told a")!) as object).length, 10);
  kept.set("draft a", "hello");
  forgetTold(shelf);
  assert.deepEqual([...kept.keys()], ["draft a"]);
  // Two tabs in the same instant, before either sees what the other wrote: the lock lets one of them tell it.
  const held = new Set<string>();
  const locks = { request: (name: string, _: unknown, work: (lock: unknown) => unknown) => Promise.resolve(work(held.has(name) ? null : (held.add(name), {}))) } as unknown as LockManager;
  const empty = { ...shelf, length: 0, getItem: () => null, setItem: () => {} };
  ctx.mock.timers.enable({ apis: ["setTimeout"] });
  assert.deepEqual(await Promise.all([1, 2].map(() => firstToTell(empty, "a", O, "DELIVERED", locks))), [true, false]);
});

test("earlier orders are looked at only if there are any, once, and again when one ends", async () => {
  const none = open("/", () => undefined);
  none.store.start();
  await none.until(() => none.store.getSnapshot().orders !== null);
  await pause(30);
  assert.ok(!none.asked.some((a) => a.includes("for-you")));

  const forYou: ForYou = { delivered: 1, usual: null, last: null, ideas: null };
  let now = orderAt("PREPARING", 60_000);
  const t = open("/", (call) => (call === "GET me/for-you" ? forYou : call.startsWith("GET orders?") ? { orders: [summary(now)], next_cursor: null } : call === `GET orders/${O}` ? now : undefined));
  const asks = () => t.asked.filter((a) => a.includes("for-you")).length;
  t.store.start();
  await t.until(() => t.store.getSnapshot().forYou !== null);
  t.store.wake();
  t.store.wake();
  await pause(60);
  assert.equal(asks(), 1);
  now = orderAt("DELIVERED", null);
  t.store.wake();
  await t.until(() => asks() === 2);
});

test("a server that does not know earlier orders yet costs one question and shows nothing", async () => {
  const t = open("/", (call) => (call === "GET me/for-you" ? Response.json({ detail: "Not Found" }, { status: 404 }) : call.startsWith("GET orders?") ? { orders: [summary(orderAt("DELIVERED", null))], next_cursor: null } : undefined));
  t.store.start();
  await t.until(() => t.asked.some((a) => a.includes("for-you")));
  await pause(30);
  t.store.wake();
  await pause(60);
  assert.equal(t.asked.filter((a) => a.includes("for-you")).length, 1);
  assert.deepEqual([t.store.getSnapshot().forYou, t.store.getSnapshot().toast], [null, null]);
});

const HOME = { ...me, default_address: { id: "h", label: "Home", line1: "1 Road", city: "Pune", is_default: true } } as unknown as Me;
const row = (city: string, more: Partial<RightNow> = {}): RightNow => ({ city, part: "lunch", weather: null, within: 500, joins: null, dishes: [], until: new Date(Date.now() + 1_800_000).toISOString(), ...more });
const asksNow = (t: ReturnType<typeof open>) => t.asked.filter((a) => a === "GET me/right-now").length;
const shownCity = (t: ReturnType<typeof open>) => {
  const { rightNow } = t.store.getSnapshot();
  return rightNow && rightNow !== "none" ? rightNow.city : rightNow;
};

test("the row for this hour: asked for once, on the start page only, and never with a message", async () => {
  const t = open("/", (call) => (call === "GET me/right-now" ? row("Pune") : undefined), {}, undefined, HOME);
  t.store.start();
  await t.until(() => shownCity(t) === "Pune");
  t.store.tick();
  t.store.refresh();
  await pause(60);
  assert.equal(asksNow(t), 1);
  assert.ok(!t.asked.some((a) => a.startsWith("POST conversations") || /^(POST|PATCH|DELETE) cart/.test(a)));

  const chat = open(`/c/${A}`, (call) => (call === "GET me/right-now" ? row("Pune") : undefined), {}, undefined, HOME);
  chat.store.start();
  await pause(80);
  assert.equal(asksNow(chat), 0);
  chat.go("/");
  await chat.until(() => shownCity(chat) === "Pune");

  const away = open("/preferences", (call) => (call === "GET me/right-now" ? row("Pune") : undefined), {}, undefined, HOME);
  away.store.start();
  await pause(60);
  assert.equal(asksNow(away), 0);
  away.go("/"); // no conversation was open before, and none is now
  await away.until(() => shownCity(away) === "Pune");
});

test("the answer that came with the page saves the first request; the end of its time brings the next", async () => {
  const first = row("Pune");
  const t = open("/", (call) => (call === "GET me/right-now" ? row("Pune", { part: "snack" }) : undefined), { rightNow: first }, undefined, HOME);
  assert.equal(t.store.getSnapshot().rightNow, first, "drawn before anything was asked");
  t.store.start();
  await pause(60);
  assert.equal(asksNow(t), 0);
  t.store.now = () => Date.now() + 1_860_000;
  t.store.tick();
  await t.until(() => (t.store.getSnapshot().rightNow as RightNow).part === "snack");
  assert.equal(asksNow(t), 1);
});

test("a new address: the old city goes at once, and its late answer never comes back", async () => {
  let release = () => {};
  const slow = new Promise<void>((r) => (release = r));
  let n = 0;
  const moved = { ...HOME, default_address: { ...HOME.default_address!, id: "w", city: "Chennai" } };
  const t = open(
    "/",
    async (call) => {
      if (call === "GET me") return moved;
      if (call !== "GET me/right-now") return call.startsWith("POST me/addresses") ? { ok: true } : undefined;
      n++;
      if (n === 2) {
        await slow; // asked before the move, answered after it
        return row("Pune");
      }
      return row(n === 1 ? "Pune" : "Chennai");
    },
    {},
    undefined,
    HOME,
  );
  t.store.start();
  await t.until(() => shownCity(t) === "Pune");
  t.store.wake();
  await t.until(() => n === 2);
  const cities = new Set<unknown>();
  t.store.subscribe(() => t.store.getSnapshot().me.default_address?.id === "w" && cities.add(shownCity(t)));
  await t.store.chooseAddress("w");
  await t.until(() => shownCity(t) === "Chennai");
  release();
  await pause(40);
  assert.equal(shownCity(t), "Chennai");
  assert.deepEqual([...cities], [null, "Chennai"], "nothing stands there while the new one is on its way");
});

test("a server without it, a broken one and a person without an address: no row, no message, no more questions", async () => {
  for (const status of [404, 409, 500]) {
    const t = open("/", (call) => (call === "GET me/right-now" ? Response.json({ detail: "x" }, { status }) : undefined), {}, undefined, HOME);
    t.store.start();
    await t.until(() => t.store.getSnapshot().rightNow === "none");
    t.store.refresh();
    t.store.tick();
    await pause(60);
    assert.deepEqual([asksNow(t), t.store.getSnapshot().toast], [1, null], String(status));
  }
  const nowhere = open("/", () => undefined);
  nowhere.store.start();
  await nowhere.until(() => nowhere.store.getSnapshot().rightNow === "none");
  assert.equal(asksNow(nowhere), 0);
});

test("a change of the cart brings the row that fits it, and the old one stays until then", async () => {
  let version = 1;
  const t = open(
    "/",
    (call) => (call === "GET me/right-now" ? row("Pune", version > 1 ? { joins: "Cafe" } : {}) : call.startsWith("GET cart") ? cart(version, version - 1) : call.startsWith("POST cart/items") ? cart(++version, 1) : undefined),
    {},
    undefined,
    HOME,
  );
  t.store.start();
  await t.until(() => shownCity(t) === "Pune");
  const seen: unknown[] = [];
  t.store.subscribe(() => seen.push(t.store.getSnapshot().rightNow));
  await t.store.addDish({ dish_id: "D", name: "Idli" });
  await t.until(() => (t.store.getSnapshot().rightNow as RightNow).joins === "Cafe");
  assert.ok(!seen.includes(null));
  assert.equal(asksNow(t), 2);
});
