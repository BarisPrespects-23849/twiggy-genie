/** Where the backend is, which address this app has, and how it knows its visitors. Read on the server only. */
export interface ServerConfig {
  /** The backend, without a trailing slash. */
  api: string;
  /** Exactly what a browser sends as Origin. */
  origin: string;
  /** Over https the cookie gets its strictest form. */
  secure: boolean;
  /** How visitors are told apart for the log-in limit. Null on this machine, where nobody else comes. */
  visitors: { header: string; secret: string } | null;
}

/** Headers a host writes itself, over whatever the visitor sent: Vercel the first two, Railway the last. */
const BY_THE_HOST = ["x-forwarded-for", "x-vercel-forwarded-for", "x-real-ip"];
const MIN_SECRET = 32; // as in backend/app/core/visitor.py

const LOCAL = ["localhost", "127.0.0.1", "[::1]"];

function address(name: string, value: string | undefined, fallback: string | null): URL {
  const text = value?.trim() || fallback;
  if (!text) throw new Error(`${name} is not set`);
  const url = new URL(text);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && LOCAL.includes(url.hostname)))
    throw new Error(`${name} must use https, except on this machine`);
  if (url.pathname !== "/" || url.search || url.hash || url.username || url.password) throw new Error(`${name} must be an origin only`);
  return url;
}

function visitors(env: Record<string, string | undefined>, local: boolean): ServerConfig["visitors"] {
  const [header, secret] = [env.TWIGGY_CLIENT_IP_HEADER?.trim().toLowerCase(), env.TWIGGY_PROXY_SECRET?.trim()];
  if (!header && !secret && local) return null;
  if (!header || !BY_THE_HOST.includes(header)) throw new Error(`TWIGGY_CLIENT_IP_HEADER must be one of ${BY_THE_HOST.join(", ")}`);
  if (!secret || secret.length < MIN_SECRET) throw new Error(`TWIGGY_PROXY_SECRET must have at least ${MIN_SECRET} random characters`);
  return { header, secret };
}

/** Fails closed: a production server with a variable missing answers nothing. */
export function readConfig(env: Record<string, string | undefined> = process.env): ServerConfig {
  const local = env.NODE_ENV !== "production";
  const api = address("TWIGGY_API_URL", env.TWIGGY_API_URL, local ? "http://127.0.0.1:8010" : null);
  const app = address("TWIGGY_APP_ORIGIN", env.TWIGGY_APP_ORIGIN, local ? "http://localhost:3000" : null);
  return { api: api.origin, origin: app.origin, secure: app.protocol === "https:", visitors: visitors(env, local) };
}
