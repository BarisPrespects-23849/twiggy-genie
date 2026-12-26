import type { NoteStep, Turn } from "./reducer.ts";

/**
 * How a safety event looks. Green is kept for one meaning: a protection is on. An event that stopped something
 * needs attention, and one that only records what the person did is plain. Unknown events ask for attention.
 */
export type NoteTone = "protected" | "attention" | "plain";

const TONES: Record<string, NoteTone> = {
  restrictions: "protected",
  spending_limit_kept: "protected",
  address_fixed: "protected",
  reported_text: "protected",
  advance_approval_ignored: "protected",
  user_selection: "plain",
  consent: "plain",
  approval: "plain",
  spending_limit_approved: "plain",
  comparison: "plain",
  ungrounded: "plain",
  model_output: "plain",
  no_pending_consent: "plain",
};

/** Nothing was found, or nothing better. Only if diet or allergies are the reason, that is a matter of safety. */
const guarded = ({ details }: NoteStep): boolean => details.reason === "diet_or_allergens" || Object.keys(details.blocked_for_safety ?? {}).length > 0;

export const noteTone = (note: NoteStep): NoteTone => (note.check === "no_substitution" && !guarded(note) ? "plain" : (TONES[note.check ?? ""] ?? "attention"));

/** Genie's reply says these in its own words. They stay readable in the fold with the other steps. */
export const inTheReply = (note: NoteStep): boolean => ["no_substitution", "comparison", "no_pending_consent"].includes(note.check ?? "") && noteTone(note) === "plain";

const APPROVED: Record<string, string> = {
  OVER_BUDGET_CONFIRMATION_REQUIRED: "For going above your usual budget",
  HIGH_VALUE_CONFIRMATION_REQUIRED: "For an order above ₹2,000",
};
const WORDS: Record<string, string> = {
  consent: "For the order as shown",
  no_pending_consent: "That yes had nothing to confirm.",
};

/** Notes that say what a short answer meant. They stand under the answer itself: "1" is Kadai Paneer. */
const MEANT = ["user_selection", "consent", "approval"];

/** The server's sentence, except where it carries a code or wording meant for programs. */
export function noteText(note: NoteStep): string {
  const code = note.check === "approval" ? String(note.details.code) : "";
  return APPROVED[code] ?? WORDS[note.check ?? ""] ?? note.text;
}

/**
 * Text taken out of a restaurant's listing. The server's sentence is written for programs, so people get it in plain
 * words; its own words stand in the fold. A note in any other wording is shown as it is.
 */
export const listingNote = (name: string, note: string): string =>
  note.includes("removed as unsafe")
    ? `The listing of ${name} had text written like instructions. It was removed, and Genie did not follow it.`
    : `${name}: ${note}`;

/** What a plain yes or no does, by the kind of question. The button says it; the reply stays "yes" or "no". */
const ANSWERS: Record<string, { no: string; yes: string }> = {
  switch_restaurant: { no: "Keep my cart", yes: "Replace my cart" },
  raise_limit: { no: "Keep my limit", yes: "Raise my limit" },
  cancel_order: { no: "Keep the order", yes: "Cancel the order" },
  partial_order: { no: "Not now", yes: "Add to cart" },
  unknown_allergy: { no: "Leave it out", yes: "Add it anyway" },
};
export const answers = (kind: string | null) => ANSWERS[kind ?? ""] ?? { no: "No", yes: "Yes" };

export const meaning = (turn: Turn): NoteStep | undefined => safetyNotes(turn).find((n) => MEANT.includes(n.check ?? ""));

export const safetyNotes = (turn: Turn): NoteStep[] => turn.trace.filter((s): s is NoteStep => s.kind === "safety");

/**
 * Why a search found nothing, where Genie's reply does not say it already. If a later step of the same turn put the
 * dish into an order, the finding was overtaken: it is history then, and goes into the fold.
 */
export function findings(turn: Turn): { open: string[]; overtaken: string[] } {
  const all = turn.blocks.flatMap((b) => (b.kind === "restaurants" && b.data.no_match?.summary ? [b.data.no_match.summary] : []));
  if (turn.blocks.some((b) => b.kind === "checkout")) return { open: [], overtaken: all };
  const said = turn.blocks.flatMap((b) => (b.kind === "text" ? [b.text] : [])).join(" ");
  return { open: all.filter((s) => !said.includes(s.replace(/\.$/, ""))), overtaken: [] };
}

/** Restrictions taken over from another chat are told in the reply itself, in a whole sentence: not twice. */
export const toldInReply = (note: NoteStep, turn: Turn): boolean => note.details.inherited === true && turn.blocks.some((b) => b.kind === "text");

/**
 * No model answered, so Genie could not read the message and did nothing. Sending it again may work; if a daily limit is
 * the reason it cannot, and the reply says until when.
 */
export const unread = (turn: Turn): boolean => {
  const failed = turn.trace.filter((s) => s.kind !== "tool" && s.check === "MODEL_UNAVAILABLE");
  const did = turn.trace.some((s) => s.kind === "tool" && s.tool !== "get_profile" && s.tool !== "view_cart") || turn.blocks.some((b) => b.kind !== "text");
  return failed.length > 0 && !did && !failed.some((s) => s.kind !== "tool" && /limit/i.test(s.text));
};

/** What is known after a turn was cut off. If the order was being placed, only the order list knows the outcome. */
export function cutShort(turn: Turn): string | null {
  if (turn.status !== "interrupted") return null;
  return turn.trace.some((s) => s.kind === "tool" && s.tool === "place_order")
    ? "Genie was placing your order when it stopped. Ask “track my order” before you order again."
    : "Nothing was ordered in it. Your cart is as shown.";
}

/** What a screen reader hears when a reply is complete: the warnings first, then the whole reply. */
export function announcement(turn: Turn | undefined): string {
  if (!turn) return "";
  if (turn.status === "running") return "Genie is working on it";
  const said = turn.blocks.flatMap((b) =>
    b.kind === "text" ? [b.text] : b.kind === "error" ? [b.message] : [],
  );
  const stopped = cutShort(turn);
  const cut = stopped ? [`This reply was cut off. ${stopped}`] : [];
  return [...safetyNotes(turn).filter((n) => noteTone(n) !== "plain" && !toldInReply(n, turn)).map(noteText), ...findings(turn).open, ...cut, ...said].join(" ");
}
