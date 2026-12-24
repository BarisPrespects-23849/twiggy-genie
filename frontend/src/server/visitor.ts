import { createHmac } from "node:crypto";
import { isIP } from "node:net";

/**
 * The backend limits log-ins and sign-ups by address, and everybody who uses this app reaches it from this server. So
 * this server says for whom it is asking, signed with a secret both know. The backend ignores the header if anything
 * about it is wrong (backend/app/core/visitor.py; both sides test the same example).
 */
export const HEADER = "X-Twiggy-Visitor";

/**
 * The visitor's address as the host in front of this server wrote it. A header with more than one value was not
 * written by that host alone, and picking one of them would mean believing the visitor.
 */
export function visitorAddress(headers: Headers, name: string): string | null {
  const value = headers.get(name)?.trim() ?? "";
  return isIP(value) && !value.includes("%") ? value : null;
}

export function signVisitor(secret: string, method: string, path: string, address: string, now = Date.now()): string {
  const seconds = Math.floor(now / 1000);
  const signature = createHmac("sha256", secret).update(["v1", seconds, method, path, address].join("\n")).digest("hex");
  return `v1;${seconds};${address};${signature}`;
}
