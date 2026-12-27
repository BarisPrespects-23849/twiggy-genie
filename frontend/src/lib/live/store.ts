/**
 * Everything the signed-in app knows, and every request it makes. The server decides; this class asks, keeps the
 * newest answer and tells the screen. It never works out a price, a safety check or the state of an order.
 */
import { applyCart, applyOrder, emptyChat, syncCart, withdraw, type ChatState } from "../chat/reducer.ts";
import type { CartSnapshot, OrderStatus } from "../contracts/chat.ts";
import type { Address, AddressIn, CartOut, CatalogueDish, ChatRestrictions, ConversationSummary, ForYou, Limit, Me, Order, OrderSummary, ProfilePatch, RightNow } from "../contracts/rest.ts";
import { allergenName } from "../format/index.ts";
import { reachedNow } from "../order-words.ts";
import { isBehind, isOver, isWhole, type ListedOrder } from "../orders.ts";
import { ApiError, createApi, NoAnswer, passing, type Api, type Call } from "./api.ts";
import { ChatLink, isRunning, type LinkOptions, type Sent } from "./chat-link.ts";
import { toSnapshot, toTimeline } from "./convert.ts";
import { type Answers, type First, found, PATHS, searches } from "./first.ts";
import { OrderLink } from "./order-link.ts";
import { hereAt } from "./places.ts";

type Row = CatalogueDish[] | null | "failed";
export interface Dish {
  dish_id: string;
  name: string;
}

export interface LiveState {
  me: Me;
  conversations: ConversationSummary[];
  /** Null: not known yet. */
  orders: ListedOrder[] | null;
  /** For the next page of older orders. */
  cursor: string | null;
  /** The order in the address, if the server knows none like it. */
  missingOrder: string | null;
  restrictions: ChatRestrictions;
  quick: Row;
  rated: Row;
  /** What the person's own orders support. Null: none, not known yet, or a server that doesn't say. */
  forYou: ForYou | null;
  /** For this hour and this weather. Null: not known yet. "none": nothing, or it could not be had, which nobody is told. */
  rightNow: RightNow | "none" | null;
  /** Kinds of food that somebody delivers to this address and that fit this person, from the same search. */
  cuisines: string[] | null | "failed";
  /** The open conversation is complete, and the cart beside it is the one the server has now. */
  ready: boolean;
  saving: boolean;
  /** The dish whose number is being changed, and the number the person wants. Everything else stays the server's until it answers. */
  wanted: { dishId: string; quantity: number } | null;
  /** The dish that is being added. */
  adding: string | null;
  /**
   * There is a cart the person has not been shown yet: it came by itself, after the page did. The order panel would push
   * the page aside while they read, so it waits behind its button until they do something.
   */
  quietCart: boolean;
  toast: string | null;
  /** An order just reached this step. `shown`: the page they are on shows it already, so it is only read out. */
  news: { order: string; text: string; shown: boolean } | null;
  /** A dish from another restaurant waits for the person to give up the cart they have. */
  swap: { dish: Dish; quantity: number; from: string | null; version: number | undefined } | null;
}

/** What the store needs from the browser. Tests bring their own. */
export interface Browser {
  path: () => string;
  /** Changes the address without loading a page. */
  push: (path: string) => void;
  /** Loads another page. */
  leave: (url: string) => void;
  online: () => boolean;
  visible: () => boolean;
  /** Tells the other tabs that something changed. */
  tell: () => void;
  /** A message the server may not have, for after the next log-in; null drops whatever was written. */
  draft: (text: string | null) => void;
  /** Whether no tab has told the person about this step yet. From now on one has. */
  firstToTell: (order: string, status: OrderStatus) => Promise<boolean>;
}

const WAIT = "Genie is still working on your last message. Try again in a moment.";
const UNREACHABLE = "Twiggy can't be reached right now.";
/** How long after its time a step may still come through the stream before it is asked for. */
const LATE = 10_000;
/** When the row for this hour is asked for again if the last answer did not say. */
const AGAIN = 5 * 60_000;
const clamp = (n: number, low: number, high: number) => Math.min(Math.max(n, low), high);

