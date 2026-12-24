import assert from "node:assert/strict";
import { test } from "node:test";

import { streams } from "../../fixtures/screens.ts";
import { decide } from "../chat/decision.ts";
import { toldInReply } from "../chat/notes.ts";
import { applyCart, applyEvent, closeQuestion, cutOff, foldEvents, syncCart, withdraw } from "../chat/reducer.ts";
import type { ChatEvent } from "../contracts/chat.ts";
import type { CartOut } from "../contracts/rest.ts";
import { ApiError, NoAnswer, type Call } from "./api.ts";
import { ChatLink, isRunning, withOutgoing } from "./chat-link.ts";
import { toSnapshot } from "./convert.ts";
import { hereAt, listed, titleOf } from "./places.ts";
import { frames } from "./sse.ts";

const ID = "5d098406-1111-4222-8333-444455556666";
const { dinner } = streams;
const firstTurn = dinner.filter((e) => e.turn_id === dinner[0]!.turn_id);
const bytes = (text: string) => new TextEncoder().encode(text);
const wire = (e: ChatEvent) => `id: ${e.seq}\nevent: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`;
const body = (...parts: (string | Uint8Array)[]) =>
  new ReadableStream<Uint8Array>({
    start(c) {
      for (const p of parts) c.enqueue(typeof p === "string" ? bytes(p) : p);
      c.close();
    },
  });

// ---------------------------------------------------------------- frames

test("frames are read whole however the network cuts them", async () => {
  const text = 'id: 1\r\nevent: a\r\ndata: {"x":"₹é"}\r\n\r\n: keepalive\n\nevent: b\ndata: 1\ndata: 2\n\nid: 3\ndata: half';
  const all = bytes(text);
  for (const size of [1, 2, 3, 7, all.length]) {
    const parts = [];
    for (let i = 0; i < all.length; i += size) parts.push(all.slice(i, i + size));
    const got = [];
    for await (const f of frames(body(...parts))) got.push(f);
    assert.deepEqual(got, [
      { id: "1", event: "a", data: '{"x":"₹é"}' },
      { id: null, event: "b", data: "1\n2" },
    ]);
  }
});

// ---------------------------------------------------------------- the connection

interface Try {
  path: string;
  call?: Call;
}
type Answer = () => Response | Error;
const stream = (...events: ChatEvent[]) => () => new Response(body(...events.map(wire)));
/** A stream that breaks off after these events. */
const broken = (...events: ChatEvent[]) => () =>
  new Response(
    new ReadableStream<Uint8Array>({
      start: (c) => c.enqueue(bytes(events.map(wire).join(""))),
      pull: (c) => c.error(new TypeError("network error")),
    }),
  );

/** An API that gives the prepared answers in turn and writes down what was asked. */
function fake(answers: Record<string, Answer[]>, options: { silence?: number; online?: boolean } = {}) {
  const tries: Try[] = [];
  const next = (path: string, call?: Call) => {
    tries.push({ path, call });
    const key = Object.keys(answers).find((k) => path.includes(k));
    const all = key ? answers[key]! : [];
    const answer = all.length > 1 ? all.shift()! : all[0];
    if (!answer) throw new Error(`nothing prepared for ${path}`);
    const got = answer();
    if (got instanceof Error) throw got;
    return got;
  };
  const started: string[] = [];
  let settled = 0;
  const link = new ChatLink({
    api: { open: async (path, call) => next(path, call), json: async <T,>(path: string, call?: Call) => (await next(path, call).json()) as T },
    onStart: (id) => started.push(id),
    onSettled: () => settled++,
    wait: () => 1,
    silence: options.silence ?? 2000,
    online: () => options.online ?? true,
    now: () => Date.parse(dinner[0]!.at) + 60_000,
  });
  const until = async (what: () => boolean) => {
    for (let i = 0; i < 400 && !what(); i++) await new Promise((r) => setTimeout(r, 5));
    assert.ok(what(), "it never came to that");
  };
  return { link, tries, started, settled: () => settled, until, now: () => link.getSnapshot() };
}
const summary = (last_seq: number, running: string | null = null, asking: string | null = null) => () => Response.json({ id: ID, last_seq, running_turn_id: running, awaiting_reply_to: asking });
const text = firstTurn[0]!.type === "message.received" ? firstTurn[0]!.data.text : "";
const ids = (tries: Try[]) => tries.filter((t) => t.path.endsWith("/messages")).map((t) => (t.call!.body as { client_message_id: string }).client_message_id);

