/**
 * What Genie wrote, as somebody would say it. Prices, amounts and times are spelled out; what is only for eyes, or for
 * nobody else's ears, is left out. Only words that stand in the reply are used: the steps behind it are not read.
 */
import { cutShort, findings, noteText, noteTone, safetyNotes } from "../chat/notes.ts";
import type { Turn } from "../chat/reducer.ts";

const count = (n: string, one: string, many: string) => `${n} ${n === "1" ? one : many}`;
const plain = (n: string) => n.replaceAll(",", "");

/** "19:51 IST", as the server writes it. */
function time(hours: string, minutes: string): string {
  const h = Number(hours);
  return `${h % 12 || 12}${minutes === "00" ? "" : `:${minutes}`} ${h < 12 ? "am" : "pm"}`;
}

export function spoken(text: string): string {
  return (
    text
      .replace(/(?<=[\p{L}\p{N})”"])[ \t]*\n+/gu, ". ")
      // For nobody's ears: links, addresses of people, and names only computers use.
      .replace(/\bhttps?:\/\/\S+|\bwww\.\S+/gi, "")
      .replace(/\S+@\S+\.\w+/g, "")
      .replace(/\b(?:cnf|ack|q|tg|t)_[\w-]{4,}|\b[0-9a-f]{8}-[0-9a-f-]{27}\b|\b[RD]\d{3,4}\b/g, "")
      .replace(/\+?\d(?:[\s-]?\d){9,}/g, "")
      .replace(/\p{Extended_Pictographic}|\u{fe0f}/gu, "")
      // Numbers
      .replace(/(?:₹|\bRs\.?)\s?(\d+(?:,\d+)*)/g, (_, n: string) => count(plain(n), "rupee", "rupees"))
      .replace(/\b(\d{1,2}):(\d{2})(?:\s?IST\b)/g, (_, h: string, m: string) => time(h, m))
      .replace(/~\s?(?=\d)/g, "about ")
      .replace(/\b(\d+)\s?mins?\b/g, (_, n: string) => count(n, "minute", "minutes"))
      .replace(/\b(\d+(?:\.\d+)?)\s?km\b/g, (_, n: string) => count(n, "kilometre", "kilometres"))
      .replace(/(\d)\s?[×x]\s(?=\p{L})/gu, "$1 ")
      .replace(/(^|[\s(:;])(\d)\)\s/g, "$1Option $2: ")
      .replace(/(\d)\s?[–-]\s?(?=\d)/g, "$1 to ")
      // Signs that a voice names or trips over
      .replace(/(?<=[.!?])\s*\(([^()]*)\)/g, " $1.")
      .replace(/\s*\(([^()]*)\)/g, ", $1")
      .replace(/[“”"*_`#•]|(?<!\w)['‘]|['’](?!\w)/g, "")
      .replace(/\s*[—–;]\s*/g, ". ")
      .replace(/\s*&\s*/g, " and ")
      .replace(/\s+([,.!?:])/g, "$1")
      .replace(/([,.:])(?:\s*[,.])+/g, "$1")
      .replace(/\s+/g, " ")
      .trim()
  );
}

/** A turn's reply as text for the voice. The street of a delivery address is not read out: others may be listening. */
export function aloud(turn: Turn): string {
  const places = turn.blocks.flatMap((b) => (b.kind === "checkout" && b.data.deliver_to ? [b.data.deliver_to] : []));
  const parts = [
    ...safetyNotes(turn).filter((n) => noteTone(n) === "attention").map(noteText),
    ...findings(turn).open,
    ...turn.blocks.flatMap((b) => (b.kind === "text" ? [b.text] : b.kind === "error" ? [b.message] : [])),
    ...(cutShort(turn) ? [`This reply was cut off. ${cutShort(turn)}`] : []),
  ];
  const text = parts.join("\n");
  return spoken(places.reduce((all, place) => all.replaceAll(place, place.split(":")[0]!), text));
}

/** In pieces: Chrome falls silent in the middle of long ones. */
export function pieces(text: string, longest = 180): string[] {
  const out: string[] = [];
  for (const sentence of text.split(/(?<=[.!?])\s+/)) {
    const last = out.at(-1);
    if (last !== undefined && last.length + sentence.length < longest) out[out.length - 1] = `${last} ${sentence}`;
    else if (sentence) out.push(sentence);
  }
  return out;
}
