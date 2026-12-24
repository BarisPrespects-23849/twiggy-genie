import "server-only";

import { cookies } from "next/headers";

import type { Me } from "@/lib/contracts/rest";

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

/** The cities Twiggy delivers in. */
export async function cityNames(): Promise<string[]> {
  const answer = await callBackend("/api/cities", { signal: AbortSignal.timeout(15_000) });
  if (!answer.ok) throw new Error(`the backend answered ${answer.status}`);
  return ((await answer.json()) as { name: string }[]).map((c) => c.name);
}
