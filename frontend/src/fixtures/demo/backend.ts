/**
 * A small stand-in for the backend, so that the whole prototype can be used by hand. It lives in memory, knows an
 * invented catalogue and a list of words, and answers with the same version 1 events and REST shapes as the server.
 * `npm run fixtures:check` validates its events against the backend's own models, and demo.test.ts compares it with a
 * recording of the real one. The rules that matter are the server's, repeated here only so the demo behaves alike:
 * nothing unsafe is added, only a yes to the open question places an order, and any change to the cart ends it.
 */
import type {
  CartLine,
  CartSnapshot,
  ChatEvent,
  CheckoutSummary,
  DishCard,
  EventPayloads,
  EventType,
  OrderStatus,
  OrderTimeline,
} from "../../lib/contracts/chat.ts";
import type { CatalogueDish, ChatRestrictions, ConversationSummary, Me, Order, ProfilePatch } from "../../lib/contracts/rest.ts";
import { allergenName, list, rupees, spiceLabel } from "../../lib/format/index.ts";
import { baseOf, read, type Reading } from "./reading.ts";
import { dishes as CATALOGUE, type SampleDish } from "./catalogue.ts";

const NOTICE =
  "Allergen information comes from restaurant data. A dish that does not list an allergen is not guaranteed free of it, and cross-contamination is not recorded. Check with the restaurant if an allergy is severe.";
const LISTING = "Allergen details come from the restaurant's listing, so I can't guarantee them.";
const CONFIRM = "Reply 'yes' to place this order, or tell me what to change.";
const BUDGET = "OVER_BUDGET_CONFIRMATION_REQUIRED";
const HIGH = "HIGH_VALUE_CONFIRMATION_REQUIRED";
const FLOW: OrderStatus[] = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const SAID: Record<OrderStatus, string> = {
  PLACED: "Waiting for the restaurant to accept it.",
  ACCEPTED: "The restaurant accepted it.",
  PREPARING: "The kitchen is preparing it.",
  OUT_FOR_DELIVERY: "The order is on its way.",
  DELIVERED: "Delivered. Enjoy your meal!",
  CANCELLED: "It was cancelled.",
};

type Line = { dish: SampleDish; quantity: number };
type Limits = { max_total: number | null; max_total_exclusive: boolean; max_eta: number | null };
type Pending = { summary: CheckoutSummary; cartVersion: number; until: number; prompt: string; gates: string[]; step: number };
type Action = { prompt: string; run: (yes: boolean) => void };

interface Talk {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  phase: string;
  prompt: string | null;
  events: ChatEvent[];
  turns: number;
  options: SampleDish[];
  last: Reading | null;
  orderId: string | null;
}

interface Placed {
  id: string;
  lines: Line[];
  total: number;
  eta: number;
  prep: number;
  placedAt: number;
  cancelledAt: number | null;
}

/** What a cart button gets back: the new cart, or the server's refusal. */
export type CartAnswer = { ok: true; cart: CartSnapshot } | { ok: false; code: string; message: string };

export class SampleBackend {
  me: Me;
  restrictions: ChatRestrictions = { allergens: [], diet: null };
  private readonly talks: Talk[] = [];
  private lines: Line[] = [];
  private version = 0;
  private limits: Limits = { max_total: null, max_total_exclusive: false, max_eta: null };
  private pending: (Pending & { talk: string }) | null = null;
  private action: Action | null = null;
  private readonly placed: Placed[] = [];
  private ids = 0;
  private readonly now: () => number;
  private readonly catalogue: SampleDish[];
  // The turn being written.
  private talk!: Talk;
  private turnId = "";
  private calls = 0;

  constructor(me: Me, now: () => number, catalogue: SampleDish[] = CATALOGUE) {
    this.me = structuredClone(me);
    this.now = now;
    this.catalogue = catalogue;
  }

  // ---- REST -------------------------------------------------------------------------------------------------------

  conversations(): ConversationSummary[] {
    return [...this.talks]
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .map((t) => ({
        id: t.id,
        title: t.title,
        phase: t.phase,
        awaiting_reply_to: t.prompt,
        turn_count: t.turns,
        last_seq: t.events.length,
        running_turn_id: null,
        created_at: iso(t.createdAt),
        updated_at: iso(t.updatedAt),
      }));
  }

  events = (id: string): ChatEvent[] => this.talks.find((t) => t.id === id)?.events ?? [];

  orders = (): Order[] => [...this.placed].sort((a, b) => b.placedAt - a.placedAt).map((p) => this.order(p));

  cancelOrder(id: string): boolean {
    const p = this.placed.find((x) => x.id === id);
    if (!p || !["PLACED", "ACCEPTED"].includes(this.status(p))) return false;
    p.cancelledAt = this.now();
    return true;
  }