export class LiveStore {
  readonly link: ChatLink;
  readonly api: Api;
  private readonly orderLink: OrderLink;
  private readonly browser: Browser;
  private state: LiveState;
  private readonly listeners = new Set<() => void>();
  /** The cart as last read. The one in the chat may be older or newer: the version tells. */
  private cart: CartSnapshot | null = null;
  /** How far the server's clock is ahead of this device. */
  private offset = 0;
  private readonly asked: Record<string, number> = {};
  private again: { timer: ReturnType<typeof setTimeout>; at: number } | null = null;
  private tracker: ReturnType<typeof setTimeout> | null = null;
  private rowsFor = "";
  private pastFor = "";
  /** For whom, for which cart and until when the row for this hour is right. */
  private rightFor = { who: "", cart: "", until: 0 };
  /** What was said in chats and the cart have been read once, so the first request for that row is the right one. */
  private known = false;
  private running = false;
  private mine = false;
  /** The conversation whose history is there while its cart is still being asked for. */
  private opening: string | null = null;
  private cartAsked: Promise<unknown> = Promise.resolve();
  /** Answers that came with the page. The first drawing shows them, and each saves the first request of its kind. */
  private readonly first: Partial<First>;
  private left = false;

  constructor(me: Me, browser: Browser, first: Partial<First> = {}, link: Partial<LinkOptions> = {}) {
    this.browser = browser;
    this.first = { ...first };
    this.state = {
      me,
      conversations: first.conversations?.conversations ?? [],
      orders: first.orders?.orders ?? null,
      cursor: first.orders?.next_cursor ?? null,
      missingOrder: null,
      restrictions: first.restrictions ?? { allergens: [], diet: null },
      quick: first.quick?.dishes ?? null,
      rated: first.rated?.dishes ?? null,
      cuisines: first.quick?.cuisines ?? null,
      forYou: first.forYou ?? null,
      rightNow: first.rightNow ?? null,
      ready: !hereAt(browser.path())?.talk,
      saving: false,
      wanted: null,
      adding: null,
      quietCart: false,
      toast: null,
      news: null,
      swap: null,
    };
    this.api = createApi(me.id, { onSessionEnd: this.sessionEnd, onServerTime: this.serverTime });
    this.link = new ChatLink({ api: this.api, onStart: this.started, onSettled: this.settled, online: browser.online, now: this.now, ...link });
    this.link.subscribe(this.opened);
    this.orderLink = new OrderLink({ api: this.api, onOrder: this.putOrder, onLive: () => this.track(), visible: browser.visible });
    if (first.cart) this.showCart(toSnapshot(first.cart));
    this.state.quietCart = false; // that one came with the page
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };
  getSnapshot = () => this.state;
  now = () => Date.now() + this.offset;

  // ---- Where the person is ------------------------------------------------------------------------------------------

  /** Called for every address the browser shows, the first included. */
  visit(path: string): void {
    const here = hereAt(path);
    // What was said about the page before does not belong to this one, and a new page may as well come with its panel.
    if (this.state.toast || this.state.news || this.state.quietCart) this.set({ toast: null, news: null, quietCart: false });
    if (!here) return;
    if (here.talk !== undefined && here.talk !== this.link.getSnapshot().id) {
      this.opening = null;
      this.set({ ready: here.talk === null });
      if (here.talk !== null) this.cartAsked = this.readCart();
      this.link.open(here.talk);
      if (here.talk === null && this.cart) this.showCart(this.cart);
    }
    this.tick();
    if (typeof here.where === "object") {
      this.set({ missingOrder: null });
      void this.readOrder(here.where.order);
    } else if (here.where === "orders") this.fillOrders();
  }