test("the first message starts a conversation, and its stream becomes the screen", async () => {
  const t = fake({ messages: [stream(...firstTurn)], conversations: [summary(0)] });
  t.link.open(null);
  assert.deepEqual(await t.link.send(text, null), { ok: true });
  await t.until(() => t.settled() === 1);
  assert.deepEqual(t.started, [ID]);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
  assert.equal(t.now().outgoing, null);
});

test("a stream that breaks off is taken up after the last event, without sending the message again", async () => {
  const t = fake({ messages: [broken(...firstTurn.slice(0, 4))], "events?after=4": [stream(...firstTurn.slice(2, 9))], events: [stream(...firstTurn)], conversations: [summary(0)] });
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.settled() === 1);
  assert.equal(ids(t.tries).length, 1);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
});

test("a missing event is asked for, never skipped", async () => {
  const hole = [...firstTurn.slice(0, 3), ...firstTurn.slice(5)];
  const t = fake({ messages: [stream(...hole)], "events?after=3": [stream(...firstTurn.slice(3))], conversations: [summary(0)] });
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.settled() === 1);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
});

test("a message without an answer is sent again with the same id", async () => {
  const lost: Answer = () => new NoAnswer("x");
  const down: Answer = () => new ApiError(502, "BACKEND_UNREACHABLE", "x");
  const t = fake({ messages: [lost, down, stream(...firstTurn)], conversations: [summary(0)] });
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.settled() === 1);
  assert.equal(ids(t.tries).length, 3);
  assert.equal(new Set(ids(t.tries)).size, 1);
});

test("after giving up, the same words keep their id and other words get a new one", async () => {
  const lost: Answer = () => new NoAnswer("x");
  const t = fake({ messages: [lost], events: [stream()], conversations: [summary(0)] });
  t.link.open(null);
  const sent = await t.link.send("yes", "q_1");
  assert.equal(sent.ok, false);
  await t.link.send("yes", "q_1");
  await t.link.send("yes", "q_2"); // the same word under another question is another answer
  const all = ids(t.tries);
  assert.equal(new Set(all.slice(0, 12)).size, 1);
  assert.notEqual(all[12], all[0]);
});

test("a busy Genie gives the text back and shows the reply that runs", async () => {
  const busy: Answer = () => new ApiError(409, "TURN_IN_PROGRESS", "x", { conversation_id: ID });
  const t = fake({ messages: [busy], events: [stream(...firstTurn)], conversations: [summary(0)] });
  t.link.open(null);
  const sent = await t.link.send("something else", null);
  assert.equal(sent.ok, false);
  await t.until(() => t.now().chat.turns.length === 1 && !isRunning(t.now().chat));
  assert.equal(ids(t.tries).length, 1);
});

test("two presses send one message", async () => {
  const t = fake({ messages: [stream(...firstTurn)], conversations: [summary(0)] });
  t.link.open(null);
  const [a, b] = await Promise.all([t.link.send("yes", "q_1"), t.link.send("yes", "q_1")]);
  assert.deepEqual([a.ok, b.ok], [true, false]);
  assert.equal(ids(t.tries).length, 1);
});

test("an opened conversation is replayed, and a running turn is followed to its end", async () => {
  const cut = firstTurn.length - 3;
  const t = fake({ "events?after=0": [stream(...firstTurn.slice(0, cut))], events: [stream(...firstTurn.slice(cut))], "?limit=1": [summary(cut, "turn")] });
  t.link.open(ID);
  assert.equal(t.now().loading, true);
  await t.until(() => t.settled() === 1);
  assert.equal(t.now().loading, false);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
});

