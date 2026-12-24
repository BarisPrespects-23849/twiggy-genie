"use client";

import { useState } from "react";

import type { Removed } from "@/components/cart/cart";
import { useChatActions } from "@/components/chat/actions";
import { decide, type Decision } from "@/lib/chat/decision";
import type { ChatState } from "@/lib/chat/reducer";
import type { CartLine, CartSnapshot } from "@/lib/contracts/chat";

/** What the order panel shows. One thing at a time: the order to answer, or the cart to change. */
export type PanelView = { kind: "review"; decision: Decision } | { kind: "cart"; cart: CartSnapshot; back: boolean };

export interface OrderState {
  view: PanelView | null;
  /** Changes whenever there is something new in the panel, so a panel that was closed opens again. */
  key: string | null;
  decision: Decision | null;
  removed: Removed | null;
  edit: () => void;
  back: () => void;
  setQuantity: (line: CartLine, quantity: number) => void;
  undo: () => void;
}

/** The panel on wide screens and the sheet on small ones share this, so they can never disagree. */
export function useOrder(chat: ChatState, now: number): OrderState {
  const actions = useChatActions();
  const decision = decide(chat, now);
  const [editing, setEditing] = useState<string | null>(null); // the order (its time) that was put aside
  const [gone, setGone] = useState<{ item: Removed; turns: number } | null>(null);

  const turns = chat.turns.length;
  // The next message ends the offer to undo, and so does the dish when it is back.
  const removed = gone && gone.turns === turns && !chat.cart?.items.some((i) => i.dish_id === gone.item.dish_id) ? gone.item : null;
  const cart = chat.cart && (chat.cart.items.length > 0 || removed) ? chat.cart : null;

  let view: PanelView | null = null;
  if (decision && editing !== decision.order.at) view = { kind: "review", decision };
  else if (cart) view = { kind: "cart", cart, back: decision !== null };

  return {
    view,
    key: view && (view.kind === "review" ? `${view.decision.kind}:${view.decision.order.at}:${chat.promptId}` : `cart:${view.cart.cart_version}`),
    decision,
    removed,
    edit: () => setEditing(decision?.order.at ?? null),
    back: () => setEditing(null),
    setQuantity: (line, quantity) => {
      setGone(quantity === 0 ? { item: line, turns } : null);
      actions.setQuantity(line.dish_id, quantity);
    },
    undo: () => {
      if (removed) actions.addDish(removed, removed.quantity);
    },
  };
}
