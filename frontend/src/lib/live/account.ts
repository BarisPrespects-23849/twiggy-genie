import type { AddressIn, Diet, Me } from "../contracts/rest.ts";

export interface Refused {
  code: string;
  message: string;
  /** What is wrong with which field, by its name in the request. */
  fields: Record<string, string>;
}

export interface SignUp {
  email: string;
  password: string;
  display_name?: string;
  diet: Diet;
  allergens: string[];
  default_budget: number;
  address: AddressIn;
}

/** Signs up or logs in. The answer holds the person and never a token: that stays in a cookie this page can't read. */
export async function enter(action: "login" | "signup", body: SignUp | { email: string; password: string }): Promise<Me | Refused> {
  let answer: Response;
  try {
    answer = await fetch(`/session/${action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    return { code: "NO_ANSWER", message: "Twiggy can't be reached. Check your connection and try again.", fields: {} };
  }
  const said = (await answer.json().catch(() => null)) as { user?: Me; error?: { code: string; message: string; fields?: { field: string; message: string }[] } } | null;
  if (answer.ok && said?.user) return said.user;
  const { code = "ERROR", message = "That did not work. Try again in a moment.", fields = [] } = said?.error ?? {};
  return {
    code,
    message: code === "RATE_LIMITED" ? "Too many tries from here. Wait a minute, then try again." : code === "VALIDATION_ERROR" ? "Check the marked fields." : message,
    fields: Object.fromEntries(fields.map((f) => [f.field, f.message.replace(/^Value error, /, "")])),
  };
}
