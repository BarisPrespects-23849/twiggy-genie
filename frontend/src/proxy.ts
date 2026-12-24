import { NextResponse, type NextRequest } from "next/server";

import { readConfig } from "@/server/config";
import { cookieName, readSession } from "@/server/session";

const OPEN = /^\/(?:login|signup|credits|prototype)(?:\/|$)/;

/**
 * Before every page: a content security policy with a fresh nonce, and the way to the log-in for people without a
 * session cookie. Whether the session still counts is decided by the backend, in the layout and on every request.
 */
export function proxy(request: NextRequest) {
  const { origin, secure } = readConfig();
  const { pathname } = request.nextUrl;
  if (!OPEN.test(pathname) && !readSession(request.cookies.get(cookieName(secure))?.value)) {
    const login = new URL("/login", origin);
    if (pathname !== "/") login.searchParams.set("next", pathname);
    return NextResponse.redirect(login);
  }

  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const dev = process.env.NODE_ENV === "development";
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'", // the animation and menu libraries set style attributes
    "img-src 'self' data: blob:",
    "font-src 'self'",
    `connect-src 'self'${dev ? " ws:" : ""}`,
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(secure ? ["upgrade-insecure-requests"] : []),
  ].join("; ");

  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

export const config = {
  matcher: ["/((?!bff/|session/|_next/|food/|icon.svg|favicon.ico).*)"],
};