test("a turn whose server died is shown as cut off", async () => {
  const part = firstTurn.slice(0, 5);
  const t = fake({ "events?after=0": [stream(...part)], events: [stream()], "?limit=1": [summary(5)] });
  t.link.open(ID);
  await t.until(() => t.settled() === 1);
  assert.equal(t.now().chat.turns[0]!.status, "interrupted");
});

test("silence is not trusted: without a sign of life the events are asked for again", async () => {
  const silent: Answer = () => new Response(new ReadableStream<Uint8Array>({ start: (c) => c.enqueue(bytes(wire(firstTurn[0]!))) }));
  const t = fake({ messages: [silent], events: [stream(...firstTurn.slice(1))], conversations: [summary(0)] }, { silence: 40 });
  // The fake does not pass the signal on, so the stream is ended the way fetch would do it.
  const open = t.link["options"].api.open;
  t.link["options"].api.open = async (path, call) => {
    const answer = await open(path, call);
    if (!path.endsWith("/messages")) return answer;
    const through = new TransformStream<Uint8Array, Uint8Array>();
    void answer.body!.pipeTo(through.writable, { signal: call!.signal }).catch(() => undefined);
    return new Response(through.readable);
  };
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.settled() === 1);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
});

test("a conversation of somebody else is gone, not empty", async () => {
  const t = fake({ "?limit=1": [() => new ApiError(404, "NOT_FOUND", "x")], events: [() => new ApiError(404, "NOT_FOUND", "x")] });
  t.link.open(ID);
  await t.until(() => t.now().problem === "gone");
});

test("a newer contract stops the screen instead of guessing", async () => {
  const t = fake({ messages: [() => new Response(body(`id: 1\ndata: ${JSON.stringify({ ...firstTurn[0], v: 2 })}\n\n`))], conversations: [summary(0)] });
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.now().problem === "outdated");
});

test("a control frame without a number changes nothing", async () => {
  const replay = 'event: stream.replay\ndata: {"v":1,"type":"stream.replay","data":{"reason":"duplicate_message","turn_id":"x"}}\n\n';
  const t = fake({ messages: [() => new Response(body(replay, ...firstTurn.map(wire)))], conversations: [summary(0)] });
  t.link.open(null);
  await t.link.send(text, null);
  await t.until(() => t.settled() === 1);
  assert.deepEqual(t.now().chat, foldEvents(firstTurn));
});

test("a message shows at once and only until the server has it", () => {
  const shown = withOutgoing(foldEvents(firstTurn), { clientId: "c", text: "hi", inReplyTo: null, at: "2026-12-23T10:00:00Z" });
  assert.equal(shown.turns.at(-1)!.userText, "hi");
  assert.equal(isRunning(shown), true);
});

// ---------------------------------------------------------------- carts and orders that wait

const cart = (version: number, quantity = 1, problems: { code: string; message: string }[] = []): CartOut => ({
  version,
  restaurant: { id: "R901", name: "Copper Ladle" },
  items: [
    {
      dish: { id: "D9001", restaurant_id: "R901", name: "Dal", name_flagged: false, variant: null, price: 200, veg_type: "veg", jain_friendly: false, spice_level: 2, allergens: ["dairy"], inferred_allergens: [], rating: 4, prep_minutes: 10, eta_minutes: 20, exceeds_default_budget: false, badges: [], why: [], misses: [] },
      quantity,
      unit_price: 200,
      line_total: 200 * quantity,
      problems,
    },
  ],
  spending: { total: 200 * quantity },
  eta_minutes: 20,
  constraints: { diet: null, avoid_allergens: [], avoid_other: ["sesame"], max_total: null, max_total_exclusive: false, max_eta_minutes: null, max_spice: null },
  checkout: { ready: problems.length === 0, blocking: problems, confirmations_required: [{ code: "OVER_BUDGET", message: "x" }] },
  last_action: null,
});