  /** The timeline of an order as chat events carry it. */
  timeline(id: string, source: OrderTimeline["source"]): OrderTimeline | null {
    const p = this.placed.find((x) => x.id === id);
    if (!p) return null;
    const o = this.order(p);
    return {
      source,
      order_id: o.order_id,
      status: o.status,
      cancellable: o.cancellable,
      restaurant_name: o.restaurant.name,
      total: o.total,
      placed_at: o.placed_at,
      estimated_delivery_at: o.estimated_delivery_at,
      steps: o.timeline.map((s) => ({ ...s, at: s.reached ? s.at : null })),
    };
  }

  search({ sort = "rating", maxPrice = Infinity }: { sort?: "rating" | "eta"; maxPrice?: number }): CatalogueDish[] {
    const fits = this.fitting({}).filter((d) => d.price <= maxPrice);
    return fits.sort((a, b) => (sort === "eta" ? a.eta - b.eta || b.rating - a.rating : b.rating - a.rating)).map((d) => ({
      id: d.id,
      restaurant_id: d.restaurant.id,
      name: d.name,
      name_flagged: false,
      variant: null,
      price: d.price,
      veg_type: d.veg,
      jain_friendly: d.jain,
      spice_level: d.spice,
      allergens: d.allergens,
      inferred_allergens: [],
      rating: d.rating,
      prep_minutes: d.prep,
      eta_minutes: d.eta,
      exceeds_default_budget: d.price > this.me.profile.default_budget,
      badges: [],
      why: [],
      misses: [],
      restaurant_name: d.restaurant.name,
    }));
  }

  patchProfile(patch: ProfilePatch): Me {
    this.me = { ...this.me, profile: { ...this.me.profile, ...patch } };
    this.touched();
    return this.me;
  }

  release(allergen: string): ChatRestrictions {
    this.restrictions = { ...this.restrictions, allergens: this.restrictions.allergens.filter((a) => a !== allergen) };
    this.touched();
    return this.restrictions;
  }

  cart(): CartSnapshot {
    const [total, eta] = [this.total(), Math.max(0, ...this.lines.map((l) => l.dish.eta))];
    const gates = this.gates(total);
    const problems = (d: SampleDish) => {
      const why = this.conflict(d);
      return why ? [`${d.name} ${why}. Remove it to check out.`] : [];
    };
    const items: CartLine[] = this.lines.map(({ dish: d, quantity }) => ({
      dish_id: d.id,
      name: d.name,
      quantity,
      unit_price: d.price,
      line_total: d.price * quantity,
      veg_type: d.veg,
      spice: d.spice,
      allergens: d.allergens,
      problems: problems(d),
    }));
    const { max_total, max_total_exclusive, max_eta } = this.limits;
    const avoid = this.restrictions.allergens;
    const limits = {
      ...(avoid.length && { avoid_allergens: avoid }),
      ...(max_total !== null && { max_total, max_total_exclusive }),
      ...(max_eta !== null && { max_eta_minutes: max_eta }),
    };
    return {
      cart_version: this.version,
      restaurant_id: this.lines[0]?.dish.restaurant.id ?? null,
      restaurant_name: this.lines[0]?.dish.restaurant.name ?? null,
      items,
      total,
      eta_minutes: items.length ? eta : null,
      limits: Object.keys(limits).length ? limits : null,
      ready_for_checkout: items.length > 0 && items.every((i) => !i.problems.length),
      blocking: [],
      approvals_needed: gates,
      last_action: null,
    };
  }

  setQuantity(dishId: string, quantity: number): CartAnswer {
    const line = this.lines.find((l) => l.dish.id === dishId);
    if (!line) return { ok: false, code: "ITEM_NOT_IN_CART", message: "That dish is no longer in your cart." };
    if (quantity > 20) return { ok: false, code: "INVALID_QUANTITY", message: "You can order at most 20 of one dish." };
    const over = this.overLimit(this.total() + (quantity - line.quantity) * line.dish.price);
    if (quantity > line.quantity && over) return { ok: false, code: "LIMIT_EXCEEDED", message: over };
    this.lines = quantity ? this.lines.map((l) => (l === line ? { ...l, quantity } : l)) : this.lines.filter((l) => l !== line);
    this.touched();
    return { ok: true, cart: this.cart() };
  }

  addDish(dishId: string, quantity = 1, replace = false): CartAnswer {
    const dish = this.catalogue.find((d) => d.id === dishId);
    if (!dish) return { ok: false, code: "DISH_NOT_FOUND", message: "That dish is not on a menu near you." };
    const why = this.conflict(dish);
    if (why) return { ok: false, code: "NOT_FOR_YOU", message: `${dish.name} ${why}, so it can't be added.` };
    const here = this.lines[0]?.dish.restaurant;
    if (here && here.id !== dish.restaurant.id && !replace)
      return { ok: false, code: "DIFFERENT_RESTAURANT", message: `Your cart has items from ${here.name}. One order comes from one restaurant.` };
    const before = replace && here?.id !== dish.restaurant.id ? 0 : this.total();
    const over = this.overLimit(before + dish.price * quantity);
    if (over) return { ok: false, code: "LIMIT_EXCEEDED", message: over };
    if (replace && here?.id !== dish.restaurant.id) this.lines = [];
    this.put([{ dish, quantity }]);
    this.touched();
    return { ok: true, cart: this.cart() };
  }

