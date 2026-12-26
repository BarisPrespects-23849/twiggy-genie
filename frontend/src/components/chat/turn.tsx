"use client";

import { memo, useState } from "react";

import { OrderCard, orderLine } from "@/components/order/order-card";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { cn } from "@/lib/cn";
import { answers as answerWords, cutShort, findings, meaning, noteText, noteTone, safetyNotes, unread } from "@/lib/chat/notes";
import type { Block, Turn } from "@/lib/chat/reducer";
import { condense } from "@/lib/chat/reply";
import type { DishCard, OrderTimeline } from "@/lib/contracts/chat";

import { useChatActions } from "./actions";
import { Activity } from "./activity";
import { OptionSkeleton } from "./option-cards";
import { Menu, Options, RestaurantNotes, Restaurants } from "./results";

export interface TurnContext {
  dishes: Record<string, DishCard>;
  promptId: string | null;
  /** Genie waits for a plain yes or no to the question it asked. */
  yesOrNo: boolean;
  cart: { id: string | null; name: string | null } | null;
  /** The order this conversation follows, as it is now. */
  order: OrderTimeline | null;
  /** The exchange that already told about text removed from a restaurant's description, by restaurant. */
  notedIn: Record<string, string>;
}

/** "yes", "2": it means something only under the question it answered. */
const isAnswer = (turn: Turn) => turn.inReplyTo !== null && (turn.userText?.length ?? 0) <= 12;

/** What the person said. A short answer means something only with its question, so what it meant stands below it. */
function Said({ turn }: { turn: Turn }) {
  if (!turn.userText) return null;
  const meant = meaning(turn);
  // A bare number says nothing further up in the history. Everything else stays as the person wrote it.
  const dish = meant?.check === "user_selection" && /^\W*\d+\W*$/.test(turn.userText) ? meant.details.dish : null;
  return (
    <div className="flex justify-end">
      <div className="max-w-[min(36rem,86%)] rounded-[22px] rounded-br-[6px] bg-raised px-5 py-3">
        <h2 className="[overflow-wrap:anywhere] whitespace-pre-wrap">
          <span className="sr-only">You: </span>
          {typeof dish === "string" ? dish : turn.userText}
        </h2>
        {meant && <p className="text-small text-soft">{typeof dish === "string" ? `You replied ${turn.userText}` : noteText(meant)}</p>}
      </div>
    </div>
  );
}

/**
 * Genie's words. If something was stopped for safety or failed, the reason, the reply and the way on share one box: one
 * message, said once. That a dish cannot be had is an ordinary answer and looks like one.
 */
function Reply({ turn, texts, latest, context }: { turn: Turn; texts: string[]; latest: boolean; context: TurnContext }) {
  const { send } = useChatActions();
  const warnings = safetyNotes(turn).filter((n) => noteTone(n) === "attention");
  const error = turn.blocks.find((b) => b.kind === "error");
  const question = turn.blocks.find((b) => b.kind === "question");
  const asks = question?.kind === "question" && latest && context.yesOrNo && question.promptId === context.promptId ? question : null;
  const { open } = findings(turn);

  const words = [...open, ...texts].map((text, i) => (
    <p key={i} className="max-w-[68ch] text-body whitespace-pre-wrap">
      {text}
    </p>
  ));
  const answers = asks && (
    <div className="mt-4 flex gap-2.5">
      <Button variant="outline" onClick={() => send("no", asks.promptId)}>
        {answerWords(asks.topic).no}
      </Button>
      <Button onClick={() => send("yes", asks.promptId)}>
        {answerWords(asks.topic).yes}
      </Button>
    </div>
  );
  const unsafe = question?.kind === "question" && question.topic === "unknown_allergy";
  if (!warnings.length && !error && !unsafe) {
    return (
      <div className="space-y-3">
        {words}
        {answers}
        {latest && turn.userText && unread(turn) && <Resend text={turn.userText} />}
      </div>
    );
  }

  const title = [...warnings.map(noteText), ...(error?.kind === "error" ? [error.message] : [])].join(" ");
  return (
    <Notice tone={error ? "blocked" : "attention"} title={title || undefined} className="max-w-[46rem]">
      {words.length > 0 && <div className="space-y-2 not-first:mt-1">{words}</div>}
      {answers}
      {error?.kind === "error" && error.recoverable && latest && turn.userText && <Resend text={turn.userText} />}
    </Notice>
  );
}

/** A new message, not the old answer: whatever it replied to is no longer open. */
function Resend({ text, label = "Send it again" }: { text: string; label?: string }) {
  const { send } = useChatActions();
  return (
    <Button variant="outline" className="mt-3 flex" onClick={() => send(text)}>
      {label}
    </Button>
  );
}

