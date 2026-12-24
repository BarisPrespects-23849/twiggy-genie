/**
 * One open conversation and its connection. It owns everything that can go wrong between the browser and a turn that
 * runs at the server; the reducer stays pure and the components know nothing of it.
 *
 * - A turn belongs to the server. Losing the stream never repeats a message: missed events are fetched by number.
 * - A message keeps one `client_message_id` through every try, so the server can never run it twice. If it is unclear
 *   whether it arrived, sending the same words again uses the same id.
 * - Nothing here decides whether an order was placed. That is known only from the server's `order.placed`.
 */
import type { ChatEvent } from "../contracts/chat.ts";
import type { ConversationSummary } from "../contracts/rest.ts";
import { applyEvent, closeQuestion, cutOff, emptyChat, resume, type ChatState } from "../chat/reducer.ts";
import { type Api, ApiError, isAbort, newKey, passing } from "./api.ts";
import { frames } from "./sse.ts";

export type LinkState = "live" | "offline" | "catching-up";

export interface Outgoing {
  clientId: string;
  text: string;
  inReplyTo: string | null;
  at: string;
}

export interface LinkSnapshot {
  id: string | null;
  chat: ChatState;
  /** Sent, but the server has not confirmed it yet. */
  outgoing: Outgoing | null;
  link: LinkState;
  /** The history of a conversation that was just opened is still on its way. */
  loading: boolean;
  /** It was open before in this page: what is on screen is how it was left, until `loading` is over. */
  kept: boolean;
  /** The conversation cannot be shown: it is gone, or this page is older than the server. */
  problem: "gone" | "outdated" | null;
}

/** Whether the server took a message. If not, `message` says why, and the text goes back to the person. */
export type Sent = { ok: true } | { ok: false; message: string };

export interface LinkOptions {
  api: Pick<Api, "open" | "json">;
  /** A conversation was started by the first message. */
  onStart?: (id: string) => void;
  /** Something came to an end: a turn (`changed`: the page reads the cart and the lists again), or only the loading of the history. */
  onSettled?: (changed: boolean) => void;
  /** Milliseconds to wait before try n, and how long silence is trusted. Tests make them short. */
  wait?: (tries: number) => number;
  silence?: number;
  online?: () => boolean;
  /** The server's time. */
  now?: () => number;
}

/** The server sends a keepalive every 10 seconds. */
const SILENCE = 25_000;
const STEPS = [500, 1000, 2000, 5000, 10_000];
const backoff = (tries: number) => STEPS[Math.min(tries - 1, STEPS.length - 1)]! * (0.85 + Math.random() * 0.3);
/** The server sends at most this many stored events in one answer. */
const PAGE = 500;
/** After this many failed tries (about 20 seconds) the person gets the text back instead of a promise. */
const SEND_TRIES = 6;

/** How many conversations stay in memory after they were left. */
const KEEP = 20;

const start = (id: string | null, kept?: ChatState): LinkSnapshot => ({ id, chat: kept ?? emptyChat, outgoing: null, link: "live", loading: id !== null, kept: kept !== undefined, problem: null });

export const isRunning = (chat: ChatState) => chat.turns.at(-1)?.status === "running";

export class ChatLink {
  private snapshot: LinkSnapshot = start(null);
  private readonly listeners = new Set<() => void>();
  private readonly options: LinkOptions;
  /** Ends every request and wait of the conversation that is open now. */
  private life = new AbortController();
  private following = false;
  /** Ends the waits that are running. */
  private readonly sleepers = new Set<() => void>();
  /** The history on screen is whole once it reaches this event. Null: the server has not said yet. */
  private whole: number | null = null;
  /** Conversations as they were left. In the memory of this page only, which belongs to one person. */
  private readonly left = new Map<string, ChatState>();
  private readonly deleted = new Set<string>();
  private pendingEmit: ReturnType<typeof setTimeout> | null = null;
  /** A message whose fate is unknown. */
  private unsure: { id: string; outgoing: Outgoing } | null = null;

  constructor(options: LinkOptions) {
    this.options = options;
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };
  getSnapshot = () => this.snapshot;

