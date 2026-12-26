import assert from "node:assert/strict";
import { test } from "node:test";

import { screens, streams, turns } from "../../fixtures/screens.ts";
import type { CartSnapshot, ChatEvent, EventPayloads } from "../contracts/chat.ts";
import { clock, grouped } from "../format/index.ts";
import { arrival, type Sight } from "./arrival.ts";
import { bindDraft, decide, step } from "./decision.ts";
import { announcement, answers, cutShort, findings, listingNote, meaning, noteText, noteTone, inTheReply, safetyNotes, unread } from "./notes.ts";
import { applyCart, applyEvent, applyOrder, emptyChat, foldEvents, resume, syncCart, type ChatState } from "./reducer.ts";
import { condense } from "./reply.ts";

const { dinner, maybe, held, declined, late, cancelled, noodles, feast, trouble, meetha } = streams;
const at = (chat: ChatState, minutes = 0.1) => {
  const kind = decide(chat, Date.parse(chat.pending?.at ?? "2026-12-23T14:05:00Z") + minutes * 60_000);
  return kind && { kind: kind.kind, prompt: "promptId" in kind ? kind.promptId : null };
};
/** The next event of a stream, made by hand. */
const then = <T extends ChatEvent["type"]>(chat: ChatState, from: ChatEvent, type: T, data: EventPayloads[T]) =>
  applyEvent(chat, { ...from, seq: chat.lastSeq + 1, type, summary: "", data } as ChatEvent);

// ---------------------------------------------------------------- the stream

test("a repeated event changes nothing", () => {
  for (const events of Object.values(streams)) {
    const once = foldEvents(events);
    assert.equal(foldEvents(events, once), once);
    assert.deepEqual(foldEvents(events.flatMap((e) => [e, e])), once);
  }
});

test("a reconnect at any point ends in the same state", () => {
  const whole = foldEvents(dinner);
  for (let cut = 1; cut < dinner.length; cut += 7) {
    assert.deepEqual(foldEvents(dinner.slice(Math.max(0, cut - 5)), foldEvents(dinner.slice(0, cut))), whole);
  }
});

test("a missed event stops the screen until the stream is resumed", () => {
  const gap = applyEvent(foldEvents(dinner.slice(0, 5)), dinner[6]!);
  assert.equal(gap.gap, true);
  assert.equal(applyEvent(gap, dinner[7]!).lastSeq, 5);
  assert.deepEqual(foldEvents(dinner.slice(5), resume(gap)), foldEvents(dinner));
});

test("an unknown event type is skipped, not fatal", () => {
  const odd = { ...dinner[0]!, type: "something.new", data: {} } as unknown as ChatEvent;
  assert.equal(applyEvent(emptyChat, odd).lastSeq, 1);
});

// ---------------------------------------------------------------- the order that waits

test("the order is offered under the question that came with it, and is gone once placed", () => {
  const chat = foldEvents(turns(dinner, 4));
  assert.deepEqual(at(chat), { kind: "confirm", prompt: chat.promptId });
  assert.equal(chat.pending?.summary.total, 670);
  const placed = foldEvents(turns(dinner, 6));
  assert.equal(placed.pending, null);
  assert.equal(placed.cart, null);
  assert.equal(placed.order?.status, "PLACED");
});

test("“maybe” keeps the order and moves the Yes to the new question", () => {
  const first = foldEvents(turns(maybe, 1));
  const asked = foldEvents(turns(maybe, 2));
  assert.equal(asked.turns.at(-1)!.blocks.some((b) => b.kind === "checkout"), false); // no new summary came
  assert.deepEqual(at(asked), { kind: "confirm", prompt: asked.promptId });
  assert.notEqual(asked.promptId, first.promptId);
});

test("a question while the order waits does not lose it", () => {
  const chat = foldEvents(held);
  assert.deepEqual(at(chat), { kind: "confirm", prompt: chat.promptId });
  assert.equal(chat.pending?.confirmation?.held, true);
});

test("nothing can be answered while Genie reads the reply", () => {
  const reading = foldEvents(turns(dinner, 5).slice(0, turns(dinner, 4).length + 2));
  assert.deepEqual(at(reading), { kind: "answering", prompt: null });
});

test("every spending gate has its own question", () => {
  const prompts = [1, 2, 3].map((n) => at(foldEvents(turns(feast, n))));
  assert.deepEqual(prompts.map((p) => p?.kind), ["confirm", "approve", "approve"]);
  assert.equal(new Set(prompts.map((p) => p?.prompt)).size, 3);
});

