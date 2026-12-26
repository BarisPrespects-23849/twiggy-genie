/**
 * What became of an order while the conversation went on. The card of an order stands in the newest exchange. Once
 * something else was said, its later steps stand between the messages, each where it happened. They are worked out from
 * the times the server gives, so a reload shows the same lines and none can come twice.
 */
import type { OrderStatus, OrderTimeline } from "../contracts/chat.ts";
import type { Turn } from "./reducer.ts";

export interface Update {
  status: OrderStatus;
  at: string;
}

/** The steps to show after each turn, by the id of the turn. */
export function updates(turns: Turn[], order: OrderTimeline | null): Record<string, Update[]> {
  const from = order ? turns.findLastIndex((t) => t.blocks.some((b) => b.kind === "order" && b.data.order_id === order.order_id)) : -1;
  if (!order || from < 0 || from === turns.length - 1) return {};
  const told = turns[from]!.blocks.findLast((b) => b.kind === "order");
  const known = told?.kind === "order" ? order.steps.findIndex((s) => s.status === told.data.status) : -1;
  const lines: Record<string, Update[]> = {};
  for (const [i, { status, at, reached }] of order.steps.entries()) {
    if (i <= known || !reached || !at) continue;
    const turn = turns.findLast((t, n) => n === from || (n > from && Date.parse(t.at) <= Date.parse(at)))!;
    (lines[turn.id] ??= []).push({ status, at });
  }
  return lines;
}
