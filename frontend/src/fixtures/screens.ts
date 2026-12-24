/**
 * The prototype's screens. Each is a recorded backend stream, stopped at some point. The recordings come from
 * scripts/record-streams.sh: real backend, invented catalogue, scripted model.
 */
import type { ChatEvent } from "../lib/contracts/chat.ts";
import cancelled from "./streams/cancelled.json" with { type: "json" };
import declined from "./streams/declined.json" with { type: "json" };
import dinner from "./streams/dinner.json" with { type: "json" };
import feast from "./streams/feast.json" with { type: "json" };
import held from "./streams/held.json" with { type: "json" };
import late from "./streams/late.json" with { type: "json" };
import lemon from "./streams/lemon.json" with { type: "json" };
import maybe from "./streams/maybe.json" with { type: "json" };
import meetha from "./streams/meetha.json" with { type: "json" };
import noodles from "./streams/noodles.json" with { type: "json" };
import south from "./streams/south.json" with { type: "json" };
import trouble from "./streams/trouble.json" with { type: "json" };
import { cutOff, unnamedReaction } from "./synthetic.ts";

const raw = { cancelled, declined, dinner, feast, held, late, lemon, maybe, meetha, noodles, south, trouble };
export const streams = raw as unknown as Record<keyof typeof raw, ChatEvent[]>;

/** The first `n` turns of a recording. */
export function turns(events: ChatEvent[], n: number): ChatEvent[] {
  const ids = [...new Set(events.map((e) => e.turn_id))].slice(0, n);
  return events.filter((e) => ids.includes(e.turn_id));
}

export interface Screen {
  /** What it shows, for the list of screens. */
  title: string;
  events: ChatEvent[];
  /** Minutes between the last event and the moment shown. */
  later?: number;
  link?: "offline" | "catching-up";
  /** Shows the page of the order instead of the conversation. */
  page?: boolean;
}

const { dinner: d } = streams;

export const screens = {
  welcome: { title: "Welcome", events: [] },
  recommendations: { title: "Three options", events: turns(d, 1) },
  cart: { title: "Options with a cart", events: turns(d, 3) },
  checkout: { title: "Checkout", events: turns(d, 4) },
  approval: { title: "Budget approval", events: turns(d, 5) },
  placed: { title: "Order placed", events: turns(d, 6), page: true },
  "in-chat": { title: "Order in the conversation", events: turns(d, 6) },
  "on-the-way": { title: "On the way", events: turns(d, 7), page: true },
  delivered: { title: "Delivered", events: turns(d, 8), page: true },
  cancelled: { title: "Cancelled", events: streams.cancelled, page: true },
  held: { title: "Question while an order waits", events: streams.held },
  maybe: { title: "“Maybe” is not a yes", events: turns(streams.maybe, 2) },
  declined: { title: "No, and the cart stays", events: streams.declined },
  expired: { title: "Price expired", events: turns(streams.late, 1), later: 11 },
  "two-approvals": { title: "Second approval", events: turns(streams.feast, 3) },
  alternatives: { title: "Nothing safe matches", events: streams.noodles },
  south: { title: "South Indian options", events: streams.south },
  reaction: { title: "Unnamed reaction", events: unnamedReaction },
  working: { title: "Genie at work", events: d.slice(0, 7) },
  "cut-off": { title: "Reply cut off", events: cutOff(turns(d, 4)) },
  trouble: { title: "Something failed", events: streams.trouble },
  offline: { title: "Offline", events: turns(d, 4), link: "offline" },
  missed: { title: "Missed events", events: d.slice(0, 40).filter((e) => e.seq !== 38), link: "catching-up" },
} satisfies Record<string, Screen>;

export type ScreenName = keyof typeof screens;

/** The moment a screen shows. */
export function nowFor({ events, later = 0.3 }: Screen): number {
  const last = events.at(-1);
  return (last ? Date.parse(last.at) : Date.parse("2026-12-23T14:05:00Z")) + later * 60_000;
}