  // ---- Chat -------------------------------------------------------------------------------------------------------

  /** One turn: the events the server would stream, all at once. The page plays them at a readable pace. */
  send(talkId: string | null, text: string, inReplyTo: string | null): { id: string; events: ChatEvent[] } {
    const found = this.talks.find((t) => t.id === talkId);
    const now = this.now();
    this.talk = found ?? { id: this.uuid(), title: text.slice(0, 80), createdAt: now, updatedAt: now, phase: "idle", prompt: null, events: [], turns: 0, options: [], last: null, orderId: null };
    if (!found) this.talks.push(this.talk);
    const from = this.talk.events.length;
    const asked = this.talk.prompt;
    this.talk.turns++;
    this.talk.updatedAt = now;
    this.turnId = this.uuid();
    this.calls = 0;
    this.emit("message.received", "Message received.", { client_message_id: `demo-message-${++this.ids}`, text, in_reply_to: inReplyTo });
    this.emit("turn.started", "Working on it.", { turn: this.talk.turns });
    if (this.talk.turns === 1) this.tool("get_profile", "Reading your profile.");
    this.talk.prompt = null;
    this.talk.phase = "idle";
    this.answer(read(text), inReplyTo !== null && inReplyTo === asked);
    this.emit("turn.completed", "Done.", { status: "completed", phase: this.talk.phase, prompt_id: this.talk.prompt });
    return { id: this.talk.id, events: this.talk.events.slice(from) };
  }

  private answer(r: Reading, answersQuestion: boolean): void {
    const waiting = this.pending?.talk === this.talk.id ? this.pending : null;
    const action = this.action;
    this.action = null;
    if (r.kind === "yes" || r.kind === "no" || r.kind === "unclear") {
      if (action && answersQuestion && r.kind !== "unclear") return action.run(r.kind === "yes");
      if (waiting) return this.consent(r.kind, waiting, answersQuestion);
      return this.say("There's nothing waiting for a yes right now. Tell me what you'd like to order.");
    }
    if (r.reaction) return this.unnamed(r);
    const noted = this.note(r);
    switch (r.kind) {
      case "checkout":
        return this.preview("Your order from");
      case "track":
      case "cancel":
        return this.follow(r.kind);
      case "address":
        return this.say("I can't change the delivery address in chat: orders always go to the address saved in your profile, and you can edit it there.", waiting);
      case "heat": {
        const dish = this.lines.at(-1)?.dish ?? this.talk.options[0];
        return dish ? this.say(`${baseOf(dish.name)} is ${spiceLabel(dish.spice).toLowerCase()}. ${LISTING}`, waiting) : this.say("Which dish do you mean?");
      }
      case "pick":
        return this.pick(r.pick!, answersQuestion);
      case "empty":
        if (!this.lines.length) return this.say("Your cart is empty.");
        this.lines = [];
        this.touched();
        this.tool("clear_cart", "Emptying your cart.");
        this.emit("cart.updated", "Emptied the cart.", this.cart());
        return this.say("Your cart is empty.");
      case "count":
      case "remove": {
        const line = r.kind === "count" ? this.lines.at(-1) : this.lines.find((l) => baseOf(l.dish.name) === r.items[0]!.base);
        if (!line) return this.say(this.lines.length ? "That dish isn't in your cart." : "Your cart is empty. Which dish do you mean?", waiting);
        return this.change(line, r.kind === "count" ? r.pick! : 0);
      }
      case "order":
        return this.want(r, noted);
      case "browse":
        return this.browse(r, noted);
      default:
        return this.say(
          "This demo only knows a few kinds of requests, so I haven't changed anything. Try a dish, a cuisine, a price or a time: “two aloo paratha”, “South Indian food”, “the best dish under ₹250”.",
          waiting,
        );
    }
  }

  /** Allergies and diet said in a message hold from now on, in every conversation. They only ever get stricter. */
  private note(r: Reading): string {
    if (r.maxPrice !== null && (this.limits.max_total === null || r.maxPrice < this.limits.max_total))
      Object.assign(this.limits, { max_total: r.maxPrice, max_total_exclusive: true });
    const known = [...this.me.profile.allergens, ...this.restrictions.allergens];
    const added = r.allergens.filter((a) => !known.includes(a));
    if (!added.length) return "";
    this.restrictions = { ...this.restrictions, allergens: [...this.restrictions.allergens, ...added] };
    const terms = list(added.map(allergenName));
    this.emit("agent.activity", `Avoiding ${terms} from now on.`, {
      kind: "safety",
      check: "restrictions",
      details: { added, in_force: [...known, ...added], loosening_refused: [] },
    });
    return `Noted: I'll avoid ${terms} from now on. `;
  }

