"use client";

import { ArrowRight, Plus, ShoppingBag } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import type { Wanted } from "@/components/cart/cart";
import { useChatActions } from "@/components/chat/actions";
import { Composer, type Returned } from "@/components/chat/composer";
import { Facts, Welcome, type RowDishes } from "@/components/discovery/welcome";
import { OrderPage } from "@/components/order/order-page";
import { OpeningPanel, OrderPanel, OrderSheet } from "@/components/order/order-panel";
import { useOrder } from "@/components/order/use-order";
import { Orders } from "@/components/pages/orders";
import { Preferences } from "@/components/pages/preferences";
import { Loading, Missing } from "@/components/pages/states";
import type { AddressActions } from "@/components/profile/addresses";
import { AppShell } from "@/components/shell/app-shell";
import type { SidebarProps } from "@/components/shell/sidebar";
import { arrival, type Sight } from "@/lib/chat/arrival";
import { step, type Decision } from "@/lib/chat/decision";
import { announcement } from "@/lib/chat/notes";
import type { ChatState } from "@/lib/chat/reducer";
import { cn } from "@/lib/cn";
import type { ChatRestrictions, ForYou, Limit, ProfilePatch, RightNow } from "@/lib/contracts/rest";
import { clock, items, rupees } from "@/lib/format";
import { bringBack } from "@/lib/live/draft";
import { STEP } from "@/lib/order-words";
import { isLatestThere, isOver, type ListedOrder, type OrderView } from "@/lib/orders";

import { Conversation } from "./conversation";
import { useBeside } from "./hooks";
import { LinkStatus, type Link } from "./link-status";

/** What fills the main column. */
export type Where = "chat" | "orders" | "preferences" | { order: string };

export interface WorkspaceProps {
  sidebar: Omit<SidebarProps, "active">;
  conversationId: string | null;
  where: Where;
  chat: ChatState;
  /** Two rows of the welcome page. */
  quick: RowDishes;
  rated: RowDishes;
  /** The kinds of food that can be had at this address. Null: not known yet. */
  cuisines?: string[] | null | "failed";
  onRetryRows?: () => void;
  /** What the person's own orders support, for the welcome page. */
  forYou?: ForYou | null;
  /** For this hour and this weather. Null: not known yet. */
  rightNow?: RightNow | "none" | null;
  /** Null: not known yet. */
  orders: ListedOrder[] | null;
  onMoreOrders?: () => void;
  /** The order of `where`. Null while it is loading; "missing": there is no such order for this person. */
  order: OrderView | null | "missing";
  /** Under the timeline of that order. */
  orderNote?: ReactNode;
  restrictions: ChatRestrictions;
  link?: Link;
  /**
   * The history of the conversation is on its way. "checking": it is on screen as it was left, and nothing in it can be
   * pressed until the server has said what is new. "missing": there is none with this address.
   */
  history?: "loading" | "checking" | "missing" | "outdated";
  /** A change of the cart is on its way to the server. */
  saving?: boolean;
  wanted?: Wanted;
  /** The dish that is being added. */
  adding?: string | null;
  /** There is a cart that came by itself: it waits behind its button (LiveStore). */
  quietCart?: boolean;
  onShowCart?: () => void;
  draftKey?: string;
  addresses?: AddressActions;
  onDropLimit?: (limit: Limit) => void;
  onSave: (patch: ProfilePatch) => void;
  onRelease: (what: { allergen: string } | "diet") => void;
}

/** The order bar over the message box on small screens. It names the step it opens, never one that lies further. */
function barText(decision: Decision): string {
  if (decision.kind === "expired") return "Price ran out";
  if (!("promptId" in decision)) return "Genie is reading your answer";
  return decision.kind === "approve" ? "Approve the amount" : step(decision).of > 1 ? "Review your order" : "Review and place";
}

