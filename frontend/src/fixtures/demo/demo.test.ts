import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { decide } from "../../lib/chat/decision.ts";
import { foldEvents, type ChatState } from "../../lib/chat/reducer.ts";
import type { ChatEvent, EventPayloads, EventType } from "../../lib/contracts/chat.ts";
import { me } from "../person.ts";
import { streams, turns } from "../screens.ts";
import { SampleBackend } from "./backend.ts";
import { dishes } from "./catalogue.ts";
import { DemoClock } from "./clock.ts";
import { demoBackend } from "./past.ts";

let now = 0;
let genie: SampleBackend;
let id: string | null = null;
beforeEach(() => {
  now = Date.parse("2026-12-23T14:05:00Z");
  genie = new SampleBackend(me, () => now);
  id = null;
});

const chat = (): ChatState => foldEvents(genie.events(id!));
/** Says something as the page does: with the id of the question on screen. */
function say(text: string, inReplyTo: string | null | undefined = undefined): ChatState {
  const prompt = id ? chat().promptId : null;
  ({ id } = genie.send(id, text, inReplyTo === undefined ? prompt : inReplyTo));
  return chat();
}
const all = <T extends EventType>(events: ChatEvent[], type: T) => events.filter((e) => e.type === type).map((e) => e.data as EventPayloads[T]);
const lastText = () => all(genie.events(id!), "assistant.message").at(-1)!.text;
const placed = () => all(genie.events(id!), "order.placed").length;