  /** Opens a conversation, or with null the empty start page. */
  open(id: string | null): void {
    if (id === this.snapshot.id && !this.life.signal.aborted && !this.snapshot.problem) return;
    this.leave();
    this.close();
    this.life = new AbortController();
    this.whole = null;
    this.snapshot = start(id, id === null ? undefined : this.left.get(id));
    this.emit();
    if (id !== null) void this.load(id);
  }

  close(): void {
    this.life.abort();
    this.following = false;
    this.wakeAll();
  }

  /** Nothing of these is shown from memory again. */
  forget(id?: string): void {
    if (id === undefined) return this.left.clear();
    this.left.delete(id);
    this.deleted.add(id); // it may still be on screen
  }

  private leave(): void {
    const { id, chat, loading, problem, outgoing } = this.snapshot;
    if (id === null || loading || outgoing || this.deleted.has(id)) return;
    this.left.delete(id);
    if (problem || chat.gap || !chat.turns.length) return;
    this.left.set(id, chat);
    if (this.left.size > KEEP) this.left.delete(this.left.keys().next().value!);
  }

  private wakeAll(): void {
    for (const go of [...this.sleepers]) go();
  }

  /** The page came back into view or the network returned: ask at once whether something was missed. */
  wake(): void {
    if (this.snapshot.id === null || this.life.signal.aborted) return this.setLink("live");
    if (this.sleepers.size) return this.wakeAll();
    if (!this.snapshot.outgoing && !this.snapshot.loading && !this.snapshot.problem) void this.follow();
  }

  /** The device has lost its network. */
  lost(): void {
    this.set({ link: "offline" });
  }

  /** A cart or an order that came from somewhere else than the stream. */
  update(change: (chat: ChatState) => ChatState): void {
    const chat = change(this.snapshot.chat);
    if (chat !== this.snapshot.chat) this.set({ chat });
  }

  /** What the server says about the question on screen. This only ever closes one; events alone open them. */
  check(known: ConversationSummary): void {
    const { id, chat, outgoing } = this.snapshot;
    // While an answer is on its way, the server may already be at work on it and so name no question. The end of the turn asks again.
    if (outgoing || known.id !== id || known.last_seq !== chat.lastSeq || isRunning(chat) || !chat.promptId) return;
    if (known.awaiting_reply_to !== chat.promptId) this.set({ chat: closeQuestion(chat, (this.options.now ?? Date.now)()) });
  }

  async send(text: string, inReplyTo: string | null): Promise<Sent> {
    const { snapshot: now, life } = this;
    if (now.outgoing || isRunning(now.chat) || now.loading) return { ok: false, message: "Genie is still working on your last message. Try again in a moment." };
    const same = this.unsure?.id === now.id && this.unsure.outgoing.text === text && this.unsure.outgoing.inReplyTo === inReplyTo ? this.unsure.outgoing : null;
    const outgoing: Outgoing = same ?? { clientId: newKey(), text, inReplyTo, at: new Date().toISOString() };
    this.set({ outgoing });

    for (let tries = 1; ; tries++) {
      try {
        if (this.snapshot.id === null) {
          const made = await this.options.api.json<ConversationSummary>("conversations", { method: "POST", body: {}, signal: life.signal });
          this.set({ id: made.id });
          this.options.onStart?.(made.id);
        }
        const id = this.snapshot.id!;
        const watch = this.watch();
        let answer: Response;
        try {
          answer = await this.options.api.open(`conversations/${id}/messages`, {
            method: "POST",
            body: { client_message_id: outgoing.clientId, text, in_reply_to: inReplyTo },
            signal: watch.signal,
          });
        } catch (error) {
          watch.done();
          throw error;
        }
        void this.stay(answer, watch, outgoing);
        return { ok: true };
      } catch (error) {
        if (life.signal.aborted) return { ok: true }; // the person went elsewhere; the server keeps what it has
        if (passing(error) || isAbort(error)) {
          if (this.snapshot.id !== null) this.unsure = { id: this.snapshot.id, outgoing };
          if (tries < SEND_TRIES) {
            await this.pause(tries);
            if (life.signal.aborted) return { ok: true };
            continue;
          }
          this.set({ outgoing: null });
          if (this.snapshot.id !== null) void this.follow();
          return { ok: false, message: "Twiggy can't be reached, so it is not certain that your message arrived. Look at the conversation, then send it again." };
        }
        this.set({ outgoing: null, link: "live" });
        return { ok: false, message: this.refused(error) };
      }
    }
  }