test("the cart of the REST API reads like the one of the stream", () => {
  const problem = { code: "ALLERGEN_CONFLICT", message: "Dal contains dairy." };
  const snapshot = toSnapshot(cart(4, 2, [problem]));
  assert.deepEqual([snapshot.cart_version, snapshot.total, snapshot.items[0]!.quantity], [4, 400, 2]);
  assert.deepEqual(snapshot.items[0]!.problems, [problem.message]);
  assert.deepEqual(snapshot.blocking, []); // it stands at the dish already
  assert.deepEqual(snapshot.limits!.avoid_allergens, ["sesame"]);
  assert.equal(snapshot.ready_for_checkout, false);
});

const asked = dinner.findIndex((e) => e.type === "confirmation.requested");
const end = dinner.findIndex((e, i) => i > asked && e.type === "turn.completed");
const waiting = foldEvents(dinner.slice(0, end + 1));

test("a changed profile withdraws the order that waits, and its question", () => {
  assert.ok(waiting.pending && !waiting.pending.void && waiting.promptId);
  const after = withdraw(waiting);
  assert.deepEqual([after.pending!.void, after.promptId], ["withdrawn", null]);
});

test("the same cart read again keeps the order that waits; another one ends it", () => {
  assert.equal(syncCart(waiting, waiting.cart!).pending!.void, null);
  const other = { ...waiting.cart!, cart_version: waiting.cart!.cart_version + 1 };
  assert.equal(applyCart(waiting, other).pending!.void, "changed");
});

test("a turn that is given up takes the question of its order with it", () => {
  const midway = foldEvents(dinner.slice(0, asked + 1));
  const after = cutOff(midway);
  assert.deepEqual([after.turns.at(-1)!.status, after.promptId, after.pending!.void], ["interrupted", null, "withdrawn"]);
});

const known = (last_seq: number, awaiting_reply_to: string | null) => ({ id: ID, last_seq, awaiting_reply_to, running_turn_id: null, turn_count: 1, title: "", phase: "", created_at: "", updated_at: "" });

test("a question the server no longer waits for loses its buttons, and only that one", async () => {
  const events = dinner.slice(0, end + 1);
  const open = async (asking: string | null) => {
    const t = fake({ events: [stream(...events)], "?limit=1": [summary(events.at(-1)!.seq, null, asking)] });
    t.link.open(ID);
    await t.until(() => t.settled() === 1);
    return t;
  };
  const still = await open(waiting.promptId);
  assert.deepEqual(still.now().chat, waiting);
  still.link.check(known(waiting.lastSeq - 1, null)); // an answer from before the last events says nothing about them
  still.link.check({ ...known(waiting.lastSeq, null), id: "another" });
  assert.deepEqual(still.now().chat, waiting);
  still.link.check(known(waiting.lastSeq, null));
  assert.equal(decide(still.now().chat, Date.parse(waiting.pending!.at)), null);
  assert.deepEqual([still.now().chat.pending!.void, still.now().chat.promptId], ["withdrawn", null]);
  still.link.check(known(waiting.lastSeq, waiting.promptId)); // nothing but an event opens a question
  assert.equal(still.now().chat.promptId, null);

  const overtaken = await open(null); // already so when the conversation is opened
  assert.equal(overtaken.now().chat.promptId, null);
});

test("the list read while a yes is on its way does not take back the next question", async () => {
  // The server had begun the turn when it wrote the list, so it named no open question, with the number this page still had.
  const { feast } = streams;
  const asks = feast.findIndex((e) => e.type === "confirmation.requested");
  const seen = feast.filter((e) => e.seq <= feast.find((e, i) => i > asks && e.type === "turn.completed")!.seq);
  const next = feast.slice(seen.length).filter((e, _, rest) => e.turn_id === rest[0]!.turn_id);
  assert.ok(next.some((e) => e.type === "approval.requested"));
  const before = foldEvents(seen);
  const t = fake({ messages: [stream(...next)], events: [stream(...seen)], "?limit=1": [summary(before.lastSeq, null, before.promptId)] });
  t.link.open(ID);
  await t.until(() => t.settled() === 1);
  const sent = t.link.send("yes", before.promptId);
  t.link.check(known(before.lastSeq, null));
  await sent;
  await t.until(() => t.settled() === 2);
  assert.deepEqual(t.now().chat, foldEvents([...seen, ...next]));
  assert.ok(decide(t.now().chat, Date.parse(next.at(-1)!.at)));
});