test("the demo tells the same story as the recording of the real backend", () => {
  const same = dishes.slice(0, 23); // the dishes the recorder had
  genie = new SampleBackend(me, () => now, same);
  const recorded = turns(streams.dinner, 6);
  for (const m of all(recorded, "message.received")) say(m.text);
  const mine = genie.events(id!);
  // Which cards, questions and results come, in which order. Tool calls may differ: the demo has no planner.
  const story = (events: ChatEvent[]) => events.map((e) => e.type).filter((t) => !/^(tool\.|agent\.|turn\.|results\.restaurants)/.test(t));
  assert.deepEqual(story(mine), story(recorded));
  for (const type of ["checkout.preview", "approval.requested"] as const) {
    const neutral = (events: ChatEvent[]) =>
      JSON.parse(JSON.stringify(all(events, type)).replace(/"prompt_id":"[^"]*"/g, '"prompt_id":"q"').replace(/"delivery_time_limit":"ok",/g, ""));
    assert.deepEqual(neutral(mine), neutral(recorded));
  }
  assert.deepEqual(
    all(mine, "results.comparison")[0]!.options.map((o) => o.dish),
    all(recorded, "results.comparison")[0]!.options.map((o) => o.dish),
  );
});

test("only a yes to the open question places an order, and only once", () => {
  let state = say("One masala dosa please");
  const old = state.promptId;
  say("maybe");
  assert.equal(placed(), 0);
  say("yes", old); // a reply to the question before
  assert.equal(placed(), 0);
  say("yes", null);
  assert.equal(placed(), 0);
  state = say("yes");
  assert.equal(placed(), 1);
  assert.equal(state.cart, null);
  say("yes", old);
  assert.equal(placed(), 1);
  assert.equal(genie.orders().length, 1);
});

test("a change to the cart ends the question, also after an approval", () => {
  say("Kadai paneer and two aloo paratha and one jeera rice");
  let state = say("yes");
  assert.equal(decide(state, now)?.kind, "approve");
  assert.equal(genie.setQuantity(state.cart!.items[0]!.dish_id, 2).ok, true);
  state = say("yes");
  assert.equal(placed(), 0);
  assert.equal(decide(state, now)?.kind, "confirm"); // a new preview of the new cart
  assert.equal(state.pending!.summary.total, genie.cart().total);
});

test("each approval needs its own yes", () => {
  say("12 kadai paneer please");
  const kinds = ["yes", "yes", "yes"].map((t) => decide(say(t), now)?.kind);
  assert.deepEqual(kinds, ["approve", "approve", undefined]);
  assert.equal(placed(), 1);
});

test("a price runs out after ten minutes", () => {
  say("One masala dosa please");
  now += 11 * 60_000;
  const state = say("yes");
  assert.equal(placed(), 0);
  assert.equal(decide(state, now)?.kind, "confirm");
});

test("nothing with an avoided allergen or outside the diet is ever offered or added", () => {
  say("No soy please, my friend is allergic");
  for (const text of ["veg hakka noodles", "lemon rice", "butter chicken", "chocolate brownie", "egg biryani", "Chinese food", "something spicy", "dessert"]) {
    say(text);
    const cart = genie.cart();
    assert.equal(cart.items.some((i) => i.allergens.some((a) => a === "soy" || a === "peanut") || i.veg_type !== "veg"), false, text);
  }
  const offered = all(genie.events(id!), "results.comparison").flatMap((c) => c.options.map((o) => dishes.find((d) => d.id === o.dish.dish_id)!));
  assert.ok(offered.length > 3);
  assert.ok(offered.every((d) => d.veg === "veg" && !d.allergens.includes("soy") && !d.allergens.includes("peanut")));
  assert.equal(genie.addDish(dishes.find((d) => d.name === "Lemon Rice")!.id).ok, false);
});

test("an unnamed reaction asks about this one dish, and a no adds nothing", () => {
  say("My throat closed up last time I ate out. One masala dosa please");
  assert.equal(genie.cart().items.length, 0);
  say("no");
  assert.equal(genie.cart().items.length, 0);
});

test("another restaurant's dish replaces the cart only after a yes", () => {
  say("Kadai paneer please");
  say("one masala dosa");
  assert.equal(genie.cart().restaurant_name, "Copper Ladle");
  say("yes");
  assert.equal(genie.cart().restaurant_name, "Banyan Tiffin Room");
  assert.equal(placed(), 0);
});

test("a stated limit is never passed, by message or by button", () => {
  say("Paneer under 300");
  say("1");
  const line = genie.cart().items[0]!;
  assert.ok(line.line_total < 300);
  assert.equal(genie.setQuantity(line.dish_id, 2).ok, false);
  say("make it two");
  assert.equal(genie.cart().items[0]!.quantity, 1);
});

test("an order can be cancelled until the kitchen starts, and then shows only what happened", () => {
  say("One masala dosa please");
  say("yes");
  now += 90_000;
  say("cancel my order");
  assert.equal(genie.orders()[0]!.status, "CANCELLED");
  assert.deepEqual(genie.orders()[0]!.timeline.filter((s) => s.reached).map((s) => s.status), ["PLACED", "ACCEPTED", "CANCELLED"]);
  say("One masala dosa please");
  say("yes");
  now += 5 * 60_000;
  say("cancel my order");
  assert.equal(genie.orders()[0]!.status, "PREPARING");
  assert.match(lastText(), /can't be cancelled any more/);
});

test("what it does not understand changes nothing and says so", () => {
  say("One masala dosa please");
  const before = genie.cart();
  const state = say("what is the capital of France");
  assert.deepEqual(genie.cart(), before);
  assert.match(lastText(), /This demo only knows/);
  assert.equal(decide(state, now)?.kind, "confirm"); // the order still waits
});

test("the person's history was played, not written: two orders, and one conversation left open", () => {
  const demo = demoBackend(me, () => now);
  assert.deepEqual(demo.orders().map((o) => o.status), ["DELIVERED", "DELIVERED"]);
  assert.equal(demo.cart().items.length, 0);
  const talks = demo.conversations();
  assert.equal(talks.length, 3);
  assert.ok(talks.every((c) => Date.parse(c.updated_at) < now));
});

test("the demo's time runs faster on request and never jumps back", () => {
  const clock = new DemoClock(1000);
  const seen = [clock.now()];
  for (const speed of [40, 1, 8]) {
    clock.run(speed);
    seen.push(clock.now());
  }
  assert.deepEqual([...seen].sort((a, b) => a - b), seen);
});
