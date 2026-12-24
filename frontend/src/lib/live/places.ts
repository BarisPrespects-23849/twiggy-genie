import type { ConversationSummary } from "../contracts/rest.ts";

const ID = "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})";
const TALK = new RegExp(`^/c/${ID}$`);
const ORDER = new RegExp(`^/orders/${ID}$`);

export interface Here {
  where: "chat" | "orders" | "preferences" | { order: string };
  /** The conversation in the address; null on the start page. Undefined on the other pages: the open one stays open. */
  talk?: string | null;
}

/** What an address of the app shows, or null if it is none. */
export function hereAt(path: string): Here | null {
  if (path === "/") return { where: "chat", talk: null };
  if (path === "/orders" || path === "/preferences") return { where: path === "/orders" ? "orders" : "preferences" };
  const talk = TALK.exec(path)?.[1];
  if (talk) return { where: "chat", talk };
  const order = ORDER.exec(path)?.[1];
  return order ? { where: { order } } : null;
}

const LEAD = /^(?:(?:hey|hi|hello)[\s,]+)?(?:(?:genie)[\s,]+)?(?:(?:can|could) you (?:please )?|please )?(?:show me|get me|find me|give me|order me|order|i want|i would like|i['’]d like)\s+(?=\S)/i;

/** The server names a conversation after its first message, cut at 60 characters. This is that, as a heading. */
export function titleOf(text: string): string {
  if (/^checkout$/i.test(text.trim())) return "Order from your cart"; // what the button of the cart says to Genie
  const cut = text.length >= 60;
  const core = text.trim().replace(LEAD, "").replace(/[\s,]+please[.!?]*$/i, "").replace(/[\s,.!?]+$/, "") || text.trim();
  return core ? `${core.charAt(0).toUpperCase()}${core.slice(1)}${cut ? "…" : ""}` : "New conversation";
}

/** The list for the sidebar. A conversation that was started but never got a message is not one. */
export function listed(all: ConversationSummary[], open: { id: string; text: string; now: number } | null): ConversationSummary[] {
  const known = all.filter((c) => c.turn_count > 0).map((c) => ({ ...c, title: titleOf(c.title) }));
  if (!open || known.some((c) => c.id === open.id)) return known;
  const at = new Date(open.now).toISOString();
  return [
    { id: open.id, title: titleOf(open.text), phase: "idle", awaiting_reply_to: null, turn_count: 1, last_seq: 0, running_turn_id: null, created_at: at, updated_at: at },
    ...known,
  ];
}