function BlockView({ block, turn, latest, picked, context }: { block: Block; turn: Turn; latest: boolean; picked: string[]; context: TurnContext }) {
  const open = (promptId: string | null) => latest && promptId !== null && promptId === context.promptId;
  switch (block.kind) {
    case "options":
      return <Options data={block.data} known={context.dishes} cart={context.cart} live={open(block.data.prompt_id)} picked={picked} />;
    // Dishes are drawn once: as options, in the order or in Genie's own question if those exist.
    case "restaurants": {
      // Only when the turn is through.
      const elsewhere = turn.blocks.some((b) => b.kind === "options" || b.kind === "checkout");
      return turn.status === "completed" && !elsewhere ? <Restaurants data={block.data} /> : null;
    }
    case "menu":
      // Genie also reads a menu to check a dish it then asks about or orders. The question has its own button for it.
      return turn.blocks.some((b) => b.kind === "checkout" || (b.kind === "question" && b.topic === "partial_order")) ? null : <Menu data={block.data} />;
    case "order":
      // The card stands where it is current, with the state the order has now; further up, one line keeps the history.
      return latest ? <OrderCard order={context.order?.order_id === block.data.order_id ? context.order : block.data} /> : <p className="text-small text-faint">{orderLine(block.data)}</p>;
    case "checkout": // in the order panel
    case "text": // these three are in the Reply above the cards
    case "question":
    case "error":
      return null;
  }
}

export const TurnView = memo(function TurnView({
  turn,
  latest,
  picked,
  context,
}: {
  turn: Turn;
  latest: boolean;
  /** Dishes the next message put into the cart: which of these options was taken. */
  picked: string[];
  context: TurnContext;
}) {
  // What the cards repeat word for word is left out here and stands in full in the fold; nothing else ever is.
  const texts = turn.blocks.flatMap((b) => (b.kind === "text" ? [{ whole: b.text, ...condense(b.text, turn.blocks, !latest) }] : []));
  const [live] = useState(turn.status === "running"); // its reply arrives while the person watches
  const stopped = cutShort(turn);
  const placing = turn.trace.some((s) => s.kind === "tool" && s.tool === "place_order");
  const searching = turn.status === "running" && turn.trace.some((s) => s.kind === "tool" && s.tool === "search_restaurants") && !turn.blocks.some((b) => b.kind === "options" || b.kind === "text");
  const seen = turn.blocks.flatMap((b) => (b.kind === "restaurants" ? b.data.restaurants : b.kind === "menu" ? [b.data.restaurant] : []));
  const notes = seen.filter((r) => r.note && (context.notedIn[r.restaurant_id] ?? turn.id) === turn.id);
  const activity = (
    <Activity
      turn={turn}
      latest={latest}
      more={[
        ...findings(turn).overtaken.map((text) => ({ title: "An earlier search", text })),
        ...texts.filter((t) => t.shortened).map((t) => ({ title: "Genie's full reply", text: t.whole })),
        ...notes.map((r) => ({ title: `Note on ${r.name}`, text: r.note! })),
      ]}
    />
  );
  return (
    // Focus comes here when the button that was pressed has gone.
    <article tabIndex={-1} aria-busy={turn.status === "running"} className="outline-none">
      <Said turn={turn} />
      <div className={cn("mt-5 flex flex-col gap-3 short:mt-3 short:gap-2", live && latest && "[&>*]:animate-appear", !latest && "text-soft")}>
        {latest && activity}
        <Reply turn={turn} texts={texts.map((t) => t.text)} latest={latest} context={context} />
        {turn.blocks.some((b) => b.kind === "text" && b.source === "open-meteo") && (
          <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer" className="-my-3 flex h-11 items-center self-start text-small text-faint underline underline-offset-2 hover:text-ink">
            Weather data by Open-Meteo.com
          </a>
        )}
        {searching && <OptionSkeleton />}
        {turn.blocks.map((block, i) => (
          <BlockView key={i} block={block} turn={turn} latest={latest} picked={picked} context={context} />
        ))}
        <RestaurantNotes restaurants={notes} />
        {/* Further up, what was said comes first and how it was done last. */}
        {!latest && activity}
        {stopped && (
          <Notice tone="attention" title="This reply was cut off" className="max-w-[46rem]">
            {stopped}
            {latest && turn.userText && !isAnswer(turn) && !placing && <Resend text={turn.userText} />}
            {latest && placing && <Resend text="track my order" label="Track my order" />}
          </Notice>
        )}
      </div>
    </article>
  );
});
