"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

/** A clock that ticks: a held price has to run out on screen too. `start` is the server's idea of now. */
export function useNow(start: number, every = 1000): number {
  const [now, setNow] = useState(start);
  useEffect(() => {
    const opened = performance.now();
    const timer = setInterval(() => setNow(start + performance.now() - opened), every);
    return () => clearInterval(timer);
  }, [start, every]);
  return now;
}

const wide = "(min-width: 1024px)";
/** Whether the order stands beside the chat. False on the server, where the sheet is closed anyway. */
export const useBeside = () =>
  useSyncExternalStore(
    (changed) => {
      const query = window.matchMedia(wide);
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => window.matchMedia(wide).matches,
    () => false,
  );

const NEAR = 96;

/**
 * Keeps the newest exchange in view: its start if it is taller than the screen, its end otherwise. As soon as the
 * person scrolls away to read, it stops, and says so when something new has come. `below`: lines about an order that came
 * after it. They are followed too, but are no news from Genie.
 */
export function useFollow(turnId: string | undefined, progress: string, below = 0) {
  const box = useRef<HTMLDivElement>(null);
  const newest = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const seenTurn = useRef<string | undefined>(undefined);
  const [unseen, setUnseen] = useState(false);

  const goal = () => {
    const [b, n] = [box.current, newest.current];
    return b && n ? Math.min(b.scrollHeight - b.clientHeight, n.offsetTop - 24) : 0;
  };
  const jump = useCallback(() => {
    if (box.current) box.current.scrollTop = goal();
    following.current = true;
    setUnseen(false);
  }, []);

  useLayoutEffect(() => {
    // A new exchange is one the person just started, so it is always shown.
    if (seenTurn.current !== turnId || following.current) jump();
    else setUnseen(true);
    seenTurn.current = turnId;
  }, [turnId, progress, jump]);

  useLayoutEffect(() => {
    if (following.current) jump();
  }, [below, jump]);

  // The keyboard opens, or the order panel does: what was in view stays in view.
  useEffect(() => {
    if (!box.current) return;
    const watcher = new ResizeObserver(() => following.current && jump());
    watcher.observe(box.current);
    return () => watcher.disconnect();
  }, [jump]);

  const onScroll = useCallback(() => {
    if (!box.current) return;
    const near = box.current.scrollTop > goal() - NEAR;
    following.current = near;
    if (near) setUnseen(false);
  }, []);

  return { box, newest, onScroll, unseen, jump };
}

/** When the button that was pressed disappears with its question, focus goes on to the exchange it started. */
export function useKeepFocus(turnId: string | undefined, newest: React.RefObject<HTMLDivElement | null>) {
  const before = useRef(turnId);
  useEffect(() => {
    if (before.current === turnId) return;
    before.current = turnId;
    if (document.activeElement === document.body || !document.activeElement) {
      newest.current?.querySelector("article")?.focus({ preventScroll: true });
    }
  }, [turnId, newest]);
}
