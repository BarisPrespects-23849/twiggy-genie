import { NextResponse, type NextRequest } from "next/server";

import { callBackend } from "@/server/backend";
import { readConfig } from "@/server/config";
import { readJsonBody, refuse, sameOrigin } from "@/server/guard";
import { resolve } from "@/server/routes";
import { cookieName, goneCookie, readSession } from "@/server/session";

/** A turn may take 90 seconds, and the backend ends a stream of orders after 240. */
export const maxDuration = 300;
export const dynamic = "force-dynamic";

const PASS_IN = ["Accept", "Idempotency-Key", "Last-Event-ID"];
const PASS_OUT = ["Content-Type", "Retry-After", "X-Turn-Id"];

/** The one way from the browser to the backend: a fixed list of requests, the token added on the server. */
async function forward(request: NextRequest): Promise<Response> {
  const { origin, secure } = readConfig();
  const { pathname, searchParams } = request.nextUrl;
  const found = resolve(request.method, pathname, searchParams);
  if (!found) return refuse(404, "NOT_FOUND", "There is nothing here.");
  if (!sameOrigin(request.method, request.headers, origin)) return refuse(403, "BAD_ORIGIN", `This request did not come from ${origin}.`);

  const name = cookieName(secure);
  const session = readSession(request.cookies.get(name)?.value);
  if (!session) return refuse(401, "UNAUTHENTICATED", "Sign in to go on.");
  // Another person signed in from another tab: this page still shows the first one's data and must not act for the second.
  if (request.headers.get("X-Twiggy-User") !== session.userId) return refuse(409, "SESSION_CHANGED", "Someone else signed in on this browser.");

  const { rule, target } = found;
  if (rule.key && !/^[\w-]{8,100}$/.test(request.headers.get("Idempotency-Key") ?? "")) return refuse(400, "KEY_REQUIRED", "This change needs an Idempotency-Key.");
  const body = await readJsonBody(request);
  if (body === null) return refuse(413, "BAD_BODY", "The request is too long or is not JSON.");

  const headers = new Headers();
  for (const h of PASS_IN) if (request.headers.has(h)) headers.set(h, request.headers.get(h)!);
  if (body) headers.set("Content-Type", "application/json");
  // A browser that leaves ends this request. The turn itself goes on at the backend.
  const signal = rule.stream ? request.signal : AbortSignal.any([request.signal, AbortSignal.timeout(20_000)]);

  let answer: Response;
  try {
    answer = await callBackend(target, { method: rule.method, headers, body: body || undefined, token: session.token, signal });
  } catch {
    return refuse(502, "BACKEND_UNREACHABLE", "Twiggy can't be reached right now.");
  }

  // A stream must reach the browser piece by piece, so nobody may collect it to compress it. Other answers may be compressed.
  const out = new Headers(rule.stream ? { "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no" } : { "Cache-Control": "no-store" });
  for (const h of PASS_OUT) if (answer.headers.has(h)) out.set(h, answer.headers.get(h)!);
  // The body is handed on as it comes. Nothing here reads or collects it.
  const response = new NextResponse(answer.body, { status: answer.status, headers: out });
  if (answer.status === 401) response.cookies.set(name, "", goneCookie(secure));
  return response;
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST };
