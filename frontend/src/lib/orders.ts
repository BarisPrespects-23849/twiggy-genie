/**
 * An order as the tracking page shows it. It can come from the chat (a timeline, plus the summary the person said yes
 * to) or from GET /api/orders/{id}, which the live app polls. Nothing here is estimated by the browser.
 */
import type { CheckoutSummary, OrderStatus, OrderTimeline } from "./contracts/chat.ts";
import type { Order, OrderSummary } from "./contracts/rest.ts";

export interface OrderView {
  id: string;
  status: OrderStatus;
  cancellable: boolean;
  restaurant: string | null;
  total: number | null;
  placedAt: string | null;
  arrivesAt: string | null;
  /** `at` of a step not reached yet is the server's schedule, if it sent one. */
  steps: { status: OrderStatus; reached: boolean; at: string | null }[];
  items: Pick<CheckoutSummary["items"][number], "dish_id" | "name" | "quantity" | "line_total">[] | null;
  deliverTo: string | null;
}

/** The list of orders gives the headlines; the dishes and the timeline come with the order itself. */
export type ListedOrder = OrderSummary | Order;
export const isWhole = (o: ListedOrder): o is Order => "timeline" in o;

export const isOver = (o: Pick<OrderView, "status">) => o.status === "DELIVERED" || o.status === "CANCELLED";

const STEPS: OrderStatus[] = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"];
/** Whether an answer about an order was overtaken by a newer one: no order ever goes back. */
export const isBehind = (a: { status: OrderStatus }, b: { status: OrderStatus }) => STEPS.indexOf(a.status) < STEPS.indexOf(b.status);

/** Whether "my last order from there" means this one: delivered, and nothing newer from the same restaurant. */
export const isLatestThere = (orders: ListedOrder[], id: string): boolean => {
  const one = orders.find((o) => o.order_id === id);
  return one?.status === "DELIVERED" && !orders.some((o) => o.restaurant.id === one.restaurant.id && o.status !== "CANCELLED" && o.placed_at > one.placed_at);
};

/** Once an order is cancelled, the steps that never happened are gone, not pending. */
const happened = <S extends { reached: boolean }>(status: OrderStatus, steps: S[]): S[] =>
  status === "CANCELLED" ? steps.filter((s) => s.reached) : steps;

export function fromTimeline(o: OrderTimeline, bought: CheckoutSummary | null): OrderView {
  return {
    id: o.order_id,
    status: o.status,
    cancellable: o.cancellable ?? false,
    restaurant: o.restaurant_name,
    total: o.total,
    placedAt: o.placed_at,
    arrivesAt: o.estimated_delivery_at,
    steps: happened(o.status, o.steps),
    items: bought?.items ?? null,
    deliverTo: bought?.deliver_to ?? null,
  };
}

export function fromOrder(o: Order): OrderView {
  const { label, line1, city } = o.delivery_address;
  return {
    id: o.order_id,
    status: o.status,
    cancellable: o.cancellable,
    restaurant: o.restaurant.name,
    total: o.total,
    placedAt: o.placed_at,
    arrivesAt: o.estimated_delivery_at,
    steps: happened(o.status, o.timeline),
    items: o.items,
    deliverTo: `${label}: ${line1}, ${city}`,
  };
}