  private unnamed(r: Reading): void {
    this.emit("agent.activity", "An unexplained reaction: nothing is added without your decision.", { kind: "safety", check: "unknown_allergy", details: {} });
    const dish = r.items[0] && this.best(this.named(r.items[0].base));
    if (!dish) return this.say("You mentioned a reaction, but not to what. Until I know, I won't suggest or add anything. Which ingredient was it?");
    const n = r.items[0]!.quantity;
    this.ask("unknown_allergy", `You mentioned a reaction, but not to what. I can't check ${dish.name} against it. Add ${n} × ${dish.name} anyway?`, (yes) =>
      yes ? this.add([{ dish, quantity: n }]) : this.say("Okay, nothing changed."),
    );
  }

  private want(r: Reading, noted: string): void {
    const lines: Line[] = [];
    for (const { base, quantity } of r.items) {
      const all = this.named(base);
      const fits = all.filter((d) => !this.conflict(d) && (r.maxPrice === null || d.price < r.maxPrice));
      const label = `Searching for ${base.toLowerCase()}.`;
      this.tool("search_restaurants", label);
      if (!fits.length) return this.noMatch(base.toLowerCase(), all, noted);
      this.results(base.toLowerCase(), fits);
      lines.push({ dish: this.best(fits)!, quantity: Math.min(quantity, 20) });
    }
    // One order, one restaurant.
    const home = lines[0]!.dish.restaurant;
    const elsewhere = lines.find((l) => l.dish.restaurant.id !== home.id);
    if (elsewhere) return this.say(`${noted}${elsewhere.dish.name} isn't available at ${home.name}, and one order comes from one restaurant. I haven't added anything. Which one should I start with?`);
    this.add(lines, noted);
  }

  private add(lines: Line[], noted = ""): void {
    const here = this.lines[0]?.dish.restaurant;
    const there = lines[0]!.dish.restaurant;
    if (here && here.id !== there.id) {
      const what = lines.map((l) => `${l.quantity} × ${l.dish.name}`).join(", ");
      return this.ask("switch_restaurant", `Your cart has items from ${here.name}. Start a new cart with ${what}? Your current items will be removed.`, (yes) => {
        if (!yes) return this.say("Okay, nothing changed.");
        this.lines = [];
        this.add(lines);
      });
    }
    const total = this.total() + lines.reduce((n, l) => n + l.dish.price * l.quantity, 0);
    if (this.overLimit(total)) return this.say(`${noted}That comes to ${rupees(total)}, which is over your limit (under ${rupees(this.limits.max_total!)}). I haven't added anything. What should I change?`);
    const first = !this.lines.length;
    for (const line of lines) {
      this.put([line]);
      this.touched();
      this.tool("add_to_cart", "Adding to your cart.");
    }
    const last = lines.at(-1)!;
    this.emit("cart.updated", `Added ${last.quantity} × ${last.dish.name}.`, this.cart());
    const what = list(lines.map((l) => (l.quantity > 1 ? `${l.quantity} × ${l.dish.name}` : l.dish.name)));
    this.preview(first ? `${noted}Added to your cart from` : `${noted}Added ${what}. Your order from`);
  }

  private change(line: Line, quantity: number): void {
    const over = quantity > line.quantity && this.overLimit(this.total() + (quantity - line.quantity) * line.dish.price);
    if (over) return this.say(over);
    this.lines = quantity ? this.lines.map((l) => (l === line ? { ...l, quantity } : l)) : this.lines.filter((l) => l !== line);
    this.touched();
    this.tool("update_cart_item", "Changing your cart.");
    const did = quantity ? `Changed ${line.dish.name} to ${quantity}.` : `Removed ${line.dish.name}.`;
    this.emit("cart.updated", did, this.cart());
    if (!this.lines.length) return this.say(`${did} Your cart is empty.`);
    this.preview(`${did} Your order from`);
  }

  private browse(r: Reading, noted: string): void {
    const before = this.talk.options;
    // "Something cheaper" keeps the earlier wish and compares with what was offered.
    const wish: Reading = r.than && this.talk.last ? { ...this.talk.last, sort: null, than: r.than } : r;
    const avoiding = this.restrictions.allergens.length ? `, avoiding ${list(this.restrictions.allergens.map(allergenName))}` : "";
    this.emit("agent.activity", "Understanding your message.", { kind: "progress", check: null, details: { stage: "understanding" } });
    this.tool("search_restaurants", `Searching for ${wish.cuisine ? `${wish.cuisine} food` : (wish.query ?? "food")}${avoiding}.`);
    let found = this.fitting(wish);
    if (r.than === "cheaper" && before.length) found = found.filter((d) => d.price < Math.min(...before.map((b) => b.price)));
    if (r.than === "faster" && before.length) found = found.filter((d) => d.eta < Math.min(...before.map((b) => b.eta)));
    if (r.than === "milder" && before.length) found = found.filter((d) => d.spice < Math.min(...before.map((b) => b.spice)));
    const here = this.lines[0]?.dish.restaurant.id;
    if (wish.withIt && here && found.some((d) => d.restaurant.id === here)) found = found.filter((d) => d.restaurant.id === here && !this.lines.some((l) => l.dish.id === d.id));
    if (!found.length) return this.noMatch(wish.query ?? wish.cuisine?.toLowerCase() ?? "that", this.catalogue.filter((d) => matches(d, wish)), noted, r.than);
    const sort = r.than === "cheaper" ? "price" : r.than === "faster" ? "eta" : wish.sort;
    this.results(wish.query, found);
    this.talk.last = wish;
    this.offer(spread(order(found, sort), here !== undefined && wish.withIt), false, `${noted}Here are some options`);
  }