/** Shortcuts Genie understands, offered only where they make sense. */
function followUps(chat: ChatState, onItsWay: boolean): string[] {
  const last = chat.turns.at(-1);
  if (chat.phase === "idle" && onItsWay && chat.order && !last?.blocks.some((b) => b.kind === "order")) return ["Track my order"];
  const offered = last?.blocks.find((b) => b.kind === "options");
  if (chat.phase !== "choosing" || offered?.kind !== "options" || offered.data.alternative) return [];
  const spicy = offered.data.options.some((o) => (o.dish.spice ?? 0) > 1);
  return ["Something cheaper", ...(spicy ? ["Less spicy"] : []), "Something faster"];
}

/** New places get the focus, so that a keyboard or a screen reader starts there and not on a button that is gone. */
function useArrive(place: string) {
  const before = useRef(place);
  useEffect(() => {
    if (before.current === place) return;
    before.current = place;
    const main = document.getElementById("workspace");
    const typing = place === "new" && window.matchMedia("(hover: hover)").matches;
    const goal = typing ? [...(main?.querySelectorAll("textarea") ?? [])].find((t) => t.offsetParent) : main?.querySelector<HTMLElement>("h1");
    (goal ?? main)?.focus({ preventScroll: true });
  }, [place]);
}

/**
 * The whole product, drawn from its props and nothing else. It does not know where they come from: the live app will
 * feed it the event stream and the REST answers, the prototype feeds it recorded or invented ones.
 */
