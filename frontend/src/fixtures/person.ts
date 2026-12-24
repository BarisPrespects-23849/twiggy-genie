import type { CatalogueDish, ConversationSummary, Me } from "../lib/contracts/rest.ts";

export const me: Me = {
  id: "7c0f1e0a-3f0b-4b57-8a55-2f7f4f3b9002",
  email: "ananya@example.com",
  display_name: "Ananya",
  is_eval: false,
  profile: { diet: "veg", allergens: ["peanut"], extra_allergens: [], default_budget: 500, city: "Bengaluru" },
  default_address: {
    id: "1f5e5a0e-52a1-4c0e-8a55-0a5a4f3b9003",
    label: "Home",
    line1: "14 Sample Street, Indiranagar",
    city: "Bengaluru",
    lat: 12.9716,
    lng: 77.6412,
    is_default: true,
  },
  addresses: [],
};
me.addresses.push(me.default_address!);

const past = (n: number, title: string, updated_at: string, turn_count: number, waiting = false): ConversationSummary => ({
  id: `5b1f3a52-0c7e-4e61-9d0a-6f1f5a2f91${String(n).padStart(2, "0")}`,
  title,
  phase: waiting ? "awaiting_confirmation" : "idle",
  awaiting_reply_to: waiting ? "q_sample99" : null,
  turn_count,
  last_seq: turn_count * 12,
  running_turn_id: null,
  created_at: updated_at,
  updated_at,
});

export const pastConversations: ConversationSummary[] = [
  past(1, "Masala dosa for breakfast", "2026-12-23T03:22:00Z", 3),
  past(2, "Rasmalai, two bowls", "2026-12-22T15:40:00Z", 4, true),
  past(3, "Millet khichdi for lunch", "2026-12-22T07:31:00Z", 5),
  past(4, "Idli sambar, extra mild", "2026-12-21T13:05:00Z", 2),
];

/** The conversation on screen, named after its first message as the server does. */
export const currentConversation = (title: string, at: string): ConversationSummary => past(0, title, at, 1);

const dish = (
  id: string,
  name: string,
  price: number,
  eta_minutes: number,
  rating: number,
  spice_level: number,
  allergens: string[],
  restaurant_id: string,
  restaurant_name: string,
): CatalogueDish => ({
  id,
  restaurant_id,
  name,
  name_flagged: false,
  variant: null,
  price,
  veg_type: "veg",
  jain_friendly: false,
  spice_level,
  allergens,
  inferred_allergens: [],
  rating,
  prep_minutes: Math.max(5, eta_minutes - 9),
  eta_minutes,
  exceeds_default_budget: price > 500,
  badges: [],
  why: [],
  misses: [],
  restaurant_name,
});

/** `dishes` of POST /api/catalogue/search with {"sort": "fastest"}, from the invented catalogue. */
export const nearby: CatalogueDish[] = [
  dish("D9015", "Gulab Jamun", 90, 13, 4.6, 0, ["dairy", "gluten"], "R905", "Saffron Street"),
  dish("D9013", "Idli Sambar", 95, 14, 4.5, 1, [], "R904", "Banyan Tiffin Room"),
  dish("D9011", "Masala Dosa (Regular)", 140, 15, 4.6, 2, [], "R904", "Banyan Tiffin Room"),
  dish("D9023", "Sprouts Chaat", 130, 15, 4.3, 2, [], "R908", "Green Kettle"),
];