test("a price that ran out cannot be accepted, and a fresh summary can", () => {
  assert.equal(at(foldEvents(turns(late, 1)), 9.9)?.kind, "confirm");
  assert.equal(at(foldEvents(turns(late, 1)), 10)?.kind, "expired");
  const fresh = foldEvents(late);
  assert.deepEqual(at(fresh), { kind: "confirm", prompt: fresh.promptId });
});

test("no, a failure, an interruption and a new search all withdraw the order", () => {
  for (const events of [declined, trouble, screens["cut-off"].events, turns(dinner, 3)]) {
    const chat = foldEvents(events);
    assert.equal(at(chat), null);
    assert.ok(chat.cart?.items.length); // the cart stays
  }
});

test("a void order is never revived, whatever is asked later", () => {
  const chat = foldEvents(turns(maybe, 1));
  const cart: CartSnapshot = { ...chat.cart!, cart_version: chat.cart!.cart_version + 1, total: 280 };
  const changed = applyCart(chat, cart);
  assert.equal(changed.pending?.void, "changed");
  assert.equal(changed.promptId, null);
  assert.equal(at(changed), null);
  // The server's own repeat of the question arrives late: still no button.
  const more = maybe.slice(turns(maybe, 1).length, turns(maybe, 2).length);
  assert.equal(at(foldEvents(more, changed)), null);
});

test("a confirmation for another total than the one shown gets no button", () => {
  const chat = foldEvents(turns(maybe, 1));
  const ask = { ...chat.pending!.confirmation!, prompt_id: "q_other000", total: 999 };
  const asked = then(chat, maybe[0]!, "confirmation.requested", ask);
  const done = then(asked, maybe[0]!, "turn.completed", { status: "completed", phase: "awaiting_confirmation", prompt_id: "q_other000" });
  assert.equal(at(done), null);
});

test("an older cart never replaces a newer one, and a re-read cart changes nothing", () => {
  const chat = foldEvents(turns(dinner, 4));
  assert.equal(applyCart(chat, { ...chat.cart!, cart_version: 1, total: 1 }).cart?.total, 670);
  assert.equal(at(applyCart(chat, { ...chat.cart! }))?.kind, "confirm");
});

test("changing the cart leaves a question about options open", () => {
  const chat = foldEvents(turns(dinner, 3));
  const changed = applyCart(chat, { ...chat.cart!, cart_version: 99 });
  assert.equal(changed.promptId, chat.promptId);
});

test("a typed answer belongs to the question on screen while it was typed", () => {
  assert.deepEqual(bindDraft("q_a", "q_a"), { replyTo: "q_a", moved: false });
  assert.deepEqual(bindDraft("q_a", "q_b"), { replyTo: null, moved: true });
  assert.deepEqual(bindDraft(null, "q_b"), { replyTo: null, moved: true });
  assert.deepEqual(bindDraft("q_a", null), { replyTo: null, moved: false });
});

test("a button speaks of placing the order only when that is what it does", () => {
  const button = (events: ChatEvent[]) => {
    const chat = foldEvents(events);
    const open = decide(chat, Date.parse(chat.pending!.at) + 1000);
    assert.ok(open && "promptId" in open);
    return step(open);
  };
  assert.deepEqual(button(turns(maybe, 1)), { now: 1, of: 1, label: "Place order", then: null });
  const gates = [1, 2, 3].map((n) => button(turns(feast, n)));
  assert.deepEqual(gates.map((g) => [g.now, g.of, g.label]), [
    [1, 3, "Confirm these items"],
    [2, 3, "Approve and continue"],
    [3, 3, "Approve and place order"],
  ]);
  for (const g of gates.slice(0, 2)) assert.match(g.then!, /Nothing is placed yet/);
});

test("a conversation that is opened again takes the cart as it is now", () => {
  const chat = foldEvents(turns(maybe, 1));
  const empty: CartSnapshot = { ...chat.cart!, items: [], total: 0, cart_version: chat.cart!.cart_version + 5 };
  const reopened = syncCart(chat, empty);
  assert.equal(reopened.cart, null);
  assert.equal(reopened.promptId, null);
  assert.equal(at(reopened), null);
  assert.equal(at(syncCart(chat, chat.cart!))?.kind, "confirm"); // nothing moved on: the order still waits
});

test("an order read again moves forward only, and only if it is the one followed", () => {
  const chat = foldEvents(turns(dinner, 7));
  const early = foldEvents(turns(dinner, 6)).order!;
  assert.equal(applyOrder(chat, early), chat);
  assert.equal(applyOrder(chat, { ...chat.order!, order_id: "ord_other" }), chat);
  assert.equal(applyOrder(foldEvents(turns(dinner, 6)), chat.order!).order?.status, chat.order!.status);
});

