/**
 * Shortens a reply that stands next to its own cards. Nothing is read out of the text: the part that may go is
 * rebuilt from the card's data and removed only where it is found word for word. Everything else, a warning above
 * all, stays, and a reply that does not match is shown whole.
 */
import type { CheckoutSummary, ComparisonResult } from "../contracts/chat.ts";
import type { Block } from "./reducer.ts";

const amount = (n: number) => n.toLocaleString("en-IN");
const literal = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function optionLines({ options }: ComparisonResult): RegExp {
  const lines = options.map(({ index, dish: d }) =>
    literal(
      `${index}) ${d.name}${d.restaurant_name ? ` at ${d.restaurant_name}` : ""}, ₹${amount(d.price)}` +
        (d.eta_minutes ? `, ~${d.eta_minutes} min` : ""),
    ),
  );
  return new RegExp(`:? ${lines.join("; ")}\\.?`);
}

function orderLines(o: CheckoutSummary): RegExp {
  const items = o.items.map((i) => `${i.quantity} × ${i.name} (₹${amount(i.line_total)})`).join(", ");
  const eta = `(?:about|lagbhag) ${o.eta_minutes} min(?: mein)?`;
  const to = `(?:delivered to )?${literal(o.deliver_to ?? "")}(?: par)?`;
  return new RegExp(`:? ${literal(items)}\\. Total ₹${amount(o.total)}, ${eta}, ${to}\\.`);
}

/**
 * `past`: the conversation has moved on. "Reply 'yes' to place this order" under an old order would then be wrong, so
 * what follows the old order goes too. The order that counts now carries its own warning and question.
 */
export function condense(text: string, blocks: readonly Block[], past = false): { text: string; shortened: boolean } {
  let short = text;
  for (const b of blocks) {
    if (b.kind === "options") short = short.replace(optionLines(b.data), ".");
    if (b.kind === "checkout") {
      const found = orderLines(b.data).exec(short);
      if (!found) continue;
      const before = `${short.slice(0, found.index)}.`;
      const after = past ? "" : short.slice(found.index + found[0].length);
      // "Added two. Your order from Copper Ladle." The panel says whose order it is, so that sentence goes as well.
      const title = `Your order from ${b.data.restaurant_name}.`;
      short = ((before.endsWith(title) && before.length + after.length > title.length ? before.slice(0, -title.length).trimEnd() : before) + after).trim();
    }
  }
  return { text: short, shortened: short !== text };
}