  /** What the chat shows: nothing of an old conversation until all of it is there, or how it was left a while ago. */
  chat(): ChatState {
    const { chat, kept } = this.link.getSnapshot();
    if (this.state.ready) return chat;
    if (kept) return this.cart ? syncCart(chat, this.cart) : chat;
    return { ...emptyChat, cart: this.cart?.items.length ? this.cart : null };
  }

  start(): void {
    this.running = true;
    const talk = hereAt(this.browser.path())?.talk ?? null;
    this.opening = null;
    this.set({ ready: talk === null });
    this.link.open(talk);
    this.refresh();
  }

  stop(): void {
    this.link.close();
    this.quiet();
  }

  private quiet(): void {
    this.running = false;
    if (this.again) clearTimeout(this.again.timer);
    if (this.tracker) clearTimeout(this.tracker);
    this.again = this.tracker = null;
    this.orderLink.close();
  }

  /** The page is looked at again, the network is back, or another tab changed something. */
  wake = (): void => {
    this.rightFor.until = 0; // the address may be another one by now
    this.link.wake();
    this.orderLink.wake();
    this.refresh();
  };

  /** The device has no network. What is open is dead, even if nobody has noticed yet; `wake` opens it again. */
  lost(): void {
    this.link.lost();
    this.orderLink.close();
  }

  // ---- Reading -----------------------------------------------------------------------------------------------------

  refresh = (): void => {
    this.cartAsked = this.readCart();
    void this.readConversations();
    void this.readOrders();
    void this.read<ChatRestrictions>("restrictions", PATHS.restrictions, (restrictions) => {
      this.set({ restrictions });
      this.readRows();
      this.readPast();
      void this.cartAsked.then(() => {
        this.known = true;
        this.tick();
      });
    });
  };

  /** The newest answer counts, whatever order they arrive in. What passes is asked again after a while. */
  private async read<T>(name: string, path: string, take: (answer: T) => void, call?: Call, shape = (answer: unknown) => answer as T): Promise<"ok" | "failed" | ApiError> {
    const mine = (this.asked[name] = (this.asked[name] ?? 0) + 1);
    try {
      const given = this.first[name as keyof Answers] as T | null | undefined;
      delete this.first[name as keyof Answers];
      const answer = given ?? shape(await this.api.json<unknown>(path, call));
      if (this.asked[name] === mine) take(answer);
      return "ok";
    } catch (error) {
      if (passing(error)) {
        this.later(5000);
        return "failed";
      }
      if (error instanceof ApiError) return error;
      throw error;
    }
  }

  private later(ms: number): void {
    const at = Date.now() + ms;
    if (this.again && this.again.at <= at) return;
    if (this.again) clearTimeout(this.again.timer);
    const timer = setTimeout(() => {
      this.again = null;
      if (this.browser.visible()) this.refresh();
    }, ms);
    this.again = { timer, at };
  }

  private readCart = () => this.read<CartOut>("cart", PATHS.cart, (cart) => this.showCart(toSnapshot(cart)));

  /** `own`: the answer to one of the cart buttons. An empty cart then stays on screen, with its offer to undo. */
  private showCart(cart: CartSnapshot, own = false): void {
    if (this.cart && cart.cart_version < this.cart.cart_version) return;
    const { chat, loading } = this.link.getSnapshot();
    const none = !this.cart?.items.length && !(this.state.ready && chat.cart?.items.length); // on screen, that is
    this.cart = cart;
    if (!own && none && cart.items.length && !this.busy()) this.state = { ...this.state, quietCart: true };
    // During a turn the stream is ahead of this copy; its end asks again.
    if (loading || this.busy()) return this.emit();
    if (chat.cart && cart.cart_version < chat.cart.cart_version) return;
    this.link.update((c) => (own || c.cart?.cart_version === cart.cart_version ? applyCart(c, cart) : syncCart(c, cart)));
  }

  showPanel = (): void => this.set({ quietCart: false });

