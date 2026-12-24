import { hereAt } from "../lib/live/places.ts";

/**
 * The session is the backend's: a random token it stores only as a hash and can end at any time. The browser holds it
 * in a cookie that page scripts cannot read. The cookie also names whose it is, so that a tab left open by one person
 * can never act for another who signed in after them (see /bff).
 */
export interface Session {
  userId: string;
  token: string;
}

/** __Host-: https only, this host only, for every path. Plain http on this machine cannot use the prefix. */
export const cookieName = (secure: boolean) => (secure ? "__Host-twiggy" : "twiggy");

export const cookieValue = ({ userId, token }: Session) => `${userId}.${token}`;

export function readSession(value: string | undefined): Session | null {
  const found = /^([0-9a-f-]{36})\.([\w-]{20,200})$/.exec(value ?? "");
  return found ? { userId: found[1]!, token: found[2]! } : null;
}

export const cookieOptions = (secure: boolean, expires: Date) => ({ httpOnly: true, secure, sameSite: "lax" as const, path: "/", expires });

/**
 * What removes the cookie. It names every attribute again: a browser ignores a `__Host-` cookie without `Secure`, also
 * one that only deletes, and that is all `response.cookies.delete()` would send.
 */
export const goneCookie = (secure: boolean) => cookieOptions(secure, new Date(0));

/** Where to go after signing in: a page of this app, never another address. */
export const safeNext = (next: unknown): string => (typeof next === "string" && hereAt(next) ? next : "/");
