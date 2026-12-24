import type { Me } from "../../lib/contracts/rest.ts";
import { SampleBackend } from "./backend.ts";

const HOUR = 3_600_000;

/** A person who has ordered before: every past conversation and order was really played through the sample backend. */
export function demoBackend(me: Me, now: () => number): SampleBackend {
  let shift = 0;
  const backend = new SampleBackend(me, () => now() + shift);
  const talk = (hoursAgo: number, first: string, ...more: string[]) => {
    shift = -hoursAgo * HOUR;
    const { id } = backend.send(null, first, null);
    for (const text of more) {
      shift += 40_000;
      const prompt = backend.conversations().find((c) => c.id === id)!.awaiting_reply_to;
      backend.send(id, text, prompt);
    }
  };
  talk(49, "Millet khichdi for lunch", "yes");
  talk(23, "Something sweet", "1", "yes");
  talk(4, "South Indian food");
  shift = 0;
  return backend;
}
