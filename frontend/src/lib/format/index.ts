const inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

export const rupees = (amount: number): string => `₹${inr.format(amount)}`;

/** The server writes "₹3480" in its questions; the same amount stands beside it as "₹3,480". */
export const grouped = (text: string): string => text.replace(/₹(\d{4,})/g, (_, n: string) => rupees(Number(n)));

/** Clock time in India, from the API's UTC timestamps. Safari writes "PM" where the server and Chrome write "pm". */
export const clock = (iso: string | number): string =>
  new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" })
    .format(new Date(iso))
    .replace(/\s?([ap])m$/i, (_, half: string) => ` ${half.toLowerCase()}m`);

const DAY = 86_400_000;
const dayNumber = (t: number) => Math.floor((t + 19_800_000) / DAY); // days in India

/** "today", "yesterday", "on 21 December". */
export function day(iso: string, now: number): string {
  const at = Date.parse(iso);
  const age = dayNumber(now) - dayNumber(at);
  if (age <= 0) return "today";
  if (age === 1) return "yesterday";
  return `on ${new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "long", timeZone: "Asia/Kolkata" }).format(at)}`;
}

export const allergenName = (code: string): string => code.replaceAll("_", " ");

export const list = (items: string[]): string =>
  new Intl.ListFormat("en", { style: "long", type: "conjunction" }).format(items);

/** "Paneer Tikka (Large)" -> name and portion, which cards show apart. */
export function splitName(name: string): { base: string; portion: string | null } {
  const m = /^(.*?)\s*\(([^)]*)\)$/.exec(name);
  return m ? { base: m[1]!, portion: m[2]! } : { base: name, portion: null };
}

const DIETS: Record<string, string> = { veg: "vegetarian", jain: "Jain", eggetarian: "vegetarian or egg" };

/**
 * The server's receipt (["veg", "no peanut", "no soy"]) as a person would say it: "Vegetarian, no peanut or
 * soy listed". "Listed" stays: the server checks what the restaurant declares, and nothing more.
 */
export function receiptText(receipt: string[]): string {
  const without = receipt.filter((r) => r.startsWith("no ")).map((r) => allergenName(r.slice(3)));
  const rest = receipt.filter((r) => !r.startsWith("no ")).map((r) => DIETS[r] ?? r);
  if (without.length) {
    rest.push(`no ${new Intl.ListFormat("en", { type: "disjunction" }).format(without)} listed`);
  }
  const text = rest.join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const SPICE = ["Not spicy", "Very mild", "Mild", "Medium spicy", "Hot", "Very hot"];
export const spiceLabel = (level: number): string => SPICE[Math.min(Math.max(level, 0), 5)]!;

export const items = (n: number): string => (n === 1 ? "1 item" : `${n} items`);