test("what was bought and what a turn added are kept for the screen", () => {
  const chat = foldEvents(turns(dinner, 6));
  assert.equal(chat.bought?.orderId, chat.order?.order_id);
  assert.equal(chat.bought?.summary.total, 670);
  assert.equal(chat.turns[1]!.added.length, 1); // "1" put one dish in
  assert.equal(chat.turns[0]!.added.length, 0);
});

// ---------------------------------------------------------------- what the person reads

test("an old order in the conversation no longer asks for a yes", () => {
  const turn = foldEvents(turns(dinner, 6)).turns[3]!;
  const reply = turn.blocks.find((b) => b.kind === "text")!;
  const past = condense(reply.text, turn.blocks, true);
  assert.equal(past.text, "Added 2 × Aloo Paratha (Large) and Jeera Rice.");
  assert.equal(past.shortened, true); // the fold keeps the whole reply
});

test("a short answer says what it was for", () => {
  const chat = foldEvents(turns(feast, 4));
  const meant = chat.turns.slice(1).map((t) => noteText(meaning(t)!));
  assert.deepEqual(meant, ["For the order as shown", "For going above your usual budget", "For an order above ₹2,000"]);
});

test("the buttons of a yes-or-no question say what they do", () => {
  assert.deepEqual(answers("unknown_allergy"), { no: "Leave it out", yes: "Add it anyway" });
  assert.deepEqual(answers("something_new"), { no: "No", yes: "Yes" });
});

test("text removed from a listing is told in plain words, any other note as it is", () => {
  const notes = foldEvents(held).turns.flatMap((t) => t.blocks.flatMap((b) => (b.kind === "restaurants" ? b.data.restaurants : []))).filter((r) => r.note);
  assert.ok(notes.length);
  assert.match(listingNote(notes[0]!.name, notes[0]!.note!), /^The listing of Steam and Stone had text written like instructions\./);
  assert.equal(listingNote("Dum House", "Opens at six."), "Dum House: Opens at six.");
});

test("amounts look the same in the server's question as beside it", () => {
  assert.equal(grouped("This order is ₹3480, above ₹2,000 and ₹500."), "This order is ₹3,480, above ₹2,000 and ₹500.");
});

test("a cancelled order reached only what it reached", () => {
  const { order } = foldEvents(cancelled);
  assert.equal(order?.status, "CANCELLED");
  assert.deepEqual(order.steps.filter((s) => s.reached).map((s) => s.status), ["PLACED", "CANCELLED"]);
});