  /** The answer to a message is the stream of its turn. If it breaks off, the events are followed instead. */
  private async stay(answer: Response, watch: Watch, outgoing: Outgoing): Promise<void> {
    const { life } = this;
    const already = this.following;
    this.following = true;
    const whole = await this.read(answer, watch);
    if (life.signal.aborted) return;
    this.following = already;
    if (whole && !this.snapshot.chat.gap && !isRunning(this.snapshot.chat)) this.options.onSettled?.(true);
    else await this.follow();
    if (!life.signal.aborted && this.snapshot.outgoing === outgoing) this.set({ outgoing: null });
  }

  private refused(error: unknown): string {
    if (!(error instanceof ApiError)) throw error;
    switch (error.code) {
      case "TURN_IN_PROGRESS":
        // Another tab or device is ahead. If it is this conversation, its reply appears here as well.
        if (error.details.conversation_id === this.snapshot.id) void this.follow();
        else return "Genie is still answering you in another conversation. Try again when that is done.";
        return "Genie is still answering your last message. Your text is kept; send it when the reply is there.";
      case "NOT_FOUND":
        this.set({ problem: "gone" });
        return "This conversation no longer exists.";
      default:
        return error.message;
    }
  }

  // ---- Loading and following ---------------------------------------------------------------------------------------

  /** The events and what the server says about the conversation are asked for together: neither needs the other. */
  private async load(id: string): Promise<void> {
    const { life } = this;
    const followed = this.follow(true);
    const known = await this.about(id);
    if (life.signal.aborted || !known) return;
    this.whole = known.last_seq;
    this.arrived(known);
    await followed;
    if (life.signal.aborted || this.snapshot.problem) return;
    this.check(known);
    this.set({ loading: false });
    this.options.onSettled?.(known.running_turn_id !== null);
  }

  private arrived(known?: ConversationSummary): void {
    const { loading, chat } = this.snapshot;
    if (!loading || this.whole === null || chat.lastSeq < this.whole) return;
    if (known) this.check(known); // before its buttons can be pressed
    this.set({ loading: false });
  }

  private async about(id: string): Promise<ConversationSummary | null> {
    const { life } = this;
    for (let tries = 1; ; tries++) {
      try {
        const known = await this.options.api.json<ConversationSummary>(`conversations/${id}?limit=1`, { signal: life.signal });
        if (tries > 1 && !life.signal.aborted) this.setLink("live");
        return known;
      } catch (error) {
        if (life.signal.aborted) return null;
        if (error instanceof ApiError && !passing(error)) {
          this.set({ loading: false, problem: error.status === 404 || error.status === 422 ? "gone" : null });
          return null;
        }
        if (!passing(error)) throw error;
        await this.pause(tries);
        if (life.signal.aborted) return null;
      }
    }
  }

  /**
   * Fetches what came after the last event on screen, then stays with a running turn until it ends.
   */
  private async follow(opening = false): Promise<void> {
    if (this.following || this.life.signal.aborted) return;
    const { life } = this;
    this.following = true;
    let tries = 0;
    try {
      for (;;) {
        if (this.snapshot.chat.gap) this.set({ chat: resume(this.snapshot.chat) });
        const from = this.snapshot.chat.lastSeq;
        const watch = this.watch();
        let ended = false;
        try {
          const answer = await this.options.api.open(`conversations/${this.snapshot.id}/events?after=${from}`, { signal: watch.signal });
          this.setLink("live");
          ended = await this.read(answer, watch);
        } catch (error) {
          watch.done();
          if (life.signal.aborted) return;
          if (error instanceof ApiError && !passing(error)) return error.status === 404 ? this.set({ problem: "gone" }) : undefined;
          if (!passing(error) && !isAbort(error)) throw error;
        }
        if (life.signal.aborted || this.snapshot.problem) return;
        const { chat } = this.snapshot;
        if (chat.lastSeq > from) tries = 0;
        if (ended && !chat.gap && !isRunning(chat) && chat.lastSeq - from < PAGE) return;
        if (ended && !chat.gap && chat.lastSeq === from) {
          // A turn that still looks busy although the stream ended has lost its server, which only its record knows.
          if (!(await this.stopped())) {
            await this.pause(++tries);
            if (life.signal.aborted) return;
            continue;
          }
          return;
        }
        if (!ended) {
          await this.pause(++tries);
          if (life.signal.aborted) return;
        }
      }
    } finally {
      if (this.life === life) {
        this.following = false;
        if (!life.signal.aborted && !opening) {
          this.set({ loading: false });
          this.options.onSettled?.(true);
        }
      }
    }
  }