  private readConversations = () =>
    this.read<{ conversations: ConversationSummary[] }>("conversations", PATHS.conversations, ({ conversations }) => {
      this.set({ conversations });
      // Genie is still busy in a conversation that is not on screen: look again until it is done.
      const { id, chat } = this.link.getSnapshot();
      if (conversations.some((c) => c.running_turn_id && c.id !== id)) this.later(3000);
      const open = conversations.find((c) => c.id === id);
      if (open) this.link.check(open);
      // An order waits for a yes: what is done on another device can overtake it, and nothing here would tell.
      if (chat.pending && !chat.pending.void) this.later(15_000);
    });

  retryRows = (): void => {
    this.rowsFor = "";
    this.set({ quick: null, rated: null, cuisines: null });
    this.readRows();
  };

  private readRows(): void {
    const { me, restrictions } = this.state;
    const wanted = JSON.stringify([me.profile, me.default_address, restrictions.allergens, restrictions.diet, restrictions.this_order]);
    if (wanted === this.rowsFor) return;
    this.rowsFor = wanted;
    const wants = searches(me, restrictions);
    const row = async (name: "quick" | "rated") => {
      const take = ({ dishes, cuisines }: Answers["quick"]) => this.set({ [name]: dishes, ...(name === "quick" && { cuisines }) });
      const how = await this.read(name, "catalogue/search", take, { method: "POST", body: wants[name] }, (answer) => found(answer as Parameters<typeof found>[0]));
      if (how !== "ok") this.set({ [name]: "failed", ...(name === "quick" && { cuisines: "failed" }) });
    };
    void row("quick");
    void row("rated");
  }

  /** Read again only when an order began or ended, or when what can be offered to this person changed. */
  private readPast(): void {
    const { me, restrictions, orders } = this.state;
    if (!orders?.length) return; // nothing to look back on
    const now = JSON.stringify([me.profile, me.default_address, restrictions, orders.slice(0, 30).map((o) => [o.order_id, isOver(o) && o.status])]);
    if (now === this.pastFor) return;
    this.pastFor = now;
    void this.read<ForYou>("forYou", PATHS.forYou, (forYou) => this.set({ forYou })).then((how) => {
      if (how === "failed") this.pastFor = "";
    });
  }

  /** The start page is on screen and time goes by. Costs nothing until the row is out of date. */
  tick = (): void => {
    if (this.known) void this.readRightNow();
  };

  /**
   * Asked for only while the start page shows it, and again when the hour, the person's rules, their address or the cart
   * is another one. It is an extra: whatever goes wrong here is told to nobody and holds up nothing.
   */
  private async readRightNow(): Promise<void> {
    if (!this.running || hereAt(this.browser.path())?.talk !== null || !this.browser.visible()) return;
    const { me, restrictions } = this.state;
    const who = JSON.stringify([me.profile, me.default_address, restrictions]);
    const cart = String(this.cart?.cart_version);
    const { rightFor } = this;
    if (who === rightFor.who && cart === rightFor.cart && this.now() < rightFor.until) return;
    const given = this.first.rightNow;
    delete this.first.rightNow;
    const mine = (this.rightFor = { who, cart, until: this.now() + AGAIN });
    if (!me.default_address) return this.set({ rightNow: "none" });
    // Dishes for another address or under other rules must not stay on screen while the new ones come.
    if (rightFor.who && who !== rightFor.who) this.set({ rightNow: null });
    let rightNow: RightNow | "none" = "none";
    try {
      rightNow = given ?? (await this.api.json<RightNow>(PATHS.rightNow));
    } catch (error) {
      if (!(error instanceof ApiError || error instanceof NoAnswer)) throw error;
    }
    if (this.rightFor !== mine) return; // asked again since: this is for how it was
    if (rightNow !== "none") mine.until = Math.max(Date.parse(rightNow.until), this.now() + 60_000);
    this.set({ rightNow });
  }

  // ---- Orders ------------------------------------------------------------------------------------------------------

