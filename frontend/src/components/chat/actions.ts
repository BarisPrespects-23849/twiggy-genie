"use client";

import { createContext, useContext } from "react";

import type { Sent } from "@/lib/live/chat-link";

/** The places in the app. A conversation or an order is opened by its id. */
export type Place = "chat" | "orders" | "preferences" | "new" | { conversation: string } | { order: string };

/** Everything the screen can ask for. The live app and the prototype each provide their own. */
export interface ChatActions {
  /**
   * Sends a message. `inReplyTo` is the id of the question the person saw and answered; the server refuses a yes
   * without the right one.
   */
  send: (text: string, inReplyTo?: string | null) => void | Promise<Sent>;
  /** Says it in a conversation of its own. */
  startWith: (text: string) => void;
  setQuantity: (dishId: string, quantity: number) => void;
  /** `replace`: start a new cart, after the person agreed to lose the old one. */
  addDish: (dish: { dish_id: string; name: string }, quantity?: number, replace?: boolean) => void;
  cancelOrder: (orderId: string) => void;
  go: (to: Place) => void;
}

const Context = createContext<ChatActions | null>(null);
export const ChatActionsProvider = Context.Provider;

export function useChatActions(): ChatActions {
  const actions = useContext(Context);
  if (!actions) throw new Error("ChatActionsProvider is missing");
  return actions;
}
