/**
 * Folds the event stream into what the screen shows. Pure, so a live stream, a reconnect, a page restore
 * and the prototype's sample events all take the same path.
 *
 * - Events at or below `lastSeq` are dropped: that is the whole deduplication rule of the contract.
 * - A jump in `seq` means events were missed. Nothing after it is applied; `gap` asks for a resume.
 * - Unknown event types advance `lastSeq` and are otherwise ignored.
 * - Cards come only from structured data, never from the text of a reply.
 * - An order that waits for a yes lives in `pending`, apart from the turns: a question asked meanwhile must not
 *   make it disappear. Once it is void it stays void. Only a new `checkout.preview` starts another.
 */
import type {
  AgentActivity,
  ApprovalRequest,
  CartSnapshot,
  ChatEvent,
  CheckoutSummary,
  ComparisonResult,
  ConfirmationAction,
  DishCard,
  MenuResults,
  OrderTimeline,
  RestaurantResults,
} from "../contracts/chat.ts";
import { expiry } from "./decision.ts";

export interface ToolStep {
  kind: "tool";
  callId: number;
  tool: string;
  label: string;
  status: "running" | "ok" | "failed" | "uncertain";
  code: string | null;
  ms: number | null;
}

export interface NoteStep {
  kind: "safety" | "notice";
  check: string | null;
  text: string;
  details: AgentActivity["details"];
}

export type TraceStep = ToolStep | NoteStep;

export type Block =
  | { kind: "text"; text: string; source?: "open-meteo" }
  | { kind: "restaurants"; data: RestaurantResults }
  | { kind: "menu"; data: MenuResults }
  | { kind: "options"; data: ComparisonResult }
  | { kind: "question"; question: string; topic: string | null; promptId: string | null }
  | { kind: "checkout"; data: CheckoutSummary }
  | { kind: "order"; data: OrderTimeline }
  | { kind: "error"; code: string; message: string; recoverable: boolean };

export interface Turn {
  id: string;
  userText: string | null;
  /** The question this message answered, if it answered one. */
  inReplyTo: string | null;
  at: string;
  status: "running" | "completed" | "failed" | "interrupted";
  waiting: boolean;
  trace: TraceStep[];
  blocks: Block[];
  /** Dishes this turn put into the cart, from the difference between two cart snapshots. */
  added: string[];
}

export interface PendingOrder {
  summary: CheckoutSummary;
  /** When the server priced it; with expires_in_seconds this gives the end of its life. */
  at: string;
  /** The cart it was made from. Any other version makes it void. */
  cartVersion: number | null;
  confirmation: ConfirmationAction | null;
  approval: ApprovalRequest | null;
  /** changed: the cart moved on. withdrawn: the server no longer waits for an answer. Never set back to null. */
  void: "changed" | "withdrawn" | null;
}

export interface ChatState {
  lastSeq: number;
  gap: boolean;
  turns: Turn[];
  cart: CartSnapshot | null;
  pending: PendingOrder | null;
  order: OrderTimeline | null;
  /** What the person said yes to when that order was placed: the timeline itself carries no dishes. */
  bought: { orderId: string; summary: CheckoutSummary } | null;
  /** The only question a reply can answer now. Send it as in_reply_to. */
  promptId: string | null;
  phase: string | null;
  /** Full dish cards by id: options carry fewer fields, so their cards are completed from search results. */
  dishes: Record<string, DishCard>;
}

export const emptyChat: ChatState = {
  lastSeq: 0,
  gap: false,
  turns: [],
  cart: null,
  pending: null,
  order: null,
  bought: null,
  promptId: null,
  phase: null,
  dishes: {},
};

