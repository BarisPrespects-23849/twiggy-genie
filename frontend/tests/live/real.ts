import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";

import { expect, type Page } from "@playwright/test";

const APP = "http://localhost:3200";
const CONTROL = "http://127.0.0.1:8021";
export const PASSWORD = "correct horse battery";

/** What the database says. The screen is never the proof that something happened. */
export function db(sql: string): string[][] {
  // Values in these queries are ids and addresses the tests made up themselves.
  const out = execFileSync("psql", ["-d", "twiggy_web_test", "-AtF", "|", "-c", sql], { encoding: "utf8" });
  return out.trim() ? out.trim().split("\n").map((l) => l.split("|")) : [];
}
export const one = (sql: string): string => db(sql)[0]?.[0] ?? "";

export const newEmail = () => `web-${randomBytes(6).toString("hex")}@example.com`;

export interface Person {
  id: string;
  email: string;
}

/** A new person, signed in in this browser. Through our own server, as the form does it. */
export async function join(page: Page, profile: { diet?: string; allergens?: string[]; budget?: number; city?: string; name?: string; email?: string } = {}, origin = APP): Promise<Person> {
  const email = profile.email ?? newEmail();
  const answer = await page.request.post("/session/signup", {
    headers: { Origin: origin },
    data: {
      email,
      password: PASSWORD,
      display_name: profile.name ?? "Asha",
      diet: profile.diet ?? "veg",
      allergens: profile.allergens ?? [],
      default_budget: profile.budget ?? 500,
      address: { label: "Home", line1: "1 Test Road", city: profile.city ?? "Bengaluru" },
    },
  });
  expect(answer.status(), await answer.text()).toBe(200);
  const { user } = (await answer.json()) as { user: { id: string } };
  return { id: user.id, email };
}

export async function start(page: Page, profile: Parameters<typeof join>[1] = {}): Promise<Person> {
  const person = await join(page, profile);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(profile.name ?? "Asha");
  return person;
}

/** A request the way the app makes it, from inside the page: the cookie goes along, the page never sees it. */
export const ask = (page: Page, person: Person, method: string, path: string, body?: unknown) =>
  page.evaluate(
    async ({ id, method, path, body }) => {
      const answer = await fetch(`/bff/${path}`, {
        method,
        headers: { "X-Twiggy-User": id, "Idempotency-Key": crypto.randomUUID(), ...(body !== undefined && { "Content-Type": "application/json" }) },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      return { status: answer.status, body: await answer.json().catch(() => null) };
    },
    { id: person.id, method, path, body },
  );

export const control = async (path: string) => {
  const answer = await fetch(CONTROL + path, { method: "POST" });
  expect(answer.ok).toBe(true);
};

const box = (page: Page) => page.getByRole("textbox", { name: "Message Genie" }).locator("visible=true");
/** Types a message and sends it, without waiting for the reply. */
export async function type(page: Page, text: string) {
  await box(page).fill(text);
  await box(page).press("Enter");
}
/** Does something that starts a turn, and waits until that turn has ended. */
export async function turn(page: Page, begin: () => Promise<unknown>) {
  const all = page.locator("main article");
  const before = await all.count();
  await begin();
  await expect(all).toHaveCount(before + 1);
  await expect(all.last()).toHaveAttribute("aria-busy", "false", { timeout: 25_000 });
}
export const tell = (page: Page, text: string) => turn(page, () => type(page, text));

export const orders = (p: Person) => Number(one(`select count(*) from orders where user_id = '${p.id}'`));
export const cart = (p: Person) =>
  db(`select i.dish_id, i.quantity from cart_items i join carts c on c.id = i.cart_id where c.user_id = '${p.id}' order by i.position`).map(([dish, n]) => ({ dish, quantity: Number(n) }));
export const turns = (p: Person) => Number(one(`select count(*) from conversation_turns where user_id = '${p.id}'`));
export const talk = (page: Page) => /\/c\/([0-9a-f-]{36})/.exec(page.url())?.[1] ?? "";

/**
 * An order of this person's own, `ago` seconds in the past: a copy of their newest real one, made in the database because
 * nobody can wait for days. `steps`: after how many seconds it is accepted, cooked, on its way and delivered.
 */
export function earlier(p: Person, ago: number, { steps, cancelled = false, from }: { steps?: [number, number, number, number]; cancelled?: boolean; from?: string } = {}): string {
  const at = `now() - interval '${ago} seconds'`;
  const source = from ?? one(`select id from orders where user_id = '${p.id}' order by placed_at desc limit 1`);
  return one(`
    with o as (select * from orders where id = '${source}'),
    c as (
      insert into checkout_previews
      select (jsonb_populate_record(null::checkout_previews, to_jsonb(v) || jsonb_build_object('id', gen_random_uuid(), 'confirmation_hash', md5(random()::text), 'used_at', now()))).*
      from checkout_previews v join o on v.id = o.preview_id returning id
    ),
    n as (
      insert into orders
      select (jsonb_populate_record(null::orders, to_jsonb(o) || jsonb_build_object('id', gen_random_uuid(), 'preview_id', c.id, 'placed_at', ${at},
        'cancelled_at', ${cancelled ? `${at} + interval '1 second'` : "null::timestamptz"}
        ${steps ? `, 'schedule_seconds', to_jsonb(array[${steps.join(",")}]), 'sim_speed', 1` : ""}))).*
      from o, c returning id
    ),
    i as (insert into order_items select (jsonb_populate_record(null::order_items, to_jsonb(i) || jsonb_build_object('order_id', n.id))).* from order_items i, n where i.order_id = '${source}')
    select id from n`);
}
