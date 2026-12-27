import "server-only";

import { cookies } from "next/headers";

import type { ChatRestrictions, Me } from "@/lib/contracts/rest";
import { type Answers, type First, found, PATHS, searches } from "@/lib/live/first";

import { readConfig } from "./config";
import { cookieName, readSession } from "./session";

/** Requests from this server to the backend. Nothing the browser sent is passed on unless the caller names it. */
export const callBackend = (path: string, init: RequestInit & { token?: string } = {}) => {
  const { token, headers, ...rest } = init;
  const all = new Headers(headers);
  if (token) all.set("Authorization", `Bearer ${token}`);
  return fetch(readConfig().api + path, { ...rest, headers: all, cache: "no-store", redirect: "error" });
};

/** The signed-in person, or null. Throws if the backend cannot be asked: that is not the same as signed out. */
export async function whoIsHere(): Promise<Me | null> {
  const session = readSession((await cookies()).get(cookieName(readConfig().secure))?.value);
  if (!session) return null;
  const answer = await callBackend("/api/me", { token: session.token, signal: AbortSignal.timeout(15_000) });
  if (answer.status === 401) return null;
  if (!answer.ok) throw new Error(`the backend answered ${answer.status}`);
  return (await answer.json()) as Me;
}

/** The page waits no longer than this for them. The browser asks for what is missing. */
const PATIENCE = 2_000;

/** And this much longer for the row that depends on the weather, which is not worth waiting for. */
const A_MOMENT = 300;

/** What the app of this person shows first, asked for together with the profile. */
export async function firstAnswers(me: Promise<Me | null>): Promise<Partial<First>> {
  const session = readSession((await cookies()).get(cookieName(readConfig().secure))?.value);
  if (!session) return {};
  const signal = AbortSignal.timeout(PATIENCE);
  /** `refused`: what it means if the backend says no, because it is an older one, say. */
  const ask = async <T>(path: string, body?: object, refused: T | null = null): Promise<T | null> => {
    try {
      const answer = await callBackend(`/api/${path}`, {
        token: session.token,
        signal,
        ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
      });
      return answer.ok ? ((await answer.json()) as T) : refused;
    } catch {
      return null;
    }
  };
  const said = ask<ChatRestrictions>(PATHS.restrictions);
  const row = async (name: "quick" | "rated") => {
    const [who, restrictions] = await Promise.all([me.catch(() => null), said]);
    const answer = who && restrictions && (await ask<Parameters<typeof found>[0]>("catalogue/search", searches(who, restrictions)[name]));
    return answer && found(answer);
  };
  const ordered = ask<Answers["orders"]>(PATHS.orders);
  const past = async () => ((await ordered)?.orders.length ? ask<Answers["forYou"]>(PATHS.forYou) : null);
  const hasAddress = me.then((who) => Boolean(who?.default_address), () => false);
  const soon = hasAddress.then((yes) => (yes ? ask<Answers["rightNow"]>(PATHS.rightNow, undefined, "none") : ("none" as const)));
  const [cart, conversations, orders, restrictions, quick, rated, forYou] = await Promise.all([
    ask<Answers["cart"]>(PATHS.cart),
    ask<Answers["conversations"]>(PATHS.conversations),
    ordered,
    said,
    row("quick"),
    row("rated"),
    past(),
  ]);
  const rightNow = await Promise.race([soon, new Promise<null>((done) => setTimeout(done, A_MOMENT, null))]);
  return { cart, conversations, orders, restrictions, quick, rated, forYou, rightNow };
}

let cities: { names: string[]; until: number } | null = null;

/** The cities Twiggy delivers in. The same for everybody and hardly ever new, so this server remembers them for an hour. */
export async function cityNames(): Promise<string[]> {
  if (cities && Date.now() < cities.until) return cities.names;
  const answer = await callBackend("/api/cities", { signal: AbortSignal.timeout(15_000) });
  if (!answer.ok) throw new Error(`the backend answered ${answer.status}`);
  const names = ((await answer.json()) as { name: string }[]).map((c) => c.name);
  if (names.length) cities = { names, until: Date.now() + 3_600_000 };
  return names;
}