  private readOrders = () =>
    this.read<{ orders: OrderSummary[]; next_cursor: string | null }>("orders", PATHS.orders, ({ orders: newest, next_cursor }) => {
      const old = this.state.orders ?? [];
      // The list says little about each order. One that is known whole stays on screen as it is, and is read again if
      // it moved on; older pages stay where they are.
      const whole = new Map(old.filter(isWhole).map((o) => [o.order_id, o]));
      const first = newest.map((o) => whole.get(o.order_id) ?? o);
      const ids = new Set(first.map((o) => o.order_id));
      const older = old.filter((o) => !ids.has(o.order_id));
      this.set({ orders: [...first, ...older], ...(older.length === 0 && { cursor: next_cursor }) });
      this.fillOrders();
      this.track();
      this.readPast();
      for (const o of newest) {
        const before = old.find((k) => k.order_id === o.order_id);
        if (!before || before.status === o.status) continue;
        if (isWhole(before)) void this.readOrder(o.order_id);
        else void this.tellStep(o);
      }
    });

  moreOrders = async (): Promise<void> => {
    const { cursor } = this.state;
    if (!cursor) return;
    const how = await this.read<{ orders: OrderSummary[]; next_cursor: string | null }>("more", `orders?limit=20&cursor=${encodeURIComponent(cursor)}`, ({ orders, next_cursor }) => {
      const known = this.state.orders ?? [];
      this.set({ orders: [...known, ...orders.filter((o) => !known.some((k) => k.order_id === o.order_id))], cursor: next_cursor });
      this.fillOrders();
    });
    if (how !== "ok") this.say(UNREACHABLE);
  };

  /** The list page shows what was in each order, which only the order itself says. */
  private fillOrders(): void {
    if (hereAt(this.browser.path())?.where !== "orders") return;
    for (const o of this.state.orders ?? []) if (!isWhole(o)) void this.readOrder(o.order_id);
  }

  private async readOrder(id: string) {
    const how = await this.read<Order>(`order ${id}`, `orders/${id}`, this.putOrder);
    if (how instanceof ApiError && how.status === 404) this.set({ missingOrder: id });
    return how;
  }

  private putOrder = (order: Order): void => {
    const known = this.state.orders ?? [];
    const at = known.findIndex((o) => o.order_id === order.order_id);
    if (at >= 0 && isBehind(order, known[at]!)) return this.track(); // asked before the stream brought the next step
    const orders = at < 0 ? [...known, order].sort((a, b) => b.placed_at.localeCompare(a.placed_at)) : known.with(at, order);
    this.set({ orders });
    if (at >= 0 && known[at]!.status !== order.status) void this.tellStep(order);
    this.showInChat(order);
    this.track();
    this.readPast();
  };

  private showInChat = (order: Order): void => this.link.update((c) => applyOrder(c, toTimeline(order, order.status === "CANCELLED" ? "cancel" : "track")));

  /** An order moved on while this page was open. Told once in all tabs, and never by going anywhere. */
  private async tellStep({ order_id, status, restaurant }: ListedOrder): Promise<void> {
    const inChat = () => this.link.getSnapshot().chat.order;
    const said = inChat()?.order_id === order_id && inChat()!.status === status; // Genie did, in its reply
    if (!(await this.browser.firstToTell(order_id, status)) || said || !this.running) return;
    const mine = inChat()?.order_id === order_id;
    const where = hereAt(this.browser.path())?.where;
    const shown = where === "orders" || (where === "chat" ? mine : typeof where === "object" && where.order === order_id);
    this.set({ news: { order: order_id, text: reachedNow(status, restaurant.name), shown } });
  }

