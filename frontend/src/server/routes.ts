/**
 * What the browser may reach on the backend, and nothing else. A path is forwarded only if it matches one of these
 * patterns completely, so no other address can be built from it. Left out on purpose:
 * - /api/auth: only through /session, because its answers hold the token;
 * - /api/me/tokens: mints tokens that page scripts could read;
 * - /api/checkout: orders go through the chat and its questions;
 * - /api/eval, /mcp, /docs: not for the web app.
 */
export interface Rule {
  method: "GET" | "POST" | "PATCH" | "DELETE";
  path: RegExp;
  /** Query parameters that are passed on, with the form each must have. */
  query?: Record<string, RegExp>;
  /** A cart change must carry an Idempotency-Key, so that a repeated request cannot count twice. */
  key?: true;
  /** Server-sent events: no time limit here, the client watches the silence. */
  stream?: true;
}

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const NUMBER = /^\d{1,9}$/;
const TRUE = /^true$/;
const path = (text: string) => new RegExp(`^${text.replaceAll("{uuid}", UUID)}$`);

const RULES: Rule[] = [
  { method: "GET", path: path("me") },
  { method: "GET", path: path("me/for-you") },
  { method: "GET", path: path("me/right-now") },
  { method: "PATCH", path: path("me/profile") },
  { method: "POST", path: path("me/addresses"), query: { make_default: TRUE } },
  { method: "PATCH", path: path("me/addresses/{uuid}") },
  { method: "POST", path: path("me/addresses/{uuid}/default") },
  { method: "DELETE", path: path("me/addresses/{uuid}") },

  { method: "POST", path: path("catalogue/search") },
  { method: "GET", path: path("restaurants/R\\d{3}/menu") },

  { method: "GET", path: path("cart") },
  { method: "POST", path: path("cart/items"), key: true },
  { method: "PATCH", path: path("cart/items/D\\d{4}"), key: true },
  { method: "DELETE", path: path("cart/items/D\\d{4}"), query: { expected_version: NUMBER }, key: true },
  // The person's own limits only. Diet and allergens said in a chat are released under chat/restrictions.
  { method: "DELETE", path: path("cart/constraints"), query: { limit: /^(max_total|max_eta_minutes|max_spice)$/ }, key: true },

  { method: "GET", path: path("orders"), query: { limit: NUMBER, cursor: /^[\w=.-]{1,200}$/ } },
  { method: "GET", path: path("orders/events"), stream: true },
  { method: "GET", path: path("orders/{uuid}") },
  { method: "POST", path: path("orders/{uuid}/cancel") },

  { method: "GET", path: path("conversations"), query: { limit: NUMBER, before: /^[\dTZ:.+-]{10,40}$/ } },
  { method: "POST", path: path("conversations") },
  { method: "GET", path: path("conversations/{uuid}"), query: { limit: NUMBER } },
  { method: "DELETE", path: path("conversations/{uuid}") },
  { method: "POST", path: path("conversations/{uuid}/messages"), stream: true },
  { method: "GET", path: path("conversations/{uuid}/events"), query: { after: NUMBER }, stream: true },

  { method: "GET", path: path("chat/restrictions") },
  { method: "DELETE", path: path("chat/restrictions"), query: { allergen: /^[\p{L}\p{N} _'-]{1,60}$/u, diet: TRUE } },
];

/** The backend path and query for a request to /bff/…, or null if it is not on the list. */
export function resolve(method: string, pathname: string, search: URLSearchParams): { rule: Rule; target: string } | null {
  const wanted = pathname.replace(/^\/bff\//, "");
  const rule = RULES.find((r) => r.method === method && r.path.test(wanted));
  if (!rule) return null;
  const query = new URLSearchParams();
  for (const [name, value] of search) {
    // A parameter nobody planned for is refused, not dropped: dropping one could widen what a request does.
    if (!rule.query?.[name]?.test(value)) return null;
    query.append(name, value);
  }
  return { rule, target: `/api/${wanted}${query.size ? `?${query}` : ""}` };
}
