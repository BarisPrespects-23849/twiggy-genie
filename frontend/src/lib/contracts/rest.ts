/** The parts of the REST contract this app needs. Mirrors backend/app/schemas/{user,chat,cart,catalogue,checkout}.py. */
import type { OrderStatus } from "./chat.ts";

export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Address {
  id: string;
  label: string;
  line1: string;
  city: string;
  lat: number;
  lng: number;
  is_default: boolean;
}

/** GET /api/me */
export interface Me {
  id: string;
  email: string | null;
  display_name: string | null;
  is_eval: boolean;
  profile: {
    diet: Diet;
    allergens: string[];
    extra_allergens: string[];
    default_budget: number;
    city: string | null;
  };
  default_address: Address | null;
  addresses: Address[];
}

/** One item of GET /api/conversations */
export interface ConversationSummary {
  id: string;
  title: string;
  phase: string;
  awaiting_reply_to: string | null;
  turn_count: number;
  last_seq: number;
  running_turn_id: string | null;
  created_at: string;
  updated_at: string;
}

/** A dish in `dishes` of POST /api/catalogue/search (backend/app/schemas/catalogue.py, DishOut). */
export interface CatalogueDish {
  id: string;
  restaurant_id: string;
  name: string;
  name_flagged: boolean;
  variant: string | null;
  price: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  inferred_allergens: string[];
  rating: number;
  prep_minutes: number;
  eta_minutes: number;
  exceeds_default_budget: boolean;
  badges: string[];
  why: string[];
  misses: string[];
  restaurant_name: string | null;
}

/** GET /api/orders/{id}, the fields we show (backend/app/schemas/checkout.py, OrderOut). */
export interface Order {
  order_id: string;
  status: OrderStatus;
  cancellable: boolean;
  placed_at: string;
  restaurant: { id: string; name: string };
  items: { dish_id: string; name: string; quantity: number; unit_price: number; line_total: number }[];
  item_count: number;
  total: number;
  eta_minutes: number;
  estimated_delivery_at: string | null;
  delivery_address: { label: string; line1: string; city: string };
  /** Reached statuses with the time they began, then the scheduled ones. */
  timeline: { status: OrderStatus; at: string; reached: boolean }[];
  next_update_at: string | null;
}

/** GET /api/chat/restrictions: what the person said in a chat. It applies to every conversation. */
export interface ChatRestrictions {
  allergens: string[];
  diet: Diet | null;
  /** Left out for somebody who eats with them, until the next order. A backend before 8A doesn't send it. */
  this_order?: string[];
}

/** PATCH /api/me/profile */
export interface ProfilePatch {
  diet?: Diet;
  /** Replaces the whole list, the ones outside the seven included. */
  allergens?: string[];
  default_budget?: number;
}

/** GET /api/cart and the answer to every cart change (backend/app/schemas/cart.py, CartOut), the fields we show. */
export interface CartOut {
  version: number;
  restaurant: { id: string; name: string } | null;
  items: {
    dish: Omit<CatalogueDish, "restaurant_name">;
    quantity: number;
    unit_price: number;
    line_total: number;
    problems: { code: string; message: string }[];
  }[];
  spending: { total: number };
  eta_minutes: number | null;
  constraints: {
    diet: Diet | null;
    avoid_allergens: string[];
    /** What the catalogue does not track, matched by dish name. */
    avoid_other: string[];
    max_total: number | null;
    max_total_exclusive: boolean;
    max_eta_minutes: number | null;
    max_spice: number | null;
  };
  checkout: { ready: boolean; blocking: { code: string; message: string }[]; confirmations_required: { code: string; message: string }[] };
  last_action: { message: string } | null;
}

/** One item of GET /api/orders. The dishes and the timeline are only in GET /api/orders/{id}. */
export type OrderSummary = Pick<Order, "order_id" | "status" | "placed_at" | "restaurant" | "total" | "item_count" | "estimated_delivery_at">;

/** An earlier order as it could be ordered today. */
export interface PastOrder {
  restaurant_name: string;
  cuisine: string;
  placed_at: string;
  items: { dish_id: string; name: string; quantity: number; price_then: number; price: number | null; problem: string | null }[];
  /** At today's prices. Null if something in it can't be ordered now. */
  total: number | null;
  available: boolean;
  /** So many of the last `of` delivered orders were this one. */
  times: number | null;
  of: number | null;
}

/** GET /api/me/for-you: what this person's own orders support. A part they don't support is null. */
export interface ForYou {
  delivered: number;
  usual: PastOrder | null;
  last: PastOrder | null;
  /** Dishes they have not had lately, of the kind they order most (`cuisine`), for what they usually spend (`spend`). */
  ideas: { cuisine: string | null; times: number | null; of: number; spend: number | null; dishes: CatalogueDish[] } | null;
}

export interface RightNowDish extends CatalogueDish {
  kitchen: string;
  /** What put it where it stands. Null: nothing about the hour or the weather. */
  suits: "weather" | "hour" | null;
}

/** GET /api/me/right-now: what suits this hour and this weather in the city they order to, best first. */
export interface RightNow {
  city: string;
  part: "breakfast" | "lunch" | "snack" | "dinner" | "night";
  /** `feels` is the apparent temperature. `kind` null: nothing worth mentioning. Null: not known. */
  weather: { kind: "rain" | "hot" | "cool" | null; feels: number; source: "open-meteo" } | null;
  /** No dish costs more. */
  within: number;
  /** The restaurant of the cart, if the dishes are to join it. */
  joins: string | null;
  dishes: RightNowDish[];
  /** When it is worth asking again. */
  until: string;
}

/** The limits a person set by saying them. They hold for the cart until an order is placed or they are taken back. */
export type Limit = "max_total" | "max_eta_minutes" | "max_spice";

/** POST /api/me/addresses */
export interface AddressIn {
  label: string;
  line1: string;
  city: string;
}
