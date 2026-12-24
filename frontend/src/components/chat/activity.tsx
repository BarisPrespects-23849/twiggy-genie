"use client";

import { Check, ChevronDown, CircleHelp, CirclePause, ShieldCheck, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useState } from "react";

import { Mark } from "@/components/brand/logo";
import { cn } from "@/lib/cn";
import { meaning, noteText, noteTone, safetyNotes, toldInReply } from "@/lib/chat/notes";
import type { ToolStep, TraceStep, Turn } from "@/lib/chat/reducer";

const DID: Record<string, string> = {
  get_profile: "read your profile",
  search_restaurants: "searched restaurants",
  get_menu: "read the menu",
  add_to_cart: "added to your cart",
  update_cart_item: "changed your cart",
  replace_cart_item: "swapped a dish",
  clear_cart: "emptied your cart",
  set_cart_limits: "set your limits",
  view_cart: "checked your cart",
  preview_order: "priced the order",
  place_order: "placed the order",
  track_order: "checked your order",
  cancel_order: "cancelled the order",
};

const STATUS = {
  running: { icon: null, look: "text-citrus", label: "Running" },
  ok: { icon: Check, look: "text-leaf", label: "Done" },
  failed: { icon: X, look: "text-chilli", label: "Failed" },
  uncertain: { icon: CircleHelp, look: "text-saffron", label: "No answer yet" },
  paused: { icon: CirclePause, look: "text-saffron", label: "Waiting for your approval" },
} as const;

/** The server refusing to place an order, or to empty the cart, until the person agrees is the design working, not a failure. */
const paused = (t: ToolStep) => t.status === "failed" && (t.code === "CART_HAS_OTHER_RESTAURANT" || (t.code?.endsWith("_CONFIRMATION_REQUIRED") ?? false));

/** Only what really happened: a call that failed or waits is never told as done. */
function sentence(tools: ToolStep[]): string {
  const ok = tools.filter((t) => t.status === "ok").map((t) => DID[t.tool] ?? t.tool.replaceAll("_", " "));
  if (tools.some(paused)) ok.push("stopped for your approval");
  const did = [...new Set(ok)].join(", ") || "tried";
  return did.charAt(0).toUpperCase() + did.slice(1);
}

function Step({ step }: { step: TraceStep }) {
  if (step.kind !== "tool") return <li className="py-1.5 pl-8 text-small text-soft">{noteText(step)}</li>;
  const { icon: Icon, look, label } = STATUS[paused(step) ? "paused" : step.status];
  return (
    <li className="flex items-start gap-3 py-1.5 text-small">
      <span role="img" aria-label={label} className={cn("mt-0.5 grid size-5 shrink-0 place-items-center", look)}>
        {Icon ? <Icon aria-hidden className="size-[18px]" /> : <span className="size-2 rounded-full bg-citrus" />}
      </span>
      <span className="min-w-0 flex-1">
        {step.label} <span className="text-caption break-words text-faint">{step.tool}</span>
        {step.code && <span className="block text-caption break-words text-saffron">{step.code}</span>}
      </span>
      {step.ms !== null && step.ms >= 1000 && <span className="figures text-caption text-faint">{(step.ms / 1000).toFixed(1)} s</span>}
    </li>
  );
}

/** True once nothing new has come for a while. Every event of the turn starts the wait again. */
function useQuiet(progress: string, ms: number): boolean {
  const [quietAt, setQuietAt] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setQuietAt(progress), ms);
    return () => clearTimeout(timer);
  }, [progress, ms]);
  return quietAt === progress;
}

/** Something is always said while a turn runs: the step, or that Genie is thinking. */
function Working({ turn }: { turn: Turn }) {
  const step = turn.trace.findLast((s): s is ToolStep => s.kind === "tool" && s.status === "running");
  // The server is asked to place the order after every yes, also when it will first want another approval.
  const doing = step?.tool === "place_order" ? "Checking your yes" : step?.label.replace(/\.$/, "");
  const quiet = useQuiet(`${turn.trace.length}/${turn.blocks.length}/${turn.waiting}`, 12_000);
  return (
    <p className="flex min-h-11 items-center gap-3">
      <Mark lit className="size-8 shrink-0" />
      <span className="font-[560]">
        {doing ?? (turn.trace.length ? "Thinking it through" : "Reading your message")}
        {(quiet || turn.waiting) && <span className="font-[430] text-soft">, this can take a minute</span>}
      </span>
    </p>
  );
}

/**
 * What Genie did, in one line that opens. A protection that was switched on stands outside the fold; what stopped
 * something is in the reply. Only the newest exchange carries Genie's mark, so it moves down with the conversation.
 */
export function Activity({ turn, latest = true, more = [] }: { turn: Turn; latest?: boolean; more?: { title: string; text: string }[] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const tools = turn.trace.filter((s): s is ToolStep => s.kind === "tool");
  const foldable = turn.trace.filter((s) => s.kind !== "safety");
  const failed = tools.filter((t) => (t.status === "failed" || t.status === "uncertain") && !paused(t)).length;
  const running = turn.status === "running";
  const notes = safetyNotes(turn).filter((n) => noteTone(n) !== "attention" && n !== meaning(turn) && !toldInReply(n, turn));

  const told = notes.map((note, i) => (
    <p key={i} className={cn("flex items-start gap-2 text-small", noteTone(note) === "protected" ? "text-leaf" : "text-soft")}>
      {noteTone(note) === "protected" && <ShieldCheck aria-hidden className="mt-0.5 size-[18px] shrink-0" />}
      {noteText(note)}
    </p>
  ));

  return (
    <div>
      {running && <Working turn={turn} />}
      {running && told}
      {!running && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
          <div className="flex min-w-0 items-center gap-3">
            {latest && <Mark className="size-8 shrink-0" />}
            {foldable.length === 0 && latest && <span className="text-small text-faint">Genie</span>}
            {foldable.length > 0 && (
              <button
                type="button"
                aria-expanded={open}
                aria-controls={id}
                onClick={() => setOpen(!open)}
                className="-ml-1 flex min-h-11 min-w-0 items-center gap-1.5 rounded-chip px-1 text-left text-small text-faint hover:text-ink"
              >
                <span className="min-w-0">
                  {/* Further up the replies already say what was done. */}
                  {!tools.length ? "Notes on this reply" : latest ? sentence(tools) : tools.length === 1 ? "1 step" : `${tools.length} steps`}
                  {failed > 0 && <span className="text-saffron"> ({failed} did not work)</span>}
                </span>
                <ChevronDown aria-hidden className={cn("size-[18px] shrink-0 transition-transform duration-200", open && "rotate-180")} />
              </button>
            )}
          </div>
          {told}
        </div>
      )}
      <AnimatePresence initial={false}>
        {open && !running && (
          <motion.div
            id={id}
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.22, ease: [0.22, 0.8, 0.3, 1] }}
            className="overflow-hidden"
          >
            <div className="mt-1 mb-2 rounded-card bg-panel px-4 py-3">
              <ol>
                {foldable.map((step, i) => (
                  <Step key={i} step={step} />
                ))}
              </ol>
              {more.map(({ title, text }, i) => (
                <div key={i} className="mt-3 max-w-[68ch] text-small text-soft">
                  <p className="font-[620] text-ink">{title}</p>
                  <p>{text}</p>
                </div>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