  private noMatch(wanted: string, all: SampleDish[], noted: string, than: Reading["than"] = null): void {
    const city = this.me.profile.city ?? "your city";
    const blocked = all.map((d) => this.conflict(d)).filter((w) => w !== null);
    const summary = than
      ? `Nothing ${than} than those options fits what you told me.`
      : all.length && blocked.length === all.length
        ? `Every match for '${wanted}' in ${city} ${blocked[0]}.`
        : `Nothing in ${city} matches '${wanted}' within your limits.`;
    const allergen = all.flatMap((d) => d.allergens).find((a) => this.avoided().includes(a));
    const closest = than ? [] : spread(order(this.fitting({}), "rating"));
    const cards = closest.map((d) => this.card(d));
    this.emit("results.restaurants", "0 dishes at 0 restaurants.", {
      query: wanted,
      total_matches: 0,
      restaurants: [],
      no_match: { summary, blocked_for_safety: allergen ? { [`ALLERGEN_CONFLICT:${allergen}`]: all.length } : null, closest: cards },
    });
    this.emit("agent.activity", `No match for ${wanted}; nothing was added.`, {
      kind: "safety",
      check: "no_substitution",
      details: { wanted, reason: !than && all.length > 0 && blocked.length === all.length ? "diet_or_allergens" : "limits_not_met" },
    });
    if (!closest.length) return this.say(`${noted}${summary} I haven't added anything. Would you like to try something else?`);
    this.offer(closest, true, `${noted}${summary} I haven't added anything. Closest options you could have`);
  }

  private offer(options: SampleDish[], alternative: boolean, opening: string): void {
    this.talk.options = options;
    const by = (of: (d: SampleDish) => number) => options.indexOf(options.reduce((a, b) => (of(b) < of(a) ? b : a))) + 1;
    const prompt = this.newPrompt("choosing");
    this.emit("results.comparison", alternative ? "Alternatives (not added)." : `${options.length} options.`, {
      prompt_id: prompt,
      alternative,
      // As the server sends them: the short form, completed by the page from the search results.
      options: options.map((d, i) => ({ index: i + 1, dish: { ...this.card(d), veg_type: null, rating: null, allergens: [], receipt: [] } })),
      cheapest: by((d) => d.price),
      fastest: by((d) => d.eta),
      mildest: by((d) => d.spice),
    });
    if (this.pending) this.drop();
    const lines = options.map((d, i) => `${i + 1}) ${d.name} at ${d.restaurant.name}, ${rupees(d.price)}, ~${d.eta} min`).join("; ");
    const ask = alternative
      ? "Want one of these instead? Reply with its number, or tell me something else."
      : `Which one would you like? (Reply 1–${options.length})`;
    this.reply(`${opening}: ${lines}. ${ask}`);
  }

  private pick(n: number, answersQuestion: boolean): void {
    const dish = this.talk.options[n - 1];
    if (!dish || !answersQuestion) {
      return this.say(this.talk.options.length ? "That reply was for an earlier question, so I haven't acted on it. What would you like?" : "I haven't shown you any options yet. What would you like to eat?");
    }
    this.emit("agent.activity", `You picked ${dish.name}.`, { kind: "safety", check: "user_selection", details: { dish: dish.name, alternative: false } });
    this.add([{ dish, quantity: 1 }]);
  }

