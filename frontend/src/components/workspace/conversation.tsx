"use client";

import { ArrowDown } from "lucide-react";
import { useMemo } from "react";

import { TurnView } from "@/components/chat/turn";
import { OrderUpdates } from "@/components/order/order-updates";
import { Button } from "@/components/ui/button";
import type { ChatState } from "@/lib/chat/reducer";
import { updates } from "@/lib/chat/updates";

import { useFollow, useKeepFocus } from "./hooks";

/** Where each note about a restaurant's removed text was first shown. */
function notedIn(chat: ChatState): Record<string, string> {
  const first: Record<string, string> = {};
  for (const turn of chat.turns) {
    for (const b of turn.blocks) {
      const all = b.kind === "restaurants" ? b.data.restaurants : b.kind === "menu" ? [b.data.restaurant] : [];
      for (const r of all) if (r.note) first[r.restaurant_id] ??= turn.id;
    }
  }
  return first;
}

const NONE: string[] = [];

export function Conversation({ chat }: { chat: ChatState }) {
  const last = chat.turns.at(-1);
  const lines = useMemo(() => updates(chat.turns, chat.order), [chat.turns, chat.order]);
  const { box, newest, onScroll, unseen, jump } = useFollow(last?.id, `${last?.blocks.length}/${last?.status}`, last ? lines[last.id]?.length : 0);
  useKeepFocus(last?.id, newest);

  const { dishes, promptId, phase, cart, order, turns } = chat;
  const context = useMemo(
    () => ({
      dishes,
      promptId,
      yesOrNo: phase === "awaiting_action",
      cart: cart?.items.length ? { id: cart.restaurant_id, name: cart.restaurant_name } : null,
      order,
      notedIn: notedIn({ turns } as ChatState),
    }),
    [dishes, promptId, phase, cart, order, turns],
  );

  return (
    <div className="relative min-h-0 flex-1">
      {/* Focusable so that the keyboard can scroll it. */}
      <div ref={box} onScroll={onScroll} tabIndex={0} role="region" aria-label="Conversation" className="scroll-quiet relative h-full overflow-y-auto -outline-offset-2">
        <div className="mx-auto w-full max-w-[56rem] wide:max-w-[64rem] px-4 pt-2 pb-8 md:px-8 lg:pt-4 short:pt-1 short:pb-4">
          <h1 tabIndex={-1} className="sr-only">Conversation with Genie</h1>
          <div className="space-y-10 short:space-y-6">
            {chat.turns.map((turn, i) => {
              const latest = i === chat.turns.length - 1;
              return (
                <div key={turn.id} ref={latest ? newest : undefined}>
                  <TurnView turn={turn} latest={latest} picked={chat.turns[i + 1]?.added ?? NONE} context={context} />
                  {lines[turn.id] && <OrderUpdates order={order!} lines={lines[turn.id]!} />}
                </div>
              );
            })}
          </div>
        </div>
      </div>
      {unseen && (
        <Button onClick={jump} className="absolute inset-x-0 bottom-3 mx-auto w-fit shadow-float">
          <ArrowDown aria-hidden className="size-[18px]" />
          New from Genie
        </Button>
      )}
    </div>
  );
}
