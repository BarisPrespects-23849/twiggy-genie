/** Requests to our own server, which passes them on to the backend. The session is in a cookie this code cannot see. */

/** The backend's refusal, or ours, in the one shape both use. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

/** No answer at all: the request may or may not have arrived. */
export class NoAnswer extends Error {}

/** Problems that pass: worth asking again. */
export const passing = (error: unknown): boolean => error instanceof NoAnswer || (error instanceof ApiError && error.status >= 500);

export const isAbort = (error: unknown): boolean => error instanceof DOMException && error.name === "AbortError";

export interface Call {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  /** Kept through every repetition of one change. */
  key?: string;
  signal?: AbortSignal;
  /** The id of the last event of a stream that is taken up again. */
  after?: string;
}

export type Api = ReturnType<typeof createApi>;

export const newKey = () => crypto.randomUUID().replaceAll("-", "");

/**
 * `onSessionEnd`: the server no longer knows this session, or somebody else signed in on this browser.
 * `onServerTime`: what time it is at the server, from any answer.
 */
export function createApi(userId: string, { onSessionEnd, onServerTime }: { onSessionEnd: (why: "ended" | "changed") => void; onServerTime?: (ms: number) => void }) {
  /** The answer itself, for streams. Throws ApiError or NoAnswer. */
  async function open(path: string, { method = "GET", body, key, signal, after }: Call = {}): Promise<Response> {
    const headers = new Headers({ "X-Twiggy-User": userId });
    if (body !== undefined) headers.set("Content-Type", "application/json");
    if (key) headers.set("Idempotency-Key", key);
    if (after) headers.set("Last-Event-ID", after);
    let answer: Response;
    try {
      answer = await fetch(`/bff/${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal, cache: "no-store" });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new NoAnswer("no answer");
    }
    const date = Date.parse(answer.headers.get("Date") ?? "");
    if (date) onServerTime?.(date);
    if (answer.ok) return answer;
    const said = (await answer.json().catch(() => null)) as { error?: { code?: string; message?: string } } | null;
    const { code = "ERROR", message = "Something went wrong. Try again in a moment.", ...details } = said?.error ?? {};
    if (answer.status === 401) onSessionEnd("ended");
    if (code === "SESSION_CHANGED") onSessionEnd("changed");
    throw new ApiError(answer.status, code, message, details);
  }

  async function json<T>(path: string, call?: Call): Promise<T> {
    const answer = await open(path, call);
    if (answer.status === 204) return undefined as T;
    try {
      return (await answer.json()) as T;
    } catch (error) {
      if (call?.signal?.aborted) throw error;
      throw new NoAnswer("the answer was cut off");
    }
  }

  /** A change that may be repeated without counting twice: same key, a few tries. */
  async function change<T>(path: string, call: Call): Promise<T> {
    const key = newKey();
    for (let tries = 1; ; tries++) {
      try {
        return await json<T>(path, { ...call, key });
      } catch (error) {
        if (!passing(error) || tries >= 3) throw error;
        await new Promise((done) => setTimeout(done, 400 * tries));
      }
    }
  }

  return { open, json, change };
}
