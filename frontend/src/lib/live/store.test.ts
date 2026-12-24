import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import { streams } from "../../fixtures/screens.ts";
import { decide } from "../chat/decision.ts";
import { foldEvents } from "../chat/reducer.ts";
import type { CartOut, Me } from "../contracts/rest.ts";
import { found, searches, type First } from "./first.ts";
import { LiveStore } from "./store.ts";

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
function open(path: string, on: (call: string, body: unknown) => unknown, first: Partial<First> = {}) {
  const asked: string[] = [];
  let told = 0;
  const left: string[] = [];
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    const body = init.body ? (JSON.parse(init.body as string) as unknown) : undefined;
    const call = `${init.method} ${url.replace("/bff/", "")}`;
    asked.push(call);
    await new Promise((r) => setTimeout(r, 5));
    if (init.signal?.aborted) throw new Error("aborted");
    const answer = await on(call, body);
    if (answer instanceof Response) return answer;
    if (answer !== undefined) return Response.json(answer);
    if (call.includes("/events?after=")) return new Response(wire(talk.filter((e) => e.seq > Number(call.split("after=")[1]))));
    if (call.includes("?limit=1")) return Response.json({ id: A, last_seq: talk.at(-1)!.seq, running_turn_id: null, awaiting_reply_to: null });
    if (call.startsWith("GET cart")) return Response.json(cart(1, 0));
    if (call.includes("conversations")) return Response.json({ conversations: [] });
    if (call.includes("orders")) return Response.json({ orders: [], next_cursor: null });
    if (call.includes("restrictions")) return Response.json({ allergens: [], diet: null });
    return Response.json({ dishes: [], restaurants: [] });
  }) as typeof fetch;
  let here = path;
  const store = new LiveStore(me, { path: () => here, push: (to) => ((here = to), store.visit(to)), leave: (url) => void left.push(url), online: () => true, visible: () => true, tell: () => told++ }, first);
  const go = (to: string) => ((here = to), store.visit(to));
  const until = async (what: () => boolean) => {
    for (let i = 0; i < 400 && !what(); i++) await new Promise((r) => setTimeout(r, 5));
    assert.ok(what(), "it never came to that");
  };
  running.push(store);
  return { store, asked, go, until, left, told: () => told };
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
