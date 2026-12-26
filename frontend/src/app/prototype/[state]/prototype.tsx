"use client";

import { LayoutGrid } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { ChatActionsProvider, type ChatActions } from "@/components/chat/actions";
import { MenuItem } from "@/components/shell/sidebar";
import { Toast } from "@/components/ui/toast";
import { useNow } from "@/components/workspace/hooks";
import { Workspace, type Where } from "@/components/workspace/workspace";
import { currentConversation, me, nearby, pastConversations } from "@/fixtures/person";
import { nowFor, screens, streams, turns, type Screen, type ScreenName } from "@/fixtures/screens";
import { applyCart, foldEvents, resume, type ChatState } from "@/lib/chat/reducer";
import type { CartLine } from "@/lib/contracts/chat";
import { fromTimeline } from "@/lib/orders";

const HERE = "This screen is a still. The interactive demo can do this.";

/** Local arithmetic so that the steppers can be felt. The real app shows only what the server returns. */
function withLines(chat: ChatState, change: (lines: CartLine[]) => CartLine[]): ChatState {
  if (!chat.cart) return chat;
  const items = change(chat.cart.items);
  const total = items.reduce((sum, i) => sum + i.line_total, 0);
  return applyCart(chat, { ...chat.cart, items, total, cart_version: chat.cart.cart_version + 1, ready_for_checkout: items.length > 0 });
}
const times = (line: CartLine, quantity: number): CartLine => ({ ...line, quantity, line_total: line.unit_price * quantity });

/** One recorded moment, drawn by the product's own components. */
export function Prototype({ name }: { name: ScreenName }) {
  const router = useRouter();
  const screen: Screen = screens[name];
  const [chat, setChat] = useState(() => foldEvents(screen.events));
  const [link, setLink] = useState(screen.link);
  const [where, setWhere] = useState<Where>(() => (screen.page ? { order: chat.order!.order_id } : "chat"));
  const [toast, setToast] = useState<string | null>(null);
  const [removed, setRemoved] = useState<Record<string, CartLine>>({});
  const now = useNow(nowFor(screen));

  // "Missed events": the rest arrives after a while, through the same reducer, as the live app will do it.
  useEffect(() => {
    if (link !== "catching-up") return;
    const timer = setTimeout(() => {
      setChat((c) => foldEvents(turns(streams.dinner, 4), resume(c)));
      setLink(undefined);
    }, 6000);
    return () => clearTimeout(timer);
  }, [link]);

  const actions = useMemo<ChatActions>(
    () => ({
      send: (text, inReplyTo) => {
        // For the browser tests: what the live app would post.
        document.documentElement.dataset.sent = JSON.stringify({ text, in_reply_to: inReplyTo ?? null });
        setToast(HERE);
      },
      startWith: () => setToast(HERE),
      setQuantity: (dishId, quantity) => {
        const line = chat.cart?.items.find((i) => i.dish_id === dishId);
        if (line && quantity === 0) setRemoved((r) => ({ ...r, [dishId]: line }));
        setChat((c) => withLines(c, (all) => all.map((i) => (i.dish_id === dishId ? times(i, quantity) : i)).filter((i) => i.quantity > 0)));
      },
      addDish: (dish, quantity = 1) => {
        const line = removed[dish.dish_id];
        if (line) setChat((c) => withLines(c, (all) => [...all, times(line, quantity)]));
        else setToast(HERE);
      },
      cancelOrder: () => setToast(HERE),
      go: (to) => {
        if (to === "new") router.push("/prototype/welcome");
        else if (typeof to === "object" && "conversation" in to) setToast(HERE);
        else setWhere(to);
      },
    }),
    [chat.cart, removed, router],
  );

  const first = chat.turns[0];
  const current = first && currentConversation(first.userText ?? "", first.at);
  return (
    <ChatActionsProvider value={actions}>
      <Workspace
        sidebar={{
          me,
          now,
          conversations: current ? [current, ...pastConversations] : pastConversations,
          accountNote: "Sample data",
          accountMenu: (
            <MenuItem onSelect={() => router.push("/prototype/screens")}>
              <LayoutGrid aria-hidden className="mt-0.5 size-[18px] shrink-0" />
              All prototype screens
            </MenuItem>
          ),
        }}
        conversationId={current?.id ?? null}
        where={where}
        chat={chat}
        quick={nearby}
        rated={[]}
        orders={[]}
        order={chat.order && fromTimeline(chat.order, chat.bought?.summary ?? null)}
        restrictions={{ allergens: [], diet: null }}
        link={link}
        onSave={() => setToast(HERE)}
        onRelease={() => setToast(HERE)}
      />
      <Toast text={toast} onDone={() => setToast(null)} />
    </ChatActionsProvider>
  );
}
