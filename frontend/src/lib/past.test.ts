import assert from "node:assert/strict";
import { test } from "node:test";

import type { OrderTimeline } from "./contracts/chat.ts";
import type { ForYou, Order, PastOrder } from "./contracts/rest.ts";
import { updates } from "./chat/updates.ts";
import type { Turn } from "./chat/reducer.ts";
import { isLatestThere } from "./orders.ts";
import { ideasRow, offers } from "./past.ts";

const NOW = Date.parse("2026-12-26T12:00:00Z");
const past = (more: Partial<PastOrder> = {}): PastOrder => ({
  restaurant_name: "Cafe 1",
  cuisine: "South Indian",
  placed_at: "2026-12-25T12:00:00Z",
  items: [
    { dish_id: "A", name: "Idli", quantity: 2, price_then: 100, price: 100, problem: null },
    { dish_id: "B", name: "Vada", quantity: 1, price_then: 80, price: 80, problem: null },
  ],
  total: 280,
  available: true,
  times: null,
  of: null,
  ...more,
});
const you = (more: Partial<ForYou>): ForYou => ({ delivered: 5, usual: null, last: null, ideas: null, ...more });

test("a usual says what it rests on; the last order is offered beside it only if it is another one", () => {
  const usual = past({ times: 3, of: 5 });
  const [one, ...rest] = offers(you({ usual, last: past() }), NOW, false);
  assert.deepEqual([one!.title, one!.what, one!.where, one!.why, one!.problem, one!.says], ["Your usual", "2 × Idli and Vada", "Cafe 1, ₹280", "3 of your last 5 delivered orders", null, "Order my usual"]);
  assert.equal(rest.length, 0);
  const other = past({ items: past().items.slice(0, 1), total: 200 });
  assert.deepEqual(offers(you({ usual, last: other }), NOW, false).map((o) => o.title), ["Your usual", "Order again"]);
  assert.deepEqual(offers(you({ usual, last: other }), NOW, true).map((o) => o.title), ["Your usual"]);
  assert.deepEqual(offers(you({}), NOW, false), []);
});

test("one order is never called a usual, and a changed price is said", () => {
  const items = past().items.map((i) => ({ ...i, price: i.price! + 10 }));
  const [last] = offers(you({ last: past({ items, total: 310 }) }), NOW, false);
  assert.deepEqual([last!.title, last!.where, last!.why, last!.says], ["Order again", "Cafe 1, ₹310 today, it was ₹280", "Ordered yesterday", "Repeat my last order"]);
});

test("what can't be had says why and offers something like it, not the order", () => {
  const closed = past().items.map((i) => ({ ...i, problem: "Closed." }));
  const [all] = offers(you({ last: past({ items: closed, total: null, available: false }) }), NOW, false);
  assert.deepEqual([all!.problem, all!.button, all!.says], ["Closed.", "Find something similar", "Anything similar to my last order?"]);
  const one = past().items.map((i, n) => (n ? { ...i, problem: "Contains peanut." } : i));
  assert.equal(offers(you({ usual: past({ items: one, total: null, available: false, times: 3, of: 3 }) }), NOW, false)[0]!.problem, "Vada: Contains peanut.");
});

test("the row of ideas claims only what was counted", () => {
  const ideas = { cuisine: "South Indian", times: 4, of: 6, spend: null, dishes: [] };
  assert.equal(ideasRow(you({ ideas }))!.why, "4 of your last 6 delivered orders were South Indian. You haven't had these lately.");
  assert.equal(ideasRow(you({ ideas: { ...ideas, spend: 300 } }))!.why, "4 of your last 6 delivered orders were South Indian, and you usually spend around ₹300. You haven't had these lately.");
  assert.equal(ideasRow(you({ ideas: { ...ideas, cuisine: null, times: null, spend: 300 } }))!.title, "New for you, at your usual spend");
  assert.equal(ideasRow(you({})), null);
});

test("only the newest delivered order of a restaurant can be repeated as its last one", () => {
  const o = (id: string, day: number, status: Order["status"], r = "R1") => ({ order_id: id, status, placed_at: `2026-12-${day}T10:00:00Z`, restaurant: { id: r, name: r }, total: 1, item_count: 1, estimated_delivery_at: null });
  const all = [o("d", 24, "CANCELLED"), o("c", 23, "DELIVERED"), o("b", 22, "DELIVERED", "R2"), o("a", 21, "DELIVERED")];
  assert.deepEqual(all.map((x) => isLatestThere(all, x.order_id)), [false, true, true, false]);
  assert.equal(isLatestThere([o("e", 25, "PLACED"), ...all], "c"), false);
  assert.equal(isLatestThere(all, "unknown"), false);
});

test("the later steps of an order stand between the messages where they happened", () => {
  const order = (status: OrderTimeline["status"], reached: number): OrderTimeline => ({
    source: "track", order_id: "o", status, cancellable: false, restaurant_name: "Cafe", total: 1, placed_at: "2026-12-26T10:00:00Z", estimated_delivery_at: null,
    steps: (["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"] as const).map((s, i) => ({ status: s, reached: i < reached, at: i < reached ? `2026-12-26T10:0${i}:00Z` : null })),
  });
  const turn = (id: string, minute: string, placed = false): Turn => ({ id, userText: "", inReplyTo: null, at: `2026-12-26T10:${minute}Z`, status: "completed", waiting: false, trace: [], added: [], blocks: placed ? [{ kind: "order", data: order("PLACED", 1) }] : [] });
  const turns = [turn("placed", "00:00", true), turn("chat", "01:30"), turn("more", "02:30")];
  const now = order("OUT_FOR_DELIVERY", 4);
  assert.deepEqual(updates(turns.slice(0, 1), now), {}); // its card is there and shows it
  const lines = updates(turns, now);
  assert.deepEqual(Object.entries(lines).map(([id, u]) => [id, u.map((x) => x.status)]), [["placed", ["ACCEPTED"]], ["chat", ["PREPARING"]], ["more", ["OUT_FOR_DELIVERY"]]]);
  assert.deepEqual(updates([...turns, turn("asked", "05:00", true)], now), {}); // asked again: the card came back
  assert.deepEqual(updates(turns, null), {});
});