  /** Prices the order and asks for the yes. Every call makes a new question; the old one is dead. */
  private preview(opening: string, held = false): void {
    if (!this.lines.length) return this.say("Your cart is empty. Tell me what you'd like to eat.");
    const blocked = this.lines.find((l) => this.conflict(l.dish));
    if (blocked) return this.say(`Your cart has ${blocked.dish.name}, which doesn't fit what you've told me (${this.conflict(blocked.dish)}). Remove it or pick something else, and I'll show the updated order.`);
    const cart = this.cart();
    const a = this.me.default_address!;
    const gates = this.gates(cart.total);
    const summary: CheckoutSummary = {
      restaurant_id: cart.restaurant_id,
      restaurant_name: cart.restaurant_name!,
      items: cart.items.map(({ dish_id, name, quantity, unit_price, line_total }) => ({ dish_id, name, quantity, unit_price, line_total })),
      total: cart.total,
      eta_minutes: cart.eta_minutes,
      deliver_to: `${a.label}: ${a.line1}, ${a.city}`,
      expires_in_seconds: 600,
      checks: {
        diet: "ok",
        allergens: "not_guaranteed",
        delivery_area: "ok",
        restaurant_open: "ok",
        ...(this.limits.max_total !== null && { spending_limit: "ok" as const }),
        default_budget: gates.includes(BUDGET) ? "needs_approval" : "ok",
        high_value: gates.includes(HIGH) ? "needs_approval" : "ok",
      },
      approvals_required: gates,
      allergen_notice: NOTICE,
    };
    this.tool("preview_order", "Preparing the order summary.");
    this.emit("checkout.preview", `Order from ${summary.restaurant_name}: ${rupees(summary.total)}, about ${summary.eta_minutes} min.`, summary);
    const prompt = this.newPrompt("awaiting_confirmation");
    this.pending = { talk: this.talk.id, summary, cartVersion: this.version, until: this.now() + 600_000, prompt, gates, step: 0 };
    this.confirm(prompt, summary.total, held);
    const items = summary.items.map((i) => `${i.quantity} × ${i.name} (${rupees(i.line_total)})`).join(", ");
    this.reply(
      `${opening} ${summary.restaurant_name}: ${items}. Total ${rupees(summary.total)}, about ${summary.eta_minutes} min, delivered to ${summary.deliver_to}.` +
        `${gates.length ? " This amount needs a separate approval; I'll ask after your yes." : ""} ${LISTING} ${CONFIRM}`,
    );
  }

  private confirm(prompt: string, total: number, held: boolean): void {
    this.emit("confirmation.requested", held ? "Still waiting for an explicit yes." : "Waiting for an explicit yes.", {
      prompt_id: prompt,
      action: "place_order",
      total,
      held,
      accept: { label: "Yes, place it", reply: "yes" },
      decline: { label: "No", reply: "no" },
    });
  }

  private consent(said: "yes" | "no" | "unclear", p: Pending, answersQuestion: boolean): void {
    if (said === "no") {
      this.pending = null;
      return this.say(p.step ? "Okay, I won't place it. Your cart is still saved." : "Okay, I haven't placed it. Your cart is still saved.");
    }
    if (p.cartVersion !== this.version) return this.preview("Your cart changed, so here is the order as it is now. Your order from");
    if (this.now() >= p.until) {
      this.emit("agent.activity", "The preview expired; showing a fresh one.", { kind: "notice", check: "preview_expired", details: {} });
      return this.preview("That preview expired, so here's a fresh one. Your order from");
    }
    if (said === "unclear" || !answersQuestion) {
      if (said === "unclear") this.emit("agent.activity", "That reply is not a clear yes.", { kind: "safety", check: "consent_unclear", details: { reason: "hedged" } });
      return this.askAgain(p, said === "unclear" ? "I need a clear yes before I place it." : "That reply was for an earlier question, so I haven't acted on it.");
    }
    if (p.step === 0) this.emit("agent.activity", "Explicit yes received after the preview.", { kind: "safety", check: "consent", details: {} });
    else {
      const code = p.gates[p.step - 1]!;
      this.emit("agent.activity", `Approved: ${code}.`, { kind: "safety", check: "approval", details: { code } });
    }
    const next = p.gates[p.step];
    if (next) {
      if (p.step === 0) this.tool("place_order", "Placing your order.", next);
      p.step++;
      return this.gate(p);
    }
    this.place(p.summary);
  }

  private askAgain(p: Pending, why: string): void {
    if (p.step) return this.gate(p, `${why} `);
    p.prompt = this.newPrompt("awaiting_confirmation");
    this.confirm(p.prompt, p.summary.total, false);
    this.reply(`${why} Should I place your order from ${p.summary.restaurant_name} for ${rupees(p.summary.total)}? Reply 'yes' or 'no'.`);
  }

  private gate(p: Pending, why = ""): void {
    const code = p.gates[p.step - 1]!;
    const total = rupees(p.summary.total);
    const question =
      code === BUDGET
        ? `This order is ${total}, above your usual budget of ${rupees(this.me.profile.default_budget)}. Do you want to go ahead at ${total}?`
        : `This order is ${total}, which is above ₹2,000. Please confirm you want to place a ${total} order.`;
    p.prompt = this.newPrompt("awaiting_approval");
    this.emit("approval.requested", question, {
      prompt_id: p.prompt,
      code,
      question,
      step: p.step,
      of: p.gates.length,
      accept: { label: "Yes, approve", reply: "yes" },
      decline: { label: "No", reply: "no" },
    });
    this.reply(`${why}${question} Reply 'yes' to approve, or 'no' to stop.`);
  }

  private place(summary: CheckoutSummary): void {
    this.tool("place_order", "Placing your order.");
    const p: Placed = { id: this.uuid(), lines: this.lines, total: summary.total, eta: summary.eta_minutes!, prep: Math.max(...this.lines.map((l) => l.dish.prep)), placedAt: this.now(), cancelledAt: null };
    this.placed.push(p);
    this.talk.orderId = p.id;
    this.lines = [];
    this.pending = null;
    this.limits = { max_total: null, max_total_exclusive: false, max_eta: null };
    this.version++;
    this.emit("order.placed", "Order PLACED.", this.timeline(p.id, "placed")!);
    const at = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" }).format(p.placedAt + p.eta * 60_000);
    this.say(`Order placed with ${summary.restaurant_name}: total ${rupees(p.total)}. Estimated delivery around ${at} IST. Say 'track my order' any time.`);
  }

