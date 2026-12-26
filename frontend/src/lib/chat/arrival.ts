/**
 * When the page of an order opens by itself: once, right after it was placed in the conversation on screen, as soon as
 * Genie has finished saying so. Never again for the same order, whatever is said later, and never for one that was only
 * read back with its conversation.
 */
export interface Sight {
  conversationId: string | null;
  /** The last order placed in this conversation, as far as it is known. */
  order: string | null;
  /** Its history was not complete yet. */
  reading: boolean;
  running: boolean;
}

/** `seen` is what to remember for the next time, `open` the order to open now. */
export function arrival(seen: Sight, now: Sight): { seen: Sight; open: string | null } {
  const same = seen.conversationId === now.conversationId && !seen.reading && !now.reading;
  if (same && now.running) return { seen, open: null }; // judged when the reply is complete
  return { seen: now, open: same && now.order !== null && now.order !== seen.order ? now.order : null };
}
