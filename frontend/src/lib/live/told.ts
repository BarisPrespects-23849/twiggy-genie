/**
 * Which step of an order the person has been told about, for all tabs of this browser: a tab that wakes up later does
 * not tell it again. Only the ids of orders on their way and their status, each account apart, and gone after a log-out.
 */
import type { OrderStatus } from "../contracts/chat.ts";
import type { Shelf } from "./draft.ts";

const NAME = "told ";

/**
 * True for the one tab that tells it. The storage alone can't decide between tabs that ask in the same instant, and they
 * do: an order moves on at one moment for all of them. A lock can. It is held until the storage has reached every tab.
 */
export async function firstToTell(store: Shelf, account: string, order: string, status: OrderStatus, locks: LockManager | undefined): Promise<boolean> {
  if (!isNew(store, account, order, status)) return false;
  if (!locks) return true;
  return new Promise((tell) => {
    void locks.request(`${NAME}${order} ${status}`, { ifAvailable: true }, (lock) => {
      tell(lock !== null);
      return lock && new Promise((done) => setTimeout(done, 5000));
    });
  });
}

/** Writes it down, and says whether it was not there yet. */
export function isNew(store: Shelf, account: string, order: string, status: OrderStatus): boolean {
  let told: Record<string, OrderStatus> = {};
  try {
    told = JSON.parse(store.getItem(NAME + account) ?? "{}") as typeof told;
  } catch {
    // Somebody else's text under this name: start again.
  }
  if (told[order] === status) return false;
  const known = Object.entries(told).filter(([id]) => id !== order);
  store.setItem(NAME + account, JSON.stringify(Object.fromEntries([...known.slice(-9), [order, status]])));
  return true;
}

export const forgetTold = (store: Shelf): void => {
  const keys = Array.from({ length: store.length }, (_, i) => store.key(i)!);
  for (const key of keys) if (key.startsWith(NAME)) store.removeItem(key);
};