test("a reply loses only what its card repeats word for word", () => {
  const short = (events: ChatEvent[]) => {
    const { blocks } = foldEvents(events).turns.at(-1)!;
    const text = blocks.find((b) => b.kind === "text")!;
    return condense(text.text, blocks);
  };
  assert.equal(
    short(turns(dinner, 1)).text,
    "Noted: I'll avoid soy from now on. Here are some options. Which one would you like? (Reply 1–3)",
  );
  assert.equal(
    short(turns(dinner, 4)).text,
    "Added 2 × Aloo Paratha (Large) and Jeera Rice. This amount needs a separate approval; I'll ask after your yes. Allergen details come from the restaurant's listing, so I can't guarantee them. Reply 'yes' to place this order, or tell me what to change.",
  );
  assert.match(short(noodles).text, /contains soy, which you avoid\. I haven't added anything\./);
  assert.match(short(turns(meetha, 1)).text, /Saffron Street/);
  assert.equal(short(turns(meetha, 1)).shortened, true); // Hinglish
  assert.equal(condense("Kuch aur text.", foldEvents(turns(dinner, 1)).turns[0]!.blocks).shortened, false);
});

test("green is for protections only", () => {
  const tones = (events: ChatEvent[]) => safetyNotes(foldEvents(events).turns.at(-1)!).map((n) => [n.check, noteTone(n)]);
  assert.deepEqual(tones(turns(dinner, 1)), [["restrictions", "protected"]]);
  assert.deepEqual(tones(noodles), [["no_substitution", "attention"]]);
  assert.deepEqual(tones(turns(maybe, 2)), [["consent_unclear", "attention"]]);
  assert.deepEqual(tones(turns(dinner, 2)), [["user_selection", "plain"]]);
});

test("a screen reader hears the warning and the whole reply", () => {
  const heard = announcement(foldEvents(noodles).turns.at(-1));
  assert.match(heard, /^No match for hakka noodles; nothing was added\. Every match .*Kadai Paneer at Copper Ladle/);
  assert.match(announcement(foldEvents(screens["cut-off"].events).turns.at(-1)), /cut off/);
});

test("a reply cut off while the order was being placed never says that nothing was ordered", () => {
  const placing = dinner.findIndex((e) => e.type === "tool.started" && e.data.tool === "place_order");
  const during = foldEvents(dinner.slice(0, placing + 1));
  const stop = { status: "interrupted", phase: null, prompt_id: null } as const;
  const told = cutShort(then(during, dinner[placing]!, "turn.completed", stop).turns.at(-1)!);
  assert.match(told!, /track my order/);
  assert.doesNotMatch(told!, /nothing was ordered/i);
  const before = foldEvents(dinner.slice(0, 5));
  assert.match(cutShort(then(before, dinner[4]!, "turn.completed", stop).turns.at(-1)!)!, /^Nothing was ordered/);
  assert.equal(cutShort(foldEvents(dinner).turns.at(-1)!), null);
});

test("a search that failed is history once the dish is in an order after all", () => {
  const { open, overtaken } = findings(foldEvents(turns(feast, 1)).turns[0]!);
  assert.deepEqual(open, []);
  assert.equal(overtaken.length, 1);
});

test("a dish that cannot be had is an ordinary answer, unless diet or allergies are the reason", () => {
  const base = safetyNotes(foldEvents(noodles).turns.at(-1)!)[0]!;
  const why = (details: Record<string, unknown>) => ({ ...base, details });
  assert.equal(noteTone(why({ reason: "not_sold_in_city", blocked_for_safety: null })), "plain");
  assert.equal(noteTone(why({ reason: "over_budget", blocked_for_safety: {} })), "plain");
  assert.equal(noteTone(why({ reason: "diet_or_allergens" })), "attention");
  assert.equal(noteTone(why({ reason: "limits", blocked_for_safety: { "ALLERGEN_CONFLICT:soy": 3 } })), "attention");
  assert.equal(inTheReply(why({ reason: "not_sold_in_city" })), true);
  assert.equal(inTheReply(why({ reason: "diet_or_allergens" })), false);
  assert.equal(noteTone({ ...base, check: "something_new" }), "attention");
});

test("sending again is offered only when no model answered, nothing was done, and no limit stands in the way", () => {
  const turn = foldEvents(noodles).turns.at(-1)!;
  const note = (text: string) => ({ kind: "notice" as const, check: "MODEL_UNAVAILABLE", text, details: {} });
  const step = (tool: string) => ({ kind: "tool" as const, callId: 1, tool, label: "", status: "ok" as const, code: null, ms: 1 });
  const reply = [{ kind: "text" as const, text: "Please send that again." }];
  const failed = { ...turn, blocks: reply, trace: [step("get_profile"), note("The AI didn't give a usable answer.")] };
  assert.equal(unread(failed), true);
  assert.equal(unread({ ...failed, trace: [step("get_profile")] }), false);
  assert.equal(unread({ ...failed, trace: [...failed.trace, note("Today's AI limit is reached.")] }), false);
  assert.equal(unread({ ...failed, trace: [...failed.trace, step("add_to_cart")] }), false);
});

test("the page of an order opens once, after the reply that placed it, and for nothing said later", () => {
  const base: Sight = { conversationId: "a", order: null, reading: false, running: false };
  const walk = (from: Sight, ...then: Partial<Sight>[]) => {
    let [seen, now] = [from, from];
    return then.map((change) => {
      const got = arrival(seen, (now = { ...now, ...change }));
      seen = got.seen;
      return got.open;
    });
  };
  // Placed, then thanked, then asked for more.
  assert.deepEqual(walk(base, { running: true }, { order: "o1" }, { running: false }, { running: true }, { running: false }, { running: true }, { running: false }), [null, null, "o1", null, null, null, null]);
  // The next order in the same conversation opens as well.
  assert.deepEqual(walk({ ...base, order: "o1" }, { running: true }, { order: "o2" }, { running: false }), [null, null, "o2"]);
  // Read back with a conversation, opened again, or left and entered.
  assert.deepEqual(walk({ ...base, reading: true }, { order: "o1" }, { reading: false }, { running: true }, { running: false }), [null, null, null, null]);
  assert.deepEqual(walk(base, { conversationId: "b", order: "o1" }, { conversationId: "a", order: null }), [null, null]);
  // The first message starts the conversation; an order placed in a turn that already ran when it was opened counts.
  assert.deepEqual(walk({ ...base, conversationId: null }, { running: true }, { conversationId: "a" }, { order: "o1" }, { running: false }), [null, null, null, "o1"]);
});

test("the time looks the same wherever it was written", () => {
  assert.equal(clock("2026-12-26T06:43:00Z"), "12:13 pm");
});
