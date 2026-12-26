"use client";

import { LayoutGrid, RotateCcw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { SwitchCart } from "@/components/cart/switch-cart";
import { ChatActionsProvider, type ChatActions } from "@/components/chat/actions";
import { MenuItem } from "@/components/shell/sidebar";
import { Toast } from "@/components/ui/toast";
import { Workspace, type Where } from "@/components/workspace/workspace";
import { DemoClock } from "@/fixtures/demo/clock";
import { demoBackend } from "@/fixtures/demo/past";
import { me } from "@/fixtures/person";
import { applyCart, applyEvent, applyOrder, emptyChat, foldEvents, syncCart, type ChatState } from "@/lib/chat/reducer";
import type { ChatEvent } from "@/lib/contracts/chat";
import { fromOrder, isOver } from "@/lib/orders";

/** How long each event keeps the next one waiting: about what the real backend takes, so the waiting states show. */
const PAUSE: Partial<Record<ChatEvent["type"], number>> = {
  "turn.started": 250,
  "agent.activity": 150,
  "tool.started": 420,
  "tool.completed": 90,
  "results.restaurants": 120,
  "order.placed": 250,
};
/** Until the kitchen starts there is time to cancel; after that it goes quickly. */
const SPEED = { waiting: 8, cooking: 40 };

const start = () => {
  const clock = new DemoClock(Date.now());
  return { clock, backend: demoBackend(me, clock.now) };
};

/**
 * The product with a sample backend in the browser. Everything on screen comes from the same reducer, contract and
 * components as the live app; only this file and src/fixtures are different.
 */
export function Demo({ onRestart }: { onRestart: () => void }) {
  const router = useRouter();
  const [{ clock, backend }] = useState(start);
  const [now, setNow] = useState(clock.now);
  const [chat, setChat] = useState<ChatState>(emptyChat);
  const [talk, setTalk] = useState<string | null>(null);
  const [where, setWhere] = useState<Where>("chat");
  const [toast, setToast] = useState<string | null>(null);
  const [swap, setSwap] = useState<{ dish: { dish_id: string; name: string }; quantity: number; reason: string } | null>(null);
  const playing = useRef(0); // the turn on its way; a higher number ends an older one
  const [busy, setBusy] = useState(false);

  const orders = backend.orders();
  const shown = typeof where === "object" ? orders.find((o) => o.order_id === where.order) : undefined;
  const active = shown && !isOver(shown) ? shown.status : null;

  useEffect(() => {
    clock.run(active === null ? 1 : active === "PLACED" || active === "ACCEPTED" ? SPEED.waiting : SPEED.cooking);
    const timer = setInterval(() => setNow(clock.now()), active ? 250 : 1000);
    return () => clearInterval(timer);
  }, [clock, active]);

  // The order this conversation follows moves on, as the live app learns by asking again at `next_update_at`.
  const followed = chat.order && orders.find((o) => o.order_id === chat.order!.order_id);
  if (followed && followed.status !== chat.order!.status && !busy) {
    const latest = backend.timeline(followed.order_id, "track");
    if (latest) setChat(applyOrder(chat, latest));
  }

  const play = useCallback(async (events: ChatEvent[]) => {
    const mine = ++playing.current;
    setBusy(true);
    for (const event of events) {
      if (playing.current !== mine) return;
      setChat((c) => applyEvent(c, event));
      // Together with the end of the turn: a message sent in between would be refused and lost.
      if (event === events.at(-1)) return setBusy(false);
      await new Promise((done) => setTimeout(done, PAUSE[event.type] ?? 40));
    }
  }, []);
  useEffect(() => () => void playing.current++, []);

  const actions = useMemo<ChatActions>(() => {
    const wait = () => setToast("Genie is still working on your last message. Try again in a moment.");
    const open = (id: string | null) => {
      playing.current++;
      setBusy(false);
      setTalk(id);
      setChat(syncCart(id ? foldEvents(backend.events(id)) : emptyChat, backend.cart()));
      setWhere("chat");
    };
    return {
      startWith: (text) => {
        if (busy) return wait();
        const { id, events } = backend.send(null, text, null);
        setTalk(id);
        setWhere("chat");
        void play(events);
      },
      send: (text, inReplyTo) => {
        if (busy) return wait();
        const { id, events } = backend.send(talk, text, inReplyTo ?? null);
        setTalk(id);
        setWhere("chat");
        void play(events);
      },
      setQuantity: (dishId, quantity) => {
        if (busy) return wait();
        const answer = backend.setQuantity(dishId, quantity);
        if (answer.ok) setChat((c) => applyCart(c, answer.cart));
        else setToast(answer.message);
      },
      addDish: (dish, quantity = 1, replace = false) => {
        if (busy) return wait();
        const answer = backend.addDish(dish.dish_id, quantity, replace);
        if (answer.ok) setChat((c) => applyCart(c, answer.cart));
        else if (answer.code === "DIFFERENT_RESTAURANT") setSwap({ dish, quantity, reason: answer.message });
        else setToast(answer.message);
      },
      cancelOrder: (id) => {
        if (!backend.cancelOrder(id)) return setToast("The kitchen has already started, so this order can no longer be cancelled.");
        const latest = backend.timeline(id, "cancel");
        if (latest) setChat((c) => applyOrder(c, latest));
        setNow(clock.now());
      },
      go: (to) => {
        if (to === "new") open(null);
        else if (typeof to === "object" && "conversation" in to) open(to.conversation);
        else setWhere(to);
      },
    };
  }, [backend, busy, clock, play, talk]);

  return (
    <ChatActionsProvider value={actions}>
      <Workspace
        sidebar={{
          me: backend.me,
          conversations: backend.conversations(),
          now,
          accountNote: "Sample data",
          accountMenu: (
            <>
              <MenuItem onSelect={onRestart}>
                <RotateCcw aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                Start the demo again
              </MenuItem>
              <MenuItem onSelect={() => router.push("/prototype/screens")}>
                <LayoutGrid aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                All prototype screens
              </MenuItem>
            </>
          ),
        }}
        conversationId={talk}
        where={where}
        chat={chat}
        quick={backend.search({ sort: "eta" }).slice(0, 4)}
        rated={backend.search({ sort: "rating", maxPrice: backend.me.profile.default_budget / 2 }).slice(0, 4)}
        orders={orders}
        order={shown ? fromOrder(shown) : null}
        orderNote={active && <p className="mt-3 text-small text-faint">In this demo, time runs faster while you watch an order.</p>}
        restrictions={backend.restrictions}
        onSave={(patch) => {
          backend.patchProfile(patch);
          setChat((c) => syncCart(c, backend.cart()));
          setToast("Preferences saved.");
        }}
        onRelease={(what) => {
          const allergen = what === "diet" ? "" : what.allergen; // the demo never learns a diet from a chat
          backend.release(allergen);
          setChat((c) => syncCart(c, backend.cart()));
          setToast(`Genie no longer avoids ${allergen.replaceAll("_", " ")}.`);
        }}
      />
      {swap && (
        <SwitchCart
          dish={swap.dish.name}
          reason={swap.reason}
          onClose={() => setSwap(null)}
          onConfirm={() => {
            actions.addDish(swap.dish, swap.quantity, true);
            setSwap(null);
          }}
        />
      )}
      <Toast text={toast} onDone={() => setToast(null)} />
    </ChatActionsProvider>
  );
}
