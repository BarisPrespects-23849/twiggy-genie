/**
 * What a person has written and not sent, kept by the browser for this tab, so that a reload or a new log-in does not
 * lose it. Each account has its own; nobody is ever shown another one's.
 */
const NAME = "draft ";
export const draftKey = (account: string) => NAME + account;

export type Shelf = Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">;

/** A message comes back that was not taken. What was written since stays, below it. */
export const rejoin = (sent: string, written: string | null): string =>
  !written ? sent : written === sent || written.startsWith(`${sent}\n`) ? written : `${sent}\n${written}`;

export const bringBack = (store: Shelf, key: string, sent: string): void => store.setItem(key, rejoin(sent, store.getItem(key)));

/** Somebody signs in where another person was before. */
export function dropOthers(store: Shelf, account: string): void {
  const keys = Array.from({ length: store.length }, (_, i) => store.key(i)!);
  for (const key of keys) if (key.startsWith(NAME) && key !== draftKey(account)) store.removeItem(key);
}
