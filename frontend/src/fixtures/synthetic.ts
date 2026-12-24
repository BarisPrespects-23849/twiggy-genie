/** Written by hand: what the recorder cannot produce, because it needs a crash or a rare reply. */
import type { ChatEvent, EventPayloads, EventType } from "../lib/contracts/chat.ts";

/** The server stopped in the last turn, before it changed the cart, and closed the turn when it came back. */
export function cutOff(events: ChatEvent[]): ChatEvent[] {
  const last = events.at(-1)!;
  const stop = events.find((e) => e.turn_id === last.turn_id && e.type === "tool.started" && e.data.tool === "add_to_cart")!;
  const kept = events.filter((e) => e.seq < stop.seq);
  const at = kept.at(-1)!;
  return [
    ...kept,
    {
      ...at,
      seq: at.seq + 1,
      type: "turn.completed",
      summary: "This reply was interrupted.",
      data: { status: "interrupted", phase: null, prompt_id: null },
    },
  ];
}

type Step = { [T in EventType]: [type: T, summary: string, data: EventPayloads[T]] }[EventType];

function record(steps: Step[]): ChatEvent[] {
  return steps.map(
    ([type, summary, data], i) =>
      ({
        v: 1,
        seq: i + 1,
        type,
        conversation_id: "00000000-0000-4000-8000-000000000901",
        turn_id: "00000000-0000-4000-8000-000000000902",
        at: new Date(Date.parse("2026-12-23T14:05:00Z") + i * 30).toISOString(),
        summary,
        data,
      }) as ChatEvent,
  );
}

const question =
  "You mentioned a reaction, but not to what. I can't check Masala Dosa (Regular) against it. Add 1 × Masala Dosa (Regular) anyway?";

export const unnamedReaction = record([
  ["message.received", "Message received.", { client_message_id: "sample-message-901", text: "My throat closed up last time I ate out. One masala dosa please", in_reply_to: null }],
  ["turn.started", "Working on it.", { turn: 1 }],
  ["agent.activity", "An unexplained reaction: nothing is added without your decision.", { kind: "safety", check: "unknown_allergy", details: {} }],
  ["clarification.requested", question, { question, kind: "unknown_allergy", prompt_id: "q_sample91" }],
  ["assistant.message", question, { text: question, prompt_id: "q_sample91" }],
  ["turn.completed", "Done.", { status: "completed", phase: "awaiting_action", prompt_id: "q_sample91" }],
]);
