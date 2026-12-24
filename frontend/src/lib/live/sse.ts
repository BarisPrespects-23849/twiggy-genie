/** One frame of a text/event-stream. */
export interface Frame {
  id: string | null;
  event: string;
  data: string;
}

/**
 * Reads server-sent events from a fetch body, frame by frame as they arrive. `onBytes` is called for every piece,
 * comments included: a keepalive is a sign of life even though it says nothing.
 */
export async function* frames(body: ReadableStream<Uint8Array>, onBytes?: () => void): AsyncGenerator<Frame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return; // a frame without its empty line is incomplete, and is asked for again
      onBytes?.();
      rest += decoder.decode(value, { stream: true });
      // A "\r" at the end may be the first half of "\r\n".
      const usable = rest.endsWith("\r") ? rest.length - 1 : rest.length;
      const text = rest.slice(0, usable).replace(/\r\n?/g, "\n");
      const parts = text.split("\n\n");
      rest = parts.pop()! + rest.slice(usable);
      for (const part of parts) {
        const frame = parse(part);
        if (frame) yield frame;
      }
    }
  } finally {
    // Also when the reader of the events stops early: the request behind it ends with it.
    await reader.cancel().catch(() => undefined);
  }
}

function parse(part: string): Frame | null {
  const frame: Frame = { id: null, event: "message", data: "" };
  const data: string[] = [];
  for (const line of part.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const at = line.indexOf(":");
    const field = at < 0 ? line : line.slice(0, at);
    const value = at < 0 ? "" : line.slice(at + 1).replace(/^ /, "");
    if (field === "data") data.push(value);
    else if (field === "id") frame.id = value;
    else if (field === "event") frame.event = value;
  }
  if (!data.length) return null;
  return { ...frame, data: data.join("\n") };
}
