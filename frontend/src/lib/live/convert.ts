/** The backend's REST shapes in the shapes the screens draw. Fields are renamed here; nothing is worked out. */
import type { CartSnapshot, OrderTimeline } from "../contracts/chat.ts";
import type { CartOut, Order } from "../contracts/rest.ts";

export function toSnapshot(c: CartOut): CartSnapshot {
  const { diet, avoid_allergens, avoid_other, max_total, max_total_exclusive, max_eta_minutes, max_spice } = c.constraints;
  const avoid = [...avoid_allergens, ...avoid_other];
  const limited = diet !== null || avoid.length > 0 || max_total !== null || max_eta_minutes !== null || max_spice !== null;
  return {
    cart_version: c.version,
    restaurant_id: c.restaurant?.id ?? null,
    restaurant_name: c.restaurant?.name ?? null,
    items: c.items.map(({ dish, quantity, unit_price, line_total, problems }) => ({
      dish_id: dish.id,
      name: dish.name,
      quantity,
      unit_price,
      line_total,
      veg_type: dish.veg_type,
      spice: dish.spice_level,
      allergens: dish.allergens,
      problems: problems.map((p) => p.message),
    })),
    total: c.spending.total,
    eta_minutes: c.eta_minutes,
    limits: limited ? { diet, avoid_allergens: avoid, max_total, max_total_exclusive, max_eta_minutes, max_spice } : null,
    ready_for_checkout: c.checkout.ready,
    // What an item's own line already says is not said twice.
    blocking: c.checkout.blocking.filter((b) => !c.items.some((i) => i.problems.some((p) => p.message === b.message))),
    approvals_needed: c.checkout.confirmations_required.map((p) => p.code),
    last_action: c.last_action?.message ?? null,
  };
}

export const toTimeline = (o: Order, source: OrderTimeline["source"]): OrderTimeline => ({
  source,
  order_id: o.order_id,
  status: o.status,
  cancellable: o.cancellable,
  restaurant_name: o.restaurant.name,
  total: o.total,
  placed_at: o.placed_at,
  estimated_delivery_at: o.estimated_delivery_at,
  steps: o.timeline.map((s) => ({ ...s, at: s.reached ? s.at : null })),
});