test("a price that ran out keeps saying so when the server closes the question", () => {
  const late = Date.parse(waiting.pending!.at) + 601_000;
  assert.equal(decide(closeQuestion(waiting, late), late)?.kind, "expired");
  assert.equal(decide(closeQuestion(waiting, late - 60_000), late - 60_000), null);
});

test("looking at the cart is not adding to it", () => {
  const seq = waiting.lastSeq;
  const base = { v: 1 as const, conversation_id: ID, turn_id: "t-new", at: "2026-12-23T10:00:00Z", summary: "" };
  const events = (tool: string) =>
    [
      { ...base, seq: seq + 1, type: "message.received", data: { text: "checkout", in_reply_to: null, client_message_id: "c" } },
      { ...base, seq: seq + 2, type: "tool.started", data: { call_id: 1, tool, label: "x", args: {}, origin: "planner" } },
      { ...base, seq: seq + 3, type: "cart.updated", data: toSnapshot(cart(99, 9)) },
    ] as ChatEvent[];
  assert.deepEqual(events("view_cart").reduce(applyEvent, waiting).turns.at(-1)!.added, []);
  assert.deepEqual(events("add_to_cart").reduce(applyEvent, waiting).turns.at(-1)!.added, ["D9001"]);
});

test("a restriction from another chat is told once: in the reply, or beside it if there is none", () => {
  const note = { kind: "safety" as const, check: "restrictions", text: "x", details: { inherited: true } };
  const [turn] = waiting.turns;
  assert.equal(toldInReply(note, { ...turn!, blocks: [{ kind: "text", text: "Hello" }] }), true);
  assert.equal(toldInReply(note, { ...turn!, blocks: [] }), false);
  assert.equal(toldInReply({ ...note, details: {} }, { ...turn!, blocks: [{ kind: "text", text: "Hello" }] }), false);
});

// ---------------------------------------------------------------- addresses and titles

test("an address of the app shows one place, any other none", () => {
  assert.deepEqual(hereAt("/"), { where: "chat", talk: null });
  assert.deepEqual(hereAt(`/c/${ID}`), { where: "chat", talk: ID });
  assert.deepEqual(hereAt(`/orders/${ID}`), { where: { order: ID } });
  for (const bad of ["/c/1", "/c/", "/prototype", `/orders/${ID}/x`, "//x"]) assert.equal(hereAt(bad), null);
});

test("titles read like headings", () => {
  assert.equal(titleOf("show me desserts"), "Desserts");
  assert.equal(titleOf("one masala dosa please"), "One masala dosa");
  assert.equal(titleOf("Hi genie, can you get me a pizza?"), "A pizza");
  assert.equal(titleOf("hello"), "Hello");
  assert.equal(titleOf("checkout"), "Order from your cart");
  assert.equal(titleOf("please"), "Please");
  assert.equal(titleOf("x".repeat(60)), `X${"x".repeat(59)}…`);
});

test("a conversation without a message is not listed, the open one always is", () => {
  const c = { id: "a", title: "one idli", phase: "idle", awaiting_reply_to: null, turn_count: 1, last_seq: 3, running_turn_id: null, created_at: "2026-12-23T10:00:00Z", updated_at: "2026-12-23T10:00:00Z" };
  const all = listed([c, { ...c, id: "b", turn_count: 0 }], { id: "b", text: "show me biryani food", now: 0 });
  assert.deepEqual(all.map((x) => [x.id, x.title]), [["b", "Biryani food"], ["a", "One idli"]]);
});
