import { NextResponse, type NextRequest } from "next/server";

import type { Me } from "@/lib/contracts/rest";
import { callBackend } from "@/server/backend";
import { readConfig } from "@/server/config";
import { readJsonBody, refuse, sameOrigin } from "@/server/guard";
import { cookieName, cookieOptions, cookieValue, goneCookie, readSession, safeNext } from "@/server/session";
import { HEADER, signVisitor, visitorAddress } from "@/server/visitor";

export const dynamic = "force-dynamic";

const FIELDS = {
  login: ["email", "password"],
  signup: ["email", "password", "display_name", "diet", "allergens", "default_budget", "address"],
} as const;

const end = async (token: string) => {
  try {
    await callBackend("/api/auth/logout", { method: "POST", token, signal: AbortSignal.timeout(5_000) });
  } catch {
    // The cookie goes either way. A token nobody holds any more runs out by itself.
  }
};

/**
 * /session/ended: a page found that the session no longer counts. Pages cannot change cookies, so they send the browser
 * here. The backend is asked again, so that following a link to this address never signs anybody out.
 */
export async function GET(request: NextRequest, { params }: RouteContext<"/session/[action]">): Promise<Response> {
  if ((await params).action !== "ended") return refuse(404, "NOT_FOUND", "There is nothing here.");
  const { origin, secure } = readConfig();
  const next = safeNext(request.nextUrl.searchParams.get("next"));
  const name = cookieName(secure);
  const session = readSession(request.cookies.get(name)?.value);
  const answer = session && (await callBackend("/api/me", { token: session.token, signal: AbortSignal.timeout(5_000) }).catch(() => null));
  const go = (to: string) => NextResponse.redirect(new URL(to, origin), { headers: { "Cache-Control": "no-store" } });
  if (answer?.ok) return go(next);
  const response = go(`/login?ended=1${next === "/" ? "" : `&next=${encodeURIComponent(next)}`}`);
  if (answer?.status === 401) response.cookies.set(name, "", goneCookie(secure));
  return response;
}

/** Sign-up, log-in, log-out. The token goes from the backend into the cookie and is never in an answer to the page. */
export async function POST(request: NextRequest, { params }: RouteContext<"/session/[action]">): Promise<Response> {
  const { action } = await params;
  const { origin, secure, visitors } = readConfig();
  if (action !== "login" && action !== "signup" && action !== "logout") return refuse(404, "NOT_FOUND", "There is nothing here.");
  if (!sameOrigin("POST", request.headers, origin)) return refuse(403, "BAD_ORIGIN", `This request did not come from ${origin}.`);

  const name = cookieName(secure);
  const before = readSession(request.cookies.get(name)?.value);
  if (action === "logout") {
    if (before) await end(before.token);
    const response = new NextResponse(null, { status: 204, headers: { "Cache-Control": "no-store" } });
    response.cookies.set(name, "", goneCookie(secure));
    return response;
  }

  const body = await readJsonBody(request);
  let given: Record<string, unknown>;
  try {
    given = JSON.parse(body ?? "") as Record<string, unknown>;
    if (typeof given !== "object" || given === null) throw new Error();
  } catch {
    return refuse(400, "BAD_BODY", "The request is too long or is not JSON.");
  }
  const sent = Object.fromEntries(FIELDS[action].filter((f) => given[f] !== undefined).map((f) => [f, given[f]]));

  const path = `/api/auth/${action}`;
  const headers = new Headers({ "Content-Type": "application/json" });
  const address = visitors && visitorAddress(request.headers, visitors.header);
  if (address) headers.set(HEADER, signVisitor(visitors.secret, "POST", path, address));
  // Never the header itself in the log. Without an address the visitor shares this server's own limit.
  else if (visitors) console.warn(`No single visitor address in ${visitors.header}: is TWIGGY_CLIENT_IP_HEADER right for this host?`);

  let answer: Response;
  try {
    answer = await callBackend(path, {
      method: "POST",
      headers,
      body: JSON.stringify(sent),
      signal: AbortSignal.timeout(20_000),
    });
  } catch {
    return refuse(502, "BACKEND_UNREACHABLE", "Twiggy can't be reached right now. Try again in a moment.");
  }
  const said = (await answer.json().catch(() => null)) as { error?: { code: string; message: string; fields?: unknown }; token?: string; expires_at?: string; user?: Me } | null;
  if (!answer.ok || !said?.token || !said.user || !said.expires_at) {
    const error = said?.error ?? { code: "BACKEND_ERROR", message: "Twiggy could not answer. Try again in a moment." };
    return NextResponse.json({ error }, { status: answer.ok ? 502 : answer.status, headers: { "Cache-Control": "no-store" } });
  }
  if (before) await end(before.token); // one browser, one session
  const response = NextResponse.json({ user: said.user }, { headers: { "Cache-Control": "no-store" } });
  response.cookies.set(name, cookieValue({ userId: said.user.id, token: said.token }), cookieOptions(secure, new Date(said.expires_at)));
  return response;
}
