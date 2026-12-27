"use client";

import { usePathname } from "next/navigation";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";

import { SwitchCart } from "@/components/cart/switch-cart";
import { ChatActionsProvider, type ChatActions } from "@/components/chat/actions";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Toast } from "@/components/ui/toast";
import { Workspace } from "@/components/workspace/workspace";
import type { ConversationSummary, Me } from "@/lib/contracts/rest";
import type { First } from "@/lib/live/first";
import { withOutgoing } from "@/lib/live/chat-link";
import { bringBack, draftKey, dropOthers } from "@/lib/live/draft";
import { hereAt, listed } from "@/lib/live/places";
import { LiveStore, type Browser } from "@/lib/live/store";
import { firstToTell, forgetTold } from "@/lib/live/told";
import { fromOrder, isWhole } from "@/lib/orders";
import { forgetHabits, voice } from "@/lib/voice/voice";

/** To the other tabs. One for this page: a second one would bring its own messages back to it. */
let others: BroadcastChannel | null = null;

/** The app for one signed-in person. All it does is hand the store's state to the workspace, and the clicks back. */
export function LiveApp({ me, cities, start, first }: { me: Me; cities: string[]; start: number; first: Partial<First> }) {
  // Pages change through the history API, which Next.js follows: nothing is loaded again and a running reply goes on.
  const path = usePathname();
  const [store] = useState(() => new LiveStore(me, browser(path, me.id), first));
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
  const link = useSyncExternalStore(store.link.subscribe, store.link.getSnapshot, store.link.getSnapshot);
  const [now, setNow] = useState(start);
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);

  useEffect(() => {
    dropOthers(sessionStorage, me.id);
    store.start();
    // Nobody expects a microphone to stay open behind another tab.
    const seen = () => (document.visibilityState === "visible" ? store.wake() : voice.settle());
    const lost = () => store.lost();
    // A page kept by the browser from before a log-out must not come back to life.
    const shown = (e: PageTransitionEvent) => e.persisted && window.location.reload();
    others = new BroadcastChannel("twiggy");
    others.onmessage = store.wake;
    document.addEventListener("visibilitychange", seen);
    window.addEventListener("online", store.wake);
    window.addEventListener("offline", lost);
    window.addEventListener("pageshow", shown);
    window.addEventListener("pagehide", voice.stop);
    window.addEventListener("pagehide", store.keepUnsent);
    if (!navigator.onLine) lost();
    return () => {
      store.stop();
      others?.close();
      others = null;
      document.removeEventListener("visibilitychange", seen);
      window.removeEventListener("online", store.wake);
      window.removeEventListener("offline", lost);
      window.removeEventListener("pageshow", shown);
      window.removeEventListener("pagehide", voice.stop);
      window.removeEventListener("pagehide", store.keepUnsent);
    };
  }, [store, me.id]);

  useEffect(() => store.visit(path), [store, path]);
  useEffect(() => voice.leave, [path]);

  // Every tick draws the whole page again. Seconds matter only while a price is held.
  const timed = link.chat.pending !== null && !link.chat.pending.void;
  useEffect(() => {
    const tick = () => {
      setNow(store.now());
      store.tick();
    };
    const [soon, timer] = [setTimeout(tick), setInterval(tick, timed ? 1000 : 30_000)];
    return () => {
      clearTimeout(soon);
      clearInterval(timer);
    };
  }, [store, timed]);

  const actions = useMemo<ChatActions>(
    () => ({
      send: (text, inReplyTo) => {
        voice.silence();
        return store.send(text, inReplyTo);
      },
      startWith: (text) => {
        if (window.location.pathname !== "/") window.history.pushState(null, "", "/");
        voice.leave();
        store.visit("/"); // now, not when Next.js has followed: the message belongs to a new conversation
        void store.send(text);
      },
      setQuantity: store.setQuantity,
      addDish: (dish, quantity) => void store.addDish(dish, quantity),
      cancelOrder: (id) => void store.cancelOrder(id),
      go: (to) => {
        const open = store.link.getSnapshot().id;
        const goal =
          to === "new" ? "/" : to === "chat" ? (open ? `/c/${open}` : "/") : typeof to === "string" ? `/${to}` : "order" in to ? `/orders/${to.order}` : `/c/${to.conversation}`;
        if (goal !== window.location.pathname) window.history.pushState(null, "", goal);
      },
    }),
    [store],
  );

  const here = hereAt(path);
  const { chat: known, outgoing, problem } = link;
  const loaded = store.chat();
  const chat = useMemo(() => withOutgoing(loaded === known ? known : loaded, outgoing), [loaded, known, outgoing]);
  const said = known.turns[0]?.userText ?? outgoing?.text;
  const id = here?.talk ?? link.id;
  const wanted = typeof here?.where === "object" ? here.where.order : null;
  const order = state.orders?.find((o) => o.order_id === wanted);

  return (
    <ChatActionsProvider value={actions}>
      <Workspace
        sidebar={{
          me: state.me,
          now,
          conversations: listed(state.conversations, link.id && said ? { id: link.id, text: said, now } : null),
          onLogOut: () => void store.logOut(),
          onDelete: setDeleting,
        }}
        conversationId={id}
        where={here?.where ?? "chat"}
        chat={chat}
        quick={state.quick}
        rated={state.rated}
        forYou={state.forYou}
        rightNow={state.rightNow}
        cuisines={state.cuisines}
        onRetryRows={store.retryRows}
        orders={state.orders}
        onMoreOrders={state.cursor ? () => void store.moreOrders() : undefined}
        order={order && isWhole(order) ? fromOrder(order) : wanted && state.missingOrder === wanted ? "missing" : null}
        restrictions={state.restrictions}
        link={outgoing && link.link === "catching-up" ? "sending" : link.link}
        history={problem === "gone" ? "missing" : problem === "outdated" ? "outdated" : state.ready ? undefined : link.kept ? "checking" : "loading"}
        saving={state.saving}
        wanted={state.wanted}
        adding={state.adding}
        quietCart={state.quietCart}
        onShowCart={store.showPanel}
        draftKey={draftKey(me.id)}
        addresses={{ cities, add: store.addAddress, choose: store.chooseAddress, remove: store.removeAddress }}
        onDropLimit={(limit) => void store.dropLimit(limit)}
        onSave={(patch) => void store.save(patch)}
        onRelease={(what) => void store.release(what)}
      />
      {state.swap && (
        <SwitchCart
          dish={state.swap.dish.name}
          reason={`One order comes from one restaurant, and your cart is from ${state.swap.from ?? "another one"}.`}
          onClose={store.closeSwap}
          onConfirm={() => void store.confirmSwap()}
        />
      )}
      {deleting && (
        <Dialog open onClose={() => setDeleting(null)} title="Delete this conversation?">
          <p className="mt-2 text-soft [overflow-wrap:anywhere]">“{deleting.title}” is removed for good. Your orders, your cart and what you told Genie to avoid stay.</p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Button size="lg" className="flex-1" onClick={() => setDeleting(null)}>
              Keep it
            </Button>
            <Button
              variant="danger"
              size="lg"
              className="flex-1"
              onClick={() => {
                void store.deleteConversation(deleting.id);
                setDeleting(null);
              }}
            >
              Delete
            </Button>
          </div>
        </Dialog>
      )}
      <Toast
        text={state.toast ?? state.news?.text ?? null}
        quiet={!state.toast && state.news?.shown}
        action={state.toast || !state.news ? undefined : { label: "View order", onPress: () => actions.go({ order: state.news!.order }) }}
        onDone={store.said}
      />
    </ChatActionsProvider>
  );
}

/** On the server, where the first drawing happens, only the path is known. */
const browser = (path: string, account: string): Browser => ({
  path: () => (typeof window === "undefined" ? path : window.location.pathname),
  push: (to) => window.history.pushState(null, "", to),
  leave: (url) => window.location.assign(url),
  online: () => navigator.onLine,
  visible: () => document.visibilityState === "visible",
  tell: () => others?.postMessage("changed"),
  draft: (text) => {
    if (text !== null) return bringBack(sessionStorage, draftKey(account), text);
    voice.leave(); // before the draft goes, or its last words would come back
    sessionStorage.removeItem(draftKey(account));
    forgetTold(localStorage);
    forgetHabits(localStorage);
  },
  firstToTell: (order, status) => firstToTell(localStorage, account, order, status, navigator.locks),
});