export function Workspace({
  sidebar,
  conversationId,
  where,
  chat,
  quick,
  rated,
  cuisines,
  onRetryRows,
  forYou,
  rightNow,
  orders,
  onMoreOrders,
  order,
  orderNote,
  restrictions,
  link = "live",
  history,
  saving = false,
  wanted = null,
  adding = null,
  quietCart = false,
  onShowCart,
  draftKey,
  addresses,
  onDropLimit,
  onSave,
  onRelease,
}: WorkspaceProps) {
  const { send, go } = useChatActions();
  const [sheet, setSheet] = useState(false);
  const [returned, setReturned] = useState<Returned | null>(null);
  /** The state of the panel when it was hidden. Anything new in it brings it back. */
  const [hidden, setHidden] = useState<string | null>(null);
  const beside = useBeside();
  const { now } = sidebar;
  const state = useOrder(chat, now);
  const { view, decision } = state;

  const turn = chat.turns.at(-1);
  const running = turn?.status === "running";
  const offline = link !== "live" || chat.gap || history === "checking";
  const inChat = where === "chat";
  const page = typeof where === "string" ? where : "order";
  const fresh = !turn && !history;
  useArrive(inChat && fresh ? "new" : `${page} ${conversationId}`);

  const bought = chat.bought?.orderId ?? null;
  const reading = history !== undefined;
  const sight = useRef<Sight>({ conversationId, order: bought, reading, running });
  useEffect(() => {
    const { seen, open } = arrival(sight.current, { conversationId, order: bought, reading, running });
    sight.current = seen;
    if (inChat && open) go({ order: open });
  }, [bought, conversationId, reading, running, inChat, go]);

  const shared = { chat, state, me: sidebar.me, now, offline, saving, wanted, onDropLimit };
  const total = view?.kind === "review" ? view.decision.order.summary.total : view?.cart.total;
  const count = (view?.kind === "review" ? view.decision.order.summary.items : (view?.cart.items ?? [])).reduce((n, i) => n + i.quantity, 0);
  const shown = inChat && view !== null && hidden !== state.key && !(quietCart && view.kind === "cart");
  // The panel opens with the press and not with the answer: a page that moves later is one that jumps.
  const opening = inChat && view === null && adding !== null;
  // A sheet belongs to the moment it was opened in. Without this the next cart would open it by itself.
  if (sheet && (!view || !inChat)) setSheet(false);
  const onTheWay = orders?.filter((o) => !isOver(o)) ?? [];
  const others = onTheWay.filter((o) => !(typeof where === "object" && where.order === o.order_id));
  const followed = others[0];
  const several = others.length > 1;
  const next = several ? others.map((o) => o.estimated_delivery_at).filter((at) => at !== null).sort()[0] : followed?.estimated_delivery_at;
  const shortcuts = running || history ? [] : followUps(chat, followed !== undefined);

  const composer = {
    onSend: async (text: string, under: string | null) => {
      setReturned(null);
      const sent = await send(text, under);
      if (!sent || sent.ok) return;
      setReturned({ text, under });
      if (draftKey) bringBack(sessionStorage, draftKey, text); // if the session ended, the text is there after the log-in
    },
    returned,
    draftKey,
    promptId: chat.promptId,
    disabled: running || offline || history !== undefined,
    placeholder:
      decision && "promptId" in decision
        ? "Or change something"
        : chat.phase === "choosing"
          ? "1, 2, 3 or something else"
          : "What do you want to eat?",
  };

  const bar = (
    <>
      {inChat && !fresh ? (
        <>
          <p className="min-w-0 flex-1 truncate font-[620] max-lg:px-1">{sidebar.conversations.find((c) => c.id === conversationId)?.title}</p>
          {/* What Genie leaves out stays in sight, so that a reply need not repeat it. */}
          <Facts me={sidebar.me} said={restrictions} only="diet" className="max-w-[45%] shrink-0 max-sm:hidden" />
        </>
      ) : (
        <div className={cn("flex min-w-0 flex-1", inChat && "lg:hidden")}>
          {/* All three need the whole width: an order on its way takes a part of it. */}
          <Facts me={sidebar.me} only="place" className={followed ? "lg:hidden" : "md:hidden"} />
          <Facts me={sidebar.me} said={restrictions} className={cn("-ml-2.5", followed ? "max-lg:hidden" : "max-md:hidden")} />
        </div>
      )}
      {followed && (
        <button
          type="button"
          onClick={() => go(several ? "orders" : { order: followed.order_id })}
          className="figures flex h-11 shrink-0 items-center gap-2.5 rounded-full bg-raised px-4 text-small hover:bg-lifted max-sm:gap-2 max-sm:px-3"
        >
          <span aria-hidden className="size-2.5 shrink-0 animate-breathe rounded-full bg-citrus" />
          {next && (
            <span aria-hidden className="sm:hidden">
              {several ? `${others.length} orders` : clock(next)}
            </span>
          )}
          <span className="max-sm:sr-only">
            {several ? `${others.length} orders` : STEP[followed.status]}
            {next && (
              <span className="text-soft">
                , {several && "first "}around {clock(next)}
              </span>
            )}
          </span>
        </button>
      )}
      {view && (!shown || !turn) && (
        <button
          type="button"
          onClick={() => {
            setHidden(null);
            onShowCart?.();
            if (!beside) setSheet(true);
            if (!inChat) go("chat");
          }}
          className={cn("figures flex h-11 shrink-0 items-center gap-2 rounded-full bg-raised px-4 text-small font-[620] hover:bg-lifted", inChat && (turn ? "max-lg:hidden" : cn("max-md:hidden", shown && "lg:hidden")))}
        >
          <ShoppingBag aria-hidden className="size-[18px]" />
          <span className="max-sm:sr-only">{view.kind === "review" ? "Your order" : "Cart"}</span>
          {rupees(total ?? 0)}
        </button>
      )}
      {(turn || !inChat) && (
        <button type="button" aria-label="New conversation" onClick={() => go("new")} className="grid size-11 shrink-0 place-items-center rounded-control text-soft hover:bg-raised hover:text-ink lg:hidden">
          <Plus aria-hidden className="size-5" />
        </button>
      )}
    </>
  );

  return (
    <AppShell
      sidebar={{ ...sidebar, active: typeof where === "string" && where !== "chat" ? where : typeof where === "object" ? "orders" : conversationId }}
      bar={bar}
      flush={inChat && fresh}
      panel={shown ? <OrderPanel {...shared} onClose={() => setHidden(state.key)} /> : opening ? <OpeningPanel /> : null}
    >
      {link === "offline" && !(inChat && turn) && (
        <div className={cn("mx-auto w-full max-w-[84rem] px-5 pt-3 md:px-8 wide:px-12", inChat && "max-md:hidden")}>
          <LinkStatus link={link} />
        </div>
      )}
      {where === "orders" && <Orders orders={orders} now={now} onMore={onMoreOrders} />}
      {where === "preferences" && (
        // A new key after saving: the form starts again from what the server has.
        <Preferences key={JSON.stringify(sidebar.me.profile)} me={sidebar.me} restrictions={restrictions} offline={offline} addresses={addresses} onSave={onSave} onRelease={onRelease} />
      )}
      {typeof where === "object" && order === null && <Loading what="your order" />}
      {typeof where === "object" && order === "missing" && <Missing title="No such order" text="It may belong to another account." action="All orders" onAction={() => go("orders")} />}
      {typeof where === "object" && order !== null && order !== "missing" && <OrderPage order={order} now={now} hasChat={chat.order?.order_id === order.id} offline={offline} note={orderNote} again={isLatestThere(orders ?? [], order.id)} />}
      {inChat && history === "loading" && <Loading what="this conversation" />}
      {inChat && history === "missing" && <Missing title="This conversation is gone" text="It was deleted, or it belongs to another account." action="Start a new one" onAction={() => go("new")} />}
      {inChat && history === "outdated" && <Missing title="Twiggy Genie was updated" text="This page is older than the server. Your conversation is kept." action="Load the new version" onAction={() => window.location.reload()} />}
      {inChat && turn && (!history || history === "checking") && <Conversation key={conversationId} chat={chat} />}
      {inChat && fresh && <Welcome me={sidebar.me} said={restrictions} cuisines={cuisines} now={now} quick={quick} rated={rated} forYou={forYou} rightNow={rightNow} onItsWay={onTheWay.length > 0} onRetry={onRetryRows} busy={saving || offline} adding={adding} composer={composer} />}

      <p className="sr-only" role="status">
        {inChat && announcement(turn)}
      </p>

      {inChat && (!history || history === "loading" || history === "checking") && (
        <div className={cn("shrink-0", fresh && "md:hidden")} style={{ paddingBottom: "var(--keyboard, 0px)" }}>
          <div className="pb-safe mx-auto w-full max-w-[56rem] px-4 pt-2 md:px-8 wide:max-w-[64rem] lg:pb-6 low:lg:pb-4 short:pt-1 short:pb-2">
            {shortcuts.length > 0 && (
              <ul aria-label="Quick replies" className="-mx-4 mb-3 low:mb-2 flex gap-2 overflow-x-auto px-4 [scrollbar-width:none] md:mx-0 md:px-0 short:hidden">
                {shortcuts.map((text) => (
                  <li key={text} className="shrink-0">
                    <button type="button" onClick={() => send(text, chat.promptId)} className="h-11 rounded-full bg-raised px-4 text-small text-soft hover:bg-lifted hover:text-ink">
                      {text}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <LinkStatus link={chat.gap ? "catching-up" : link} />
            {/* On a phone held sideways the order and the message box share a line. */}
            <div className="flex flex-col gap-2.5 short:flex-row short:items-end">
              {view && (
                <button
                  type="button"
                  onClick={() => setSheet(true)}
                  className={cn(
                    "figures flex h-14 items-center gap-3 rounded-card px-4 text-left lg:hidden short:order-last short:w-72 short:shrink-0",
                    decision && "promptId" in decision ? "bg-citrus text-citrus-ink" : "bg-lifted",
                  )}
                >
                  <span className="min-w-0 flex-1 leading-tight">
                    <span className="block truncate font-[660]">{view.kind === "cart" ? "View cart" : barText(view.decision)}</span>
                    <span className="block truncate text-caption">
                      {items(count)}, {rupees(total ?? 0)}
                    </span>
                  </span>
                  <ArrowRight aria-hidden className="size-5 shrink-0" />
                </button>
              )}
              <Composer {...composer} />
            </div>
          </div>
        </div>
      )}

      <OrderSheet {...shared} open={sheet && inChat && !beside} onOpenChange={setSheet} />
    </AppShell>
  );
}