  /**
   * Orders on their way are pushed. What follows is for the time without a stream, and for a step that does not come
   * through one: the server says when each order moves on, and nothing but a cancellation can come before that. So each
   * step costs one request, and between them only this device's own clock is looked at, because its timers stand still
   * while it sleeps. While an order can still be cancelled, perhaps on another device, it is read every half minute.
   */
  private track(): void {
    if (this.tracker) clearTimeout(this.tracker);
    this.tracker = null;
    const active = (this.state.orders ?? []).filter((o) => !isOver(o));
    const on = this.running && active.length > 0 && this.browser.visible();
    this.orderLink.want(on);
    if (!on) return;
    const pushed = this.orderLink.live;
    const due = (o: ListedOrder) => (isWhole(o) && o.next_update_at ? Date.parse(o.next_update_at) - this.now() : 0) + (pushed ? LATE : 0);
    this.tracker = setTimeout(() => {
      this.tracker = null;
      if (!this.browser.visible()) return; // `wake` goes on from here
      const now = active.filter((o) => due(o) <= 0 || (!pushed && isWhole(o) && o.cancellable));
      void Promise.all(now.map((o) => this.readOrder(o.order_id))).then((how) => {
        if (!this.tracker && !how.includes("failed")) this.track(); // what failed is asked again by `later`
      });
    }, clamp(Math.min(...active.map(due)) + 300, 1500, 30_000));
  }

  cancelOrder = async (id: string): Promise<void> => {
    try {
      this.putOrder(await this.api.json<Order>(`orders/${id}/cancel`, { method: "POST" }));
      this.set({ news: null }); // they did it themselves
      this.say("The order is cancelled.");
      this.browser.tell();
    } catch (error) {
      if (error instanceof ApiError && error.code === "CANCEL_NOT_ALLOWED") this.say("The kitchen has already started, so this order can no longer be cancelled.");
      else this.say(this.words(error, `${UNREACHABLE} Look at the order before you try again.`));
      void this.readOrder(id); // whatever happened, show what the server says
    }
  };

  // ---- The chat ----------------------------------------------------------------------------------------------------

  busy = (): boolean => {
    const { chat, outgoing } = this.link.getSnapshot();
    return outgoing !== null || isRunning(chat);
  };

  send = async (text: string, inReplyTo: string | null = null): Promise<Sent> => {
    if (this.state.saving) return this.refuse("Your cart is being changed. Try again in a moment.");
    this.mine = true;
    this.showPanel();
    const sent = await this.link.send(text, inReplyTo);
    if (!sent.ok) return this.refuse(sent.message);
    this.browser.tell(); // a tab with the same conversation shows the reply as well
    return sent;
  };

  private refuse(message: string): Sent {
    this.say(message);
    return { ok: false, message };
  }

  private started = (id: string): void => {
    if (this.browser.path() === "/") this.browser.push(`/c/${id}`);
  };

  /** The history is there. It is shown with the cart as it is now, also while a reply still runs. */
  private opened = (): void => {
    const { id, loading } = this.link.getSnapshot();
    if (loading || this.state.ready || this.opening === id) return;
    this.opening = id;
    void this.cartAsked.then(() => {
      if (this.opening !== id) return;
      this.opening = null;
      if (this.cart) this.showCart(this.cart); // it came before the history did
      this.set({ ready: true });
      this.catchUp();
    });
  };

  /** The history ends where the conversation did. Its order may have moved on since. */
  private catchUp(): void {
    const { order } = this.link.getSnapshot().chat;
    if (!order || isOver(order)) return;
    const known = this.state.orders?.find((o) => o.order_id === order.order_id);
    if (known && isWhole(known)) this.showInChat(known);
    else void this.readOrder(order.order_id);
  }

  /** After a turn everything it can change is read again. Reading a history changes nothing. */
  private settled = (changed: boolean): void => {
    const own = this.mine;
    this.mine = false;
    if (changed) this.refresh();
    if (own) this.browser.tell();
  };

