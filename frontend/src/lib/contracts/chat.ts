/**
 * The chat event contract, version 1. Mirrors backend/app/schemas/chat.py; docs/chat-api.md explains it.
 * `scripts/check-fixtures.sh` validates our sample events against the backend's own models.
 */

export type VegType = "veg" | "egg" | "nonveg";

export interface DishCard {
  dish_id: string;
  name: string;
  price: number;
  veg_type: VegType | null;
  /** 0 (not spicy) to 5. */
  spice: number | null;
  rating: number | null;
  eta_minutes: number | null;
  allergens: string[];
  restaurant_id: string | null;
  restaurant_name: string | null;
  /** Why it is safe, from the filters the server applied: ["veg", "no peanut"]. */
  receipt: string[];
}

export interface RestaurantCard {
  restaurant_id: string;
  name: string;
  cuisine: string | null;
  rating: number | null;
  accepting_orders: boolean;
  matching_dishes: number | null;
  note: string | null;
  dishes: DishCard[];
}

export interface RestaurantResults {
  query: string | null;
  total_matches: number;
  restaurants: RestaurantCard[];
  no_match: {
    summary: string;
    blocked_for_safety: Record<string, number> | null;
    closest: DishCard[];
  } | null;
}

export interface MenuResults {
  restaurant: RestaurantCard;
  hidden_for_safety: number;
}

export interface ComparisonResult {
  prompt_id: string | null;
  /** Offered instead of what was asked; nothing was added. */
  alternative: boolean;
  options: { index: number; dish: DishCard }[];
  cheapest: number | null;
  fastest: number | null;
  mildest: number | null;
}

export interface CartLine {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string | null;
  spice: number | null;
  allergens: string[];
  /** Why this item blocks checkout now. */
  problems: string[];
}

export interface CartLimits {
  diet?: string | null;
  avoid_allergens?: string[] | null;
  max_total?: number | null;
  max_total_exclusive?: boolean | null;
  max_eta_minutes?: number | null;
  max_spice?: number | null;
}

export interface CartSnapshot {
  cart_version: number;
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartLine[];
  total: number;
  eta_minutes: number | null;
  limits: CartLimits | null;
  ready_for_checkout: boolean;
  blocking: { code?: string; message?: string }[];
  approvals_needed: string[];
  last_action: string | null;
}

export type CheckStatus = "ok" | "fail" | "needs_approval" | "not_guaranteed";

export interface CheckoutSummary {
  restaurant_id: string | null;
  restaurant_name: string;
  items: Pick<CartLine, "dish_id" | "name" | "quantity" | "unit_price" | "line_total">[];
  total: number;
  eta_minutes: number | null;
  deliver_to: string | null;
  expires_in_seconds: number | null;
  checks: Record<string, CheckStatus> | null;
  approvals_required: string[];
  allergen_notice: string | null;
}

export interface ReplyButton {
  label: string;
  /** Sent as the message text, with in_reply_to = prompt_id. */
  reply: string;
}

export interface ConfirmationAction {
  prompt_id: string | null;
  action: "place_order";
  total: number;
  held: boolean;
  accept: ReplyButton;
  decline: ReplyButton;
}

export interface ApprovalRequest {
  prompt_id: string | null;
  code: string;
  question: string;
  step: number;
  of: number;
  accept: ReplyButton;
  decline: ReplyButton;
}

export type OrderStatus = "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";

export interface OrderTimeline {
  source: "placed" | "track" | "cancel";
  order_id: string;
  status: OrderStatus;
  cancellable: boolean | null;
  restaurant_name: string | null;
  total: number | null;
  placed_at: string | null;
  estimated_delivery_at: string | null;
  steps: { status: OrderStatus; reached: boolean; at: string | null }[];
}

export interface AgentActivity {
  kind: "progress" | "safety" | "notice";
  check: string | null;
  details: Record<string, unknown>;
}

export interface ToolStarted {
  call_id: number;
  tool: string;
  label: string;
  args: Record<string, unknown>;
  origin: string;
}

export interface ToolCompleted {
  call_id: number;
  tool: string;
  ok: boolean;
  code: string | null;
  uncertain: boolean;
  duration_ms: number | null;
}

export interface EventPayloads {
  "message.received": { client_message_id: string; text: string; in_reply_to: string | null };
  "turn.started": { turn: number };
  "agent.activity": AgentActivity;
  "tool.started": ToolStarted;
  "tool.completed": ToolCompleted;
  "results.restaurants": RestaurantResults;
  "results.dishes": MenuResults;
  "results.comparison": ComparisonResult;
  "clarification.requested": { question: string; kind: string | null; prompt_id: string | null };
  "cart.updated": CartSnapshot;
  "checkout.preview": CheckoutSummary;
  "confirmation.requested": ConfirmationAction;
  "approval.requested": ApprovalRequest;
  "order.placed": OrderTimeline;
  "order.status": OrderTimeline;
  /** `source`: whose data the text quotes. It has to be credited beside it. */
  "assistant.message": { text: string; prompt_id: string | null; source?: "open-meteo" };
  error: { code: string; message: string; recoverable: boolean };
  "turn.completed": {
    status: "completed" | "failed" | "interrupted";
    phase: string | null;
    prompt_id: string | null;
  };
}

export type EventType = keyof EventPayloads;

/** One frame of the stream. `seq` is gapless within a conversation and doubles as the SSE id. */
export type ChatEvent = {
  [T in EventType]: {
    v: 1;
    seq: number;
    type: T;
    conversation_id: string;
    turn_id: string;
    at: string;
    summary: string;
    data: EventPayloads[T];
  };
}[EventType];

/** Request body of POST /api/conversations/{id}/messages. */
export interface MessageIn {
  client_message_id: string;
  text: string;
  in_reply_to: string | null;
}