  private follow(what: "track" | "cancel"): void {
    const p = this.placed.find((x) => x.id === this.talk.orderId) ?? this.placed.at(-1);
    if (!p) return this.say(what === "track" ? "You don't have an order to track yet." : "You don't have an order to cancel.");
    const from = p.lines[0]!.dish.restaurant.name;
    const done = what === "cancel" && this.cancelOrder(p.id);
    this.tool(what === "track" ? "track_order" : "cancel_order", what === "track" ? "Checking your order." : "Cancelling your order.", what === "cancel" && !done ? "NOT_CANCELLABLE" : null);
    this.emit("order.status", `Order ${this.status(p)}.`, this.timeline(p.id, what)!);
    this.talk.orderId = p.id;
    if (what === "track") return this.say(`Your order from ${from}: ${SAID[this.status(p)]}`);
    this.say(done ? `Your order from ${from} is cancelled.` : `Your order from ${from} can't be cancelled any more. ${SAID[this.status(p)]}`);
  }

  // ---- Rules ------------------------------------------------------------------------------------------------------

  private avoided = () => [...this.me.profile.allergens, ...this.restrictions.allergens];

  /** Why this person can't have a dish, or null. */
  private conflict(d: SampleDish): string | null {
    const hit = d.allergens.find((a) => this.avoided().includes(a)) ?? (d.veg === "egg" && this.avoided().includes("egg") ? "egg" : null);
    if (hit) return `contains ${allergenName(hit)}, which you avoid`;
    const { diet } = this.me.profile;
    if (diet === "veg" && d.veg !== "veg") return "isn't vegetarian";
    if (diet === "jain" && !(d.veg === "veg" && d.jain)) return "isn't Jain";
    if (diet === "eggetarian" && d.veg === "nonveg") return "isn't vegetarian or egg";
    return null;
  }

  private overLimit(total: number): string | null {
    const { max_total: max } = this.limits;
    return max !== null && total >= max ? `That would come to ${rupees(total)}, and you set a limit under ${rupees(max)}. Nothing was added.` : null;
  }

  private gates = (total: number) => [...(total > this.me.profile.default_budget ? [BUDGET] : []), ...(total > 2000 ? [HIGH] : [])];
  private fitting = (wish: Partial<Reading>) => this.catalogue.filter((d) => !this.conflict(d) && matches(d, wish));
  private named = (base: string) => this.catalogue.filter((d) => baseOf(d.name) === base);
  private best = (all: SampleDish[]): SampleDish | undefined => order(all, "rating").sort((a, b) => here(this.lines, b) - here(this.lines, a))[0];
  private total = () => this.lines.reduce((n, l) => n + l.dish.price * l.quantity, 0);

  private put(lines: Line[]): void {
    for (const { dish, quantity } of lines) {
      const there = this.lines.some((l) => l.dish === dish);
      this.lines = there ? this.lines.map((l) => (l.dish === dish ? { dish, quantity: Math.min(20, l.quantity + quantity) } : l)) : [...this.lines, { dish, quantity }];
    }
  }

  private touched = () => void this.version++;

  private drop(): void {
    this.pending = null;
    this.emit("agent.activity", "The earlier preview no longer applies.", { kind: "notice", check: "preview_invalidated", details: {} });
  }

  private status(p: Placed): OrderStatus {
    if (p.cancelledAt !== null) return "CANCELLED";
    return FLOW.findLast((_, i) => this.now() >= starts(p)[i]!) ?? "PLACED";
  }

  private order(p: Placed): Order {
    const status = this.status(p);
    const until = p.cancelledAt ?? this.now();
    const timeline = FLOW.map((s, i) => ({ status: s, at: iso(starts(p)[i]!), reached: starts(p)[i]! <= until }));
    if (p.cancelledAt !== null) timeline.push({ status: "CANCELLED", at: iso(p.cancelledAt), reached: true });
    const { id, name } = p.lines[0]!.dish.restaurant;
    const { label, line1, city } = this.me.default_address!;
    const next = timeline.find((s) => !s.reached);
    return {
      order_id: p.id,
      status,
      cancellable: status === "PLACED" || status === "ACCEPTED",
      placed_at: iso(p.placedAt),
      restaurant: { id, name },
      items: p.lines.map(({ dish: d, quantity }) => ({ dish_id: d.id, name: d.name, quantity, unit_price: d.price, line_total: d.price * quantity })),
      item_count: p.lines.reduce((n, l) => n + l.quantity, 0),
      total: p.total,
      eta_minutes: p.eta,
      estimated_delivery_at: p.cancelledAt === null ? iso(p.placedAt + p.eta * 60_000) : null,
      delivery_address: { label, line1, city },
      timeline,
      next_update_at: p.cancelledAt === null && next ? next.at : null,
    };
  }

