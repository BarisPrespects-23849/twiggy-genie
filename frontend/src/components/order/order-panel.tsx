"use client";

import { X } from "lucide-react";
import type { ReactNode } from "react";

import { CartBody, CartFooter, type Wanted } from "@/components/cart/cart";
import { Sheet } from "@/components/ui/sheet";
import type { ChatState } from "@/lib/chat/reducer";
import type { Limit, Me } from "@/lib/contracts/rest";

import { ReviewActions, ReviewBody, reviewTitle, Steps } from "./review";
import type { OrderState } from "./use-order";

interface Props {
  chat: ChatState;
  state: OrderState;
  me: Me;
  now: number;
  offline: boolean;
  /** A change of the cart is on its way to the server. */
  saving?: boolean;
  wanted?: Wanted;
  onDropLimit?: (limit: Limit) => void;
}

/** Cart, review and approvals are stages of one thing: same place, same frame, the button always at the bottom. */
function parts({ chat, state, me, now, offline, saving = false, wanted, onDropLimit }: Props): { title: string; from: string | null; steps: ReactNode; body: ReactNode; footer: ReactNode } | null {
  const { view } = state;
  if (view?.kind === "review") {
    return {
      title: reviewTitle(view.decision),
      from: view.decision.order.summary.restaurant_name,
      steps: <Steps decision={view.decision} />,
      body: <ReviewBody decision={view.decision} budget={me.profile.default_budget} />,
      footer: <ReviewActions decision={view.decision} now={now} offline={offline} saving={saving} onEdit={state.edit} />,
    };
  }
  if (view?.kind === "cart") {
    const running = chat.turns.at(-1)?.status === "running";
    const busy = offline || running || saving;
    return {
      title: "Your cart",
      from: view.cart.restaurant_name,
      steps: null,
      body: (
        <CartBody
          cart={view.cart}
          dishes={chat.dishes}
          me={me}
          removed={state.removed}
          busy={busy}
          wanted={wanted}
          onQuantity={state.setQuantity}
          onUndo={state.undo}
          onDropLimit={onDropLimit}
          withdrawn={state.decision || running ? null : (chat.pending?.void ?? null)}
        />
      ),
      footer: <CartFooter cart={view.cart} busy={busy} saving={saving} onBack={view.back ? state.back : undefined} />,
    };
  }
  return null;
}

/** Beside the conversation, from 1024 px. */
export function OrderPanel({ onClose, ...props }: Props & { onClose: () => void }) {
  const content = parts(props);
  if (!content) return null;
  const { title, from, steps, body, footer } = content;
  return (
    <div data-order className="flex h-full flex-col bg-panel">
      <header className="px-6 pt-4 pb-4 low:pt-3 low:pb-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="type-heading text-title">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Hide the order" className="-mr-3 grid size-11 shrink-0 place-items-center rounded-control text-soft hover:bg-raised hover:text-ink">
            <X aria-hidden className="size-5" />
          </button>
        </div>
        <div className="flex items-center justify-between gap-4">
          <p className="truncate text-small text-soft">{from}</p>
          {steps}
        </div>
      </header>
      <div className="scroll-quiet min-h-0 flex-1 overflow-y-auto">{body}</div>
      <div className="border-t border-line px-6 pt-4 pb-5 low:pt-3 low:pb-4">{footer}</div>
    </div>
  );
}

/** From the press on "Add" until the server has answered. */
export function OpeningPanel() {
  return (
    <div role="status" className="flex h-full flex-col bg-panel px-6 pt-4 low:pt-3">
      <h2 className="type-heading flex h-11 items-center text-title">Your cart</h2>
      <p className="text-small text-soft">Adding your dish</p>
      <div aria-hidden className="mt-7 flex animate-breathe gap-4">
        <div className="size-20 shrink-0 rounded-control bg-raised" />
        <div className="flex-1 space-y-3 pt-1">
          <div className="h-4 w-3/4 rounded-chip bg-raised" />
          <div className="h-4 w-1/2 rounded-chip bg-raised" />
        </div>
      </div>
    </div>
  );
}

/** The same, from below, on small screens. */
export function OrderSheet({ open, onOpenChange, ...props }: Props & { open: boolean; onOpenChange: (open: boolean) => void }) {
  const content = parts(props);
  if (!content) return null;
  return (
    <Sheet open={open} onOpenChange={onOpenChange} side="bottom" title={content.title} description={content.from ?? undefined} aside={content.steps} footer={content.footer}>
      {content.body}
    </Sheet>
  );
}