  deleteConversation = async (id: string): Promise<void> => {
    try {
      await this.api.json(`conversations/${id}`, { method: "DELETE" });
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) return this.say(this.words(error));
    }
    this.link.forget(id);
    this.set({ conversations: this.state.conversations.filter((c) => c.id !== id) });
    if (this.link.getSnapshot().id === id) this.browser.push("/");
    this.browser.tell();
    void this.readConversations();
  };

  // ---- The cart ----------------------------------------------------------------------------------------------------

  /** The version on screen: a change made on an older one is refused by the server. */
  private version(): number | undefined {
    const known = [this.cart?.cart_version, this.link.getSnapshot().chat.cart?.cart_version].filter((v) => v !== undefined);
    return known.length ? Math.max(...known) : undefined;
  }

  /** One change at a time, each with its own key, so that a repeated request counts once. True: the server made it. */
  private async changeCart(path: string, call: Call, refused?: (error: ApiError) => boolean): Promise<boolean> {
    if (this.state.saving) return false;
    if (this.busy()) return this.wait();
    this.set({ saving: true });
    try {
      return await this.change(path, call, refused);
    } finally {
      this.set({ saving: false });
    }
  }

  private wait(): false {
    this.say(WAIT);
    return false;
  }

  private async change(path: string, call: Call, refused?: (error: ApiError) => boolean): Promise<boolean> {
    try {
      this.showCart(toSnapshot(await this.api.change<CartOut>(path, call)), true);
      this.tick();
      this.browser.tell();
      return true;
    } catch (error) {
      if (error instanceof ApiError && refused?.(error)) return false;
      const elsewhere = error instanceof ApiError && ["CART_VERSION_CONFLICT", "ITEM_NOT_IN_CART", "CART_EMPTY"].includes(error.code);
      this.say(elsewhere ? "Your cart was changed somewhere else. This is how it looks now." : this.words(error, `${UNREACHABLE} Look at your cart before you try again.`));
      void this.readCart();
      return false;
    }
  }

  /**
   * Several quick presses count: while one change is on its way the last number is remembered and sent next. The price
   * and the total stay the server's, and nothing can be ordered until it has the final number (`saving`).
   */
  setQuantity = async (dishId: string, quantity: number): Promise<void> => {
    if (this.state.saving) {
      if (this.state.wanted?.dishId === dishId) this.set({ wanted: { dishId, quantity } });
      return;
    }
    if (this.busy()) return void this.wait();
    this.set({ saving: true, wanted: { dishId, quantity } });
    try {
      for (let sent = -1; this.state.wanted && this.state.wanted.quantity !== sent; ) {
        sent = this.state.wanted.quantity;
        const version = this.version();
        const made =
          sent === 0
            ? await this.change(`cart/items/${dishId}${version === undefined ? "" : `?expected_version=${version}`}`, { method: "DELETE" })
            : await this.change(`cart/items/${dishId}`, { method: "PATCH", body: { quantity: sent, expected_version: version } });
        if (!made || sent === 0) break;
      }
    } finally {
      this.set({ saving: false, wanted: null });
    }
  };

  addDish = async (dish: Dish, quantity = 1): Promise<void> => {
    if (this.state.saving) return;
    this.set({ adding: dish.dish_id, quietCart: false });
    await this.changeCart("cart/items", { method: "POST", body: { dish_id: dish.dish_id, quantity } }, (error) => {
      if (error.code !== "CART_HAS_OTHER_RESTAURANT") return false;
      const version = typeof error.details.cart_version === "number" ? error.details.cart_version : this.version();
      this.set({ swap: { dish, quantity, from: this.cart?.restaurant_name ?? null, version } });
      return true;
    });
    this.set({ adding: null });
  };

  /** The person agreed to lose the cart they were asked about, and only that one. */
  confirmSwap = async (): Promise<void> => {
    const { swap } = this.state;
    if (!swap) return;
    this.set({ swap: null });
    await this.changeCart("cart/items", { method: "POST", body: { dish_id: swap.dish.dish_id, quantity: swap.quantity, replace_existing_restaurant: true, expected_version: swap.version } });
  };
  closeSwap = (): void => this.set({ swap: null });

  dropLimit = (limit: Limit): Promise<boolean> => this.changeCart(`cart/constraints?limit=${limit}`, { method: "DELETE" });

  // ---- The profile -------------------------------------------------------------------------------------------------

  /** What an order is checked against has changed. The server refuses one made before; the screen offers none. */
  private profileChanged(me: Me): void {
    this.rightFor = { who: "", cart: "", until: 0 }; // nothing asked under the old one counts any more
    this.set({ me, rightNow: null });
    this.link.forget(); // the others may hold an order made under the old profile
    this.link.update(withdraw);
    this.refresh();
    this.browser.tell();
  }

  private async act(work: () => Promise<unknown>, done: string): Promise<boolean> {
    try {
      await work();
      this.profileChanged(await this.api.json<Me>("me"));
      this.say(done);
      return true;
    } catch (error) {
      this.say(this.words(error));
      return false;
    }
  }

  save = (patch: ProfilePatch) => this.act(() => this.api.json("me/profile", { method: "PATCH", body: patch }), "Preferences saved.");
  addAddress = (address: AddressIn) =>
    this.act(() => this.api.json<Address>("me/addresses?make_default=true", { method: "POST", body: address }), "Your orders now go to the new address.");
  chooseAddress = (id: string) => this.act(() => this.api.json(`me/addresses/${id}/default`, { method: "POST" }), "Your orders now go to this address.");
  removeAddress = (id: string) => this.act(() => this.api.json(`me/addresses/${id}`, { method: "DELETE" }), "Address removed.");

  release = (what: { allergen: string } | "diet") =>
    this.act(
      () => this.api.json(`chat/restrictions?${what === "diet" ? "diet=true" : `allergen=${encodeURIComponent(what.allergen)}`}`, { method: "DELETE" }),
      what === "diet" ? "Your usual diet applies again." : `Genie no longer avoids ${allergenName(what.allergen)}.`,
    );

  // ---- The session -------------------------------------------------------------------------------------------------

  logOut = async (): Promise<void> => {
    this.say("Logging out…");
    try {
      const answer = await fetch("/session/logout", { method: "POST" });
      if (!answer.ok) throw new Error();
      this.browser.tell(); // the other tabs ask, and learn that it is over
      this.browser.draft(null); // the next person at this screen may be another one
      this.leave("/login");
    } catch {
      this.say("You are still signed in: Twiggy can't be reached right now. Try again in a moment.");
    }
  };

  private leave(url: string): void {
    if (this.left) return;
    this.left = true;
    this.link.forget(); // the next page may take a moment
    this.quiet();
    this.browser.leave(url);
  }

  /** The page goes away while a message is on its way: nobody will be here to learn whether it arrived. */
  keepUnsent = (): void => {
    const { outgoing } = this.link.getSnapshot();
    if (outgoing && !this.left) this.browser.draft(outgoing.text);
  };

  private sessionEnd = (why: "ended" | "changed"): void => {
    this.keepUnsent();
    const path = this.browser.path();
    // Somebody else signed in here: loading the page again shows theirs, and nothing of this one.
    this.leave(why === "changed" ? "/" : `/login?ended=1${path === "/" ? "" : `&next=${encodeURIComponent(path)}`}`);
  };

  private serverTime = (ms: number): void => {
    const ahead = ms - Date.now();
    if (Math.abs(ahead - this.offset) > 2000) this.offset = ahead; // the header counts whole seconds
  };

  // ---- Telling the screen ------------------------------------------------------------------------------------------

  say = (toast: string): void => this.set({ toast });
  /** The message has been there long enough. What the person did comes before what an order did, and hides none of it. */
  said = (): void => this.set(this.state.toast ? { toast: null } : { news: null });

  private words(error: unknown, unreachable = UNREACHABLE): string {
    if (passing(error)) return unreachable;
    if (error instanceof ApiError) return error.message;
    throw error;
  }

  private set(change: Partial<LiveState>): void {
    this.state = { ...this.state, ...change };
    this.emit();
  }

  private emit(): void {
    for (const listener of this.listeners) listener();
  }
}