  /** Whether the running turn was given up by the server; if so, it is shown as cut off. */
  private async stopped(): Promise<boolean> {
    try {
      const known = await this.options.api.json<ConversationSummary>(`conversations/${this.snapshot.id}?limit=1`, { signal: this.life.signal });
      if (known.running_turn_id !== null || known.last_seq > this.snapshot.chat.lastSeq) return false;
      this.set({ chat: cutOff(this.snapshot.chat) });
      return true;
    } catch {
      return false;
    }
  }

  /** Applies the events of one answer. True: it came to its regular end. */
  private async read(answer: Response, watch: Watch): Promise<boolean> {
    const { life } = this;
    if (!answer.body) {
      watch.done();
      return false;
    }
    try {
      for await (const frame of frames(answer.body, watch.alive)) {
        if (life.signal.aborted) return false;
        const event = JSON.parse(frame.data) as Partial<ChatEvent> & { v?: number };
        if (event.v !== 1) {
          this.set({ problem: "outdated", loading: false, outgoing: null });
          return false;
        }
        if (typeof event.seq !== "number") continue; // stream.replay and whatever control frames may come
        const chat = applyEvent(this.snapshot.chat, event as ChatEvent);
        if (chat.gap) {
          this.set({ chat });
          return false;
        }
        const mine = event.type === "message.received" && (event as Extract<ChatEvent, { type: "message.received" }>).data.client_message_id === this.snapshot.outgoing?.clientId;
        if (mine) this.unsure = null;
        this.set({ chat, link: "live", ...(mine && { outgoing: null }) });
        this.arrived();
      }
      return true;
    } catch (error) {
      if (life.signal.aborted || isAbort(error) || error instanceof TypeError) return false;
      if (error instanceof SyntaxError) return false; // half a frame: ask again from the last whole event
      throw error;
    } finally {
      watch.done();
    }
  }

  // ---- Waiting -----------------------------------------------------------------------------------------------------

  /** A signal that also fires when nothing at all has come for too long. */
  private watch(): Watch {
    const own = new AbortController();
    const limit = this.options.silence ?? SILENCE;
    let timer = setTimeout(() => own.abort(), limit);
    return {
      signal: AbortSignal.any([this.life.signal, own.signal]),
      alive: () => {
        clearTimeout(timer);
        timer = setTimeout(() => own.abort(), limit);
      },
      done: () => clearTimeout(timer),
    };
  }

  private pause(tries: number): Promise<void> {
    this.set({ link: this.options.online?.() === false ? "offline" : "catching-up" });
    return new Promise((done) => {
      const go = () => {
        clearTimeout(timer);
        this.sleepers.delete(go);
        done();
      };
      const timer = setTimeout(go, (this.options.wait ?? backoff)(tries));
      this.sleepers.add(go);
    });
  }

  private setLink(link: LinkState): void {
    if (this.snapshot.link !== link) this.set({ link });
  }

  private set(change: Partial<LinkSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...change };
    this.emit();
  }

  /** A long history arrives as hundreds of events at once: one drawing for all of them. */
  private emit(): void {
    this.pendingEmit ??= setTimeout(() => {
      this.pendingEmit = null;
      for (const listener of this.listeners) listener();
    }, 0);
  }
}

interface Watch {
  signal: AbortSignal;
  alive: () => void;
  done: () => void;
}

/** The turn as it will look, drawn until the server confirms the message. */
export function withOutgoing(chat: ChatState, outgoing: Outgoing | null): ChatState {
  if (!outgoing) return chat;
  const turn = { id: `sending-${outgoing.clientId}`, userText: outgoing.text, inReplyTo: outgoing.inReplyTo, at: outgoing.at, status: "running" as const, waiting: false, trace: [], blocks: [], added: [] };
  return { ...chat, turns: [...chat.turns, turn] };
}