  // ---- Writing events ---------------------------------------------------------------------------------------------

  private card = (d: SampleDish): DishCard => ({
    dish_id: d.id,
    name: d.name,
    price: d.price,
    veg_type: d.veg,
    spice: d.spice,
    rating: d.rating,
    eta_minutes: d.eta,
    allergens: d.allergens,
    restaurant_id: d.restaurant.id,
    restaurant_name: d.restaurant.name,
    receipt: [...(this.me.profile.diet === "nonveg" ? [] : [this.me.profile.diet]), ...this.avoided().map((a) => `no ${a}`)],
  });

  private results(query: string | null, found: SampleDish[]): void {
    const places = [...new Set(found.map((d) => d.restaurant))].slice(0, 5);
    const shown = places.map((r) => ({ r, own: order(found.filter((d) => d.restaurant === r), "rating") }));
    this.emit("results.restaurants", `${found.length} dishes at ${places.length} restaurants.`, {
      query,
      total_matches: found.length,
      restaurants: shown.map(({ r, own }) => ({
        restaurant_id: r.id,
        name: r.name,
        cuisine: r.cuisine,
        rating: r.rating,
        accepting_orders: true,
        matching_dishes: own.length,
        note: r.note,
        dishes: own.map((d) => this.card(d)),
      })),
      no_match: null,
    });
  }

  private tool(tool: string, label: string, code: string | null = null): void {
    const call_id = ++this.calls;
    this.emit("tool.started", label, { call_id, tool, label, args: {}, origin: "planner" });
    this.emit("tool.completed", `${tool}: ${code ?? "ok"}`, { call_id, tool, ok: code === null, code, uncertain: false, duration_ms: 12 });
  }

  private ask(kind: string, question: string, run: (yes: boolean) => void): void {
    const prompt = this.newPrompt("awaiting_action");
    this.action = { prompt, run };
    this.pending = null;
    this.emit("clarification.requested", question, { question, kind, prompt_id: prompt });
    this.reply(question);
  }

  /** An answer. If an order waits, it goes on waiting under a new question. */
  private say(text: string, waiting: Pending | null = null): void {
    if (!waiting || waiting.step || waiting.cartVersion !== this.version || this.now() >= waiting.until) return this.reply(text);
    waiting.prompt = this.newPrompt("awaiting_confirmation");
    this.confirm(waiting.prompt, waiting.summary.total, true);
    this.reply(`${text} Your order from ${waiting.summary.restaurant_name} (${rupees(waiting.summary.total)}) is still waiting: reply 'yes' to place it.`);
  }

  private reply = (text: string) => this.emit("assistant.message", text, { text, prompt_id: this.talk.prompt });

  private newPrompt(phase: string): string {
    this.talk.phase = phase;
    return (this.talk.prompt = `q_demo${String(++this.ids).padStart(4, "0")}`);
  }

  private emit<T extends EventType>(type: T, summary: string, data: EventPayloads[T]): void {
    const seq = this.talk.events.length + 1;
    this.talk.events.push({ v: 1, seq, type, conversation_id: this.talk.id, turn_id: this.turnId, at: iso(this.now()), summary, data } as ChatEvent);
  }

  private uuid = () => `00000000-0000-4000-8000-${String(++this.ids).padStart(12, "0")}`;
}

const iso = (t: number) => new Date(t).toISOString();
const starts = (p: Placed) => [0, 1, 2, p.prep, p.eta].map((m) => p.placedAt + m * 60_000);
const here = (lines: Line[], d: SampleDish) => Number(lines[0]?.dish.restaurant === d.restaurant);

function matches(d: SampleDish, w: Partial<Reading>): boolean {
  return (
    (!w.cuisine || d.restaurant.cuisine === w.cuisine) &&
    (!w.query || d.name.toLowerCase().includes(w.query)) &&
    (w.maxPrice == null || d.price < w.maxPrice) &&
    (w.maxEta == null || d.eta <= w.maxEta) &&
    (w.minSpice == null || d.spice >= w.minSpice) &&
    (w.maxSpice == null || d.spice <= w.maxSpice)
  );
}

function order(all: SampleDish[], by: "rating" | "price" | "eta" | null): SampleDish[] {
  return [...all].sort((a, b) => (by === "price" ? a.price - b.price : by === "eta" ? a.eta - b.eta : 0) || b.rating - a.rating || a.price - b.price);
}

/** At most three, from as many restaurants as there are, and one portion of each dish. */
function spread(all: SampleDish[], sameRestaurant = false): SampleDish[] {
  const kinds = all.filter((d, i) => all.findIndex((x) => baseOf(x.name) === baseOf(d.name)) === i);
  const first = sameRestaurant ? kinds : kinds.filter((d, i) => kinds.findIndex((x) => x.restaurant === d.restaurant) === i);
  return [...first, ...kinds.filter((d) => !first.includes(d))].slice(0, 3);
}