export function applyEvent(state: ChatState, event: ChatEvent): ChatState {
  if (event.seq <= state.lastSeq) return state;
  if (state.gap || event.seq !== state.lastSeq + 1) return { ...state, gap: true };

  const next: ChatState = { ...state, lastSeq: event.seq, turns: [...state.turns] };
  let at = next.turns.findIndex((t) => t.id === event.turn_id);
  if (at < 0) {
    next.turns.push({
      id: event.turn_id,
      userText: null,
      inReplyTo: null,
      at: event.at,
      status: "running",
      waiting: false,
      trace: [],
      blocks: [],
      added: [],
    });
    at = next.turns.length - 1;
  }
  const before = next.turns[at]!;
  const turn: Turn = { ...before, waiting: false, trace: [...before.trace], blocks: [...before.blocks] };
  next.turns[at] = turn;

  switch (event.type) {
    case "message.received":
      // A turn whose server died has no end of its own. The next message shows that it is over.
      next.turns = next.turns.map((t) => (t !== turn && t.status === "running" ? { ...t, status: "interrupted", waiting: false } : t));
      turn.userText = event.data.text;
      turn.inReplyTo = event.data.in_reply_to;
      next.promptId = null; // the old question can no longer be answered
      break;
    case "agent.activity":
      if (event.data.kind === "progress") turn.waiting = event.data.details.stage === "waiting";
      else
        turn.trace.push({
          kind: event.data.kind,
          check: event.data.check,
          text: event.summary,
          details: event.data.details,
        });
      if (event.data.check === "preview_invalidated") next.pending = voided(state.pending, "withdrawn");
      break;
    case "tool.started":
      turn.trace.push({
        kind: "tool",
        callId: event.data.call_id,
        tool: event.data.tool,
        label: event.data.label,
        status: "running",
        code: null,
        ms: null,
      });
      break;
    case "tool.completed": {
      const { call_id, ok, uncertain, code, duration_ms } = event.data;
      turn.trace = turn.trace.map((s) =>
        s.kind === "tool" && s.callId === call_id
          ? { ...s, status: uncertain ? "uncertain" : ok ? "ok" : "failed", code, ms: duration_ms }
          : s,
      );
      break;
    }
    case "results.restaurants":
      next.dishes = remember(state.dishes, [
        ...event.data.restaurants.flatMap((r) => r.dishes),
        ...(event.data.no_match?.closest ?? []),
      ]);
      turn.blocks.push({ kind: "restaurants", data: event.data });
      break;
    case "results.dishes":
      next.dishes = remember(state.dishes, event.data.restaurant.dishes);
      turn.blocks.push({ kind: "menu", data: event.data });
      break;
    case "results.comparison":
      turn.blocks.push({ kind: "options", data: event.data });
      break;
    case "clarification.requested": {
      const { question, kind, prompt_id } = event.data;
      turn.blocks.push({ kind: "question", question, topic: kind, promptId: prompt_id });
      break;
    }
    case "cart.updated":
      // Only looking at the cart shows what was put there by other means: this turn did not add it.
      if (turn.trace.findLast((s) => s.kind === "tool")?.tool !== "view_cart") turn.added = [...turn.added, ...newIn(event.data, state.cart)];
      Object.assign(next, withCart(state, event.data));
      break;
    case "checkout.preview":
      turn.blocks.push({ kind: "checkout", data: event.data });
      next.pending = {
        summary: event.data,
        at: event.at,
        cartVersion: state.cart?.cart_version ?? null,
        confirmation: null,
        approval: null,
        void: null,
      };
      break;
    case "confirmation.requested":
      // Also sent again, with a new prompt_id, for an order that waited through "maybe" or a question. It may only
      // be answered on the summary the person saw: a different total, or a void order, gets no button.
      if (state.pending && !state.pending.void && state.pending.summary.total === event.data.total)
        next.pending = { ...state.pending, confirmation: event.data, approval: null };
      break;
    case "approval.requested":
      if (state.pending && !state.pending.void) next.pending = { ...state.pending, approval: event.data };
      break;
    case "order.placed":
    case "order.status":
      next.order = event.data;
      turn.blocks.push({ kind: "order", data: event.data });
      if (event.type === "order.placed") {
        if (state.pending?.summary.total === event.data.total)
          next.bought = { orderId: event.data.order_id, summary: state.pending.summary };
        next.cart = null;
        next.pending = null;
      }
      break;
    case "assistant.message":
      turn.blocks.push({ kind: "text", text: event.data.text, ...(event.data.source && { source: event.data.source }) });
      break;
    case "error":
      turn.blocks.push({ kind: "error", ...event.data });
      break;
    case "turn.completed":
      turn.status = event.data.status;
      next.phase = event.data.phase;
      next.promptId = event.data.prompt_id;
      if (!asksAbout(state.pending, event.data.prompt_id)) next.pending = voided(state.pending, "withdrawn");
      break;
  }
  return next;
}

