import type { ApprovalRequest, ReplyButton } from "../contracts/chat.ts";
import type { ChatState, PendingOrder } from "./reducer.ts";

/** What the person can do about the order they were shown. Null: nothing waits, so the cart is shown instead. */
export type Decision =
  | {
      kind: "confirm" | "approve";
      order: PendingOrder;
      approval: ApprovalRequest | null;
      /** The question on screen. Buttons send exactly this id, never "whatever is current". */
      promptId: string;
      accept: ReplyButton;
      decline: ReplyButton;
      until: number | null;
    }
  | { kind: "answering" | "expired"; order: PendingOrder };

export const expiry = (order: PendingOrder): number | null =>
  order.summary.expires_in_seconds === null ? null : Date.parse(order.at) + order.summary.expires_in_seconds * 1000;

export function decide(chat: ChatState, now: number): Decision | null {
  const order = chat.pending;
  if (!order || order.void) return null;
  if (chat.turns.at(-1)?.status === "running") return { kind: "answering", order };
  const until = expiry(order);
  if (until !== null && now >= until) return { kind: "expired", order };
  const ask = order.approval ?? order.confirmation;
  if (!ask?.prompt_id || ask.prompt_id !== chat.promptId) return null;
  return {
    kind: order.approval ? "approve" : "confirm",
    order,
    approval: order.approval,
    promptId: ask.prompt_id,
    accept: ask.accept,
    decline: ask.decline,
    until,
  };
}

/**
 * Which question a typed message answers. The person can only have answered what was on screen while they wrote,
 * so the draft keeps the prompt of its last keystroke. If Genie asked something new since, `moved` holds the
 * message back once, so that a "yes" typed for one question never reaches another.
 */
export function bindDraft(typedUnder: string | null, current: string | null): { replyTo: string | null; moved: boolean } {
  return { replyTo: typedUnder === current ? current : null, moved: current !== null && typedUnder !== current };
}

type Open = Extract<Decision, { kind: "confirm" | "approve" }>;

/**
 * Which of the yeses this is, and what pressing it really does. An order that still needs an approval is not placed by
 * the first yes, so that button must not say so.
 */
export function step(ask: Open): { now: number; of: number; label: string; then: string | null } {
  const gates = ask.approval?.of ?? ask.order.summary.approvals_required.length;
  const now = ask.approval ? 1 + ask.approval.step : 1;
  const last = now === 1 + gates;
  return {
    now,
    of: 1 + gates,
    label: last ? (ask.approval ? "Approve and place order" : "Place order") : ask.approval ? "Approve and continue" : "Confirm these items",
    then: last ? null : "Nothing is placed yet. Genie asks about the amount next.",
  };
}
