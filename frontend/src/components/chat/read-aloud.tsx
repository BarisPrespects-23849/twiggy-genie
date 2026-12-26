"use client";

import { Square, Volume2 } from "lucide-react";
import { useSyncExternalStore } from "react";

import type { Turn } from "@/lib/chat/reducer";
import { aloud } from "@/lib/voice/spoken";
import { voice } from "@/lib/voice/voice";

/** Reads one reply. Never by itself, and only one at a time. */
export function ReadAloud({ turn }: { turn: Turn }) {
  const there = useSyncExternalStore(voice.subscribe, voice.canRead, () => false);
  const now = useSyncExternalStore(
    voice.subscribe,
    () => (voice.getSnapshot().reading === turn.id ? "reading" : voice.getSnapshot().mute === turn.id ? "mute" : "quiet"),
    () => "quiet",
  );
  if (!there || turn.status === "running" || !aloud(turn)) return null;
  const reading = now === "reading";
  const Icon = reading ? Square : Volume2;
  return (
    <>
      <button
        type="button"
        aria-label={reading ? "Stop reading" : "Listen to this reply"}
        title={reading ? "Stop reading" : "Listen to this reply"}
        onClick={() => (reading ? voice.silence() : voice.read(turn.id, aloud(turn)))}
        className="-ml-2 grid size-11 shrink-0 place-items-center rounded-full text-faint transition-colors hover:bg-raised hover:text-ink"
      >
        <Icon aria-hidden className={reading ? "size-3.5 fill-citrus text-citrus" : "size-[18px]"} />
      </button>
      <span role="status" className="text-small text-saffron">
        {now === "mute" && "Your device has no voice for this."}
      </span>
    </>
  );
}
