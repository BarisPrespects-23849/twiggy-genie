/** Whether a request comes from this app's own pages. */
export function sameOrigin(method: string, headers: Headers, origin: string): boolean {
  const site = headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin") return false;
  // Every browser sends Origin with a request that is not a GET. Without one there is nothing to trust.
  return method === "GET" || headers.get("origin") === origin;
}

export const MAX_BODY = 16 * 1024;

/** The body as text ("" if there is none), or null if it is not JSON by its type or too long. Reading stops there. */
export async function readJsonBody(request: Request): Promise<string | null> {
  if (!request.body) return "";
  const parts: Uint8Array[] = [];
  let size = 0;
  for await (const part of request.body as unknown as AsyncIterable<Uint8Array>) {
    size += part.byteLength;
    if (size > MAX_BODY) return null;
    parts.push(part);
  }
  // An empty body may come as an empty stream and without a type.
  if (size > 0 && !/^application\/json\b/i.test(request.headers.get("content-type") ?? "")) return null;
  return Buffer.concat(parts).toString("utf8");
}

export const refuse = (status: number, code: string, message: string) =>
  Response.json({ error: { code, message } }, { status, headers: { "Cache-Control": "no-store" } });