/** Does this prompt belong to the order that waits? */
function asksAbout(order: PendingOrder | null, promptId: string | null): boolean {
  if (!order || !promptId) return false;
  return order.confirmation?.prompt_id === promptId || order.approval?.prompt_id === promptId;
}

const voided = (order: PendingOrder | null, why: "changed" | "withdrawn"): PendingOrder | null =>
  order && { ...order, void: order.void ?? why };

/** The cart as the server last had it: an older copy never replaces a newer one. */
function withCart(state: ChatState, cart: CartSnapshot): Pick<ChatState, "cart" | "pending"> {
  if (state.cart && cart.cart_version < state.cart.cart_version) return state;
  const moved = state.pending !== null && !(state.pending.cartVersion === null ? holds(cart, state.pending.summary) : cart.cart_version === state.pending.cartVersion);
  return { cart, pending: moved ? voided(state.pending, "changed") : state.pending };
}

/** Whether this is the cart the order was made from: for an order whose cart never came through this stream. */
const holds = (cart: CartSnapshot, order: CheckoutSummary): boolean =>
  cart.total === order.total &&
  cart.items.length === order.items.length &&
  order.items.every((i) => cart.items.some((c) => c.dish_id === i.dish_id && c.quantity === i.quantity));

/** A cart that came back from one of the cart buttons, not from the chat. */
export function applyCart(state: ChatState, cart: CartSnapshot): ChatState {
  const next = { ...state, ...withCart(state, cart) };
  // The question about the old order is gone with it; a question about options still stands.
  return next.pending?.void && asksAbout(state.pending, state.promptId) ? { ...next, promptId: null } : next;
}

/**
 * The cart as the server has it now, when a conversation is opened again: orders and changes made elsewhere have moved
 * it on since the last event here. An empty cart ends any order that waited for a yes.
 */
export function syncCart(state: ChatState, cart: CartSnapshot): ChatState {
  if (cart.items.length) return applyCart(state, cart);
  const next = { ...state, cart: null, pending: voided(state.pending, "changed") };
  return asksAbout(state.pending, state.promptId) ? { ...next, promptId: null } : next;
}

/** The followed order, read again from the server. A late answer never moves it back. */
export function applyOrder(state: ChatState, order: OrderTimeline): ChatState {
  if (state.order?.order_id !== order.order_id) return state;
  const reached = (o: OrderTimeline) => o.steps.filter((s) => s.reached).length;
  return reached(order) < reached(state.order) ? state : { ...state, order };
}

/** The profile or the address changed: an order made under the old one may not be agreed to any more. */
export const withdraw = (state: ChatState): ChatState => ({
  ...state,
  pending: voided(state.pending, "withdrawn"),
  promptId: asksAbout(state.pending, state.promptId) ? null : state.promptId,
});

/**
 * The server no longer waits for an answer to the question on screen: another chat, another device or the clock
 * overtook it. It loses its buttons at once, and the cart takes the place of the order. An order whose price ran out
 * stays on screen as just that, with its own way to a new one.
 */
export const closeQuestion = (state: ChatState, now: number): ChatState => {
  const until = state.pending && expiry(state.pending);
  return { ...(until !== null && now >= until ? state : withdraw(state)), promptId: null, phase: "idle" };
};

/** The running turn, given up by the server without a last event. Whatever waited for a yes no longer does. */
export function cutOff(state: ChatState): ChatState {
  const last = state.turns.at(-1);
  if (last?.status !== "running") return state;
  const turns = [...state.turns.slice(0, -1), { ...last, status: "interrupted" as const, waiting: false }];
  return { ...state, turns, promptId: null, pending: voided(state.pending, "withdrawn") };
}

/** Call before replaying the missed events from `lastSeq`. */
export const resume = (state: ChatState): ChatState => (state.gap ? { ...state, gap: false } : state);

export function foldEvents(events: readonly ChatEvent[], from: ChatState = emptyChat): ChatState {
  return events.reduce(applyEvent, from);
}

const newIn = (cart: CartSnapshot, before: CartSnapshot | null): string[] =>
  cart.items
    .filter((i) => i.quantity > (before?.items.find((b) => b.dish_id === i.dish_id)?.quantity ?? 0))
    .map((i) => i.dish_id);

function remember(known: Record<string, DishCard>, seen: DishCard[]): Record<string, DishCard> {
  return { ...known, ...Object.fromEntries(seen.map((d) => [d.dish_id, d])) };
}
