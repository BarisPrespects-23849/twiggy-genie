"use client";

import { Check, CircleAlert, Clock, Info, MapPin } from "lucide-react";
import { useEffect, useState } from "react";

import { Mark } from "@/components/brand/logo";
import { useChatActions } from "@/components/chat/actions";
import { DishPicture } from "@/components/food/dish-picture";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { step, type Decision } from "@/lib/chat/decision";
import type { CheckStatus } from "@/lib/contracts/chat";
import { clock, grouped, rupees } from "@/lib/format";

/** [when it passed, when it did not] */
const CHECKS: Record<string, [string, string]> = {
  diet: ["Fits your diet", "Does not fit your diet"],
  delivery_area: ["Delivers to you", "Does not deliver to you"],
  restaurant_open: ["Restaurant is open", "The restaurant is closed"],
  spending_limit: ["Within the limit you set", "Above the limit you set"],
  delivery_time_limit: ["Within your delivery time", "Slower than you asked for"],
  spice_limit: ["Within your spice limit", "Spicier than you asked for"],
  default_budget: ["Within your usual budget", "Above your usual budget"],
  high_value: ["Below ₹2,000", "Above ₹2,000"],
};

/** Passed checks take one line that opens. Anything else has its own place in the panel or is listed in full. */
function Checks({ checks }: { checks: Record<string, CheckStatus> }) {
  const all = Object.entries(checks);
  const passed = all.filter(([, s]) => s === "ok");
  // Not guaranteed (allergens) and needs approval (money) are spelled out in the panel itself.
  const failed = all.filter(([, s]) => s === "fail");
  const words = (key: string, ok: boolean) => CHECKS[key]?.[ok ? 0 : 1] ?? key.replaceAll("_", " ");
  return (
    <div className="text-small">
      {failed.map(([key]) => (
        <p key={key} className="font-[620] text-chilli">
          {words(key, false)}
        </p>
      ))}
      {passed.length > 0 && (
        <details className="group">
          <summary className="flex min-h-11 items-center gap-2.5 text-leaf [&::-webkit-details-marker]:hidden">
            <Check aria-hidden className="size-[18px]" strokeWidth={2.5} />
            <span className="underline decoration-leaf/40 underline-offset-4 group-open:no-underline">
              {passed.length} {passed.length === 1 ? "check" : "checks"} passed
            </span>
          </summary>
          <ul className="pb-2 pl-7 text-soft">
            {passed.map(([key]) => (
              <li key={key}>{words(key, true)}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

/** Heading of the panel: what this step is, and how many there are before anything is ordered. */
export function reviewTitle(decision: Decision): string {
  if (decision.kind === "expired") return "Price ran out";
  if (decision.kind === "answering") return "Your order";
  return decision.kind === "approve" ? "Approve the amount" : "Review your order";
}

export function Steps({ decision }: { decision: Decision }) {
  if (!("promptId" in decision)) return null;
  const { now, of } = step(decision);
  if (of < 2) return null;
  return (
    <div className="flex items-center gap-3 text-small text-soft">
      <span className="figures whitespace-nowrap">
        Step {now} of {of}
      </span>
      <span aria-hidden className="flex w-24 gap-1">
        {Array.from({ length: of }, (_, i) => (
          <span key={i} className={cn("h-1 flex-1 rounded-full", i < now - 1 ? "bg-leaf" : i === now - 1 ? "bg-citrus" : "bg-lifted")} />
        ))}
      </span>
    </div>
  );
}

/** What the money question is. It stands above the dishes when it is the question, and below the total before that. */
function Money({ decision, budget }: { decision: Decision; budget: number }) {
  const { summary } = decision.order;
  if (decision.kind === "approve" && decision.approval) {
    return (
      <div className="flex gap-3 rounded-control bg-saffron-wash p-4">
        <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-saffron" />
        <p className="text-body leading-snug font-[620]">{grouped(decision.approval.question)}</p>
      </div>
    );
  }
  const over = summary.approvals_required.includes("OVER_BUDGET_CONFIRMATION_REQUIRED");
  const high = summary.approvals_required.includes("HIGH_VALUE_CONFIRMATION_REQUIRED");
  if (!over && !high) return null;
  return (
    <p className="figures flex gap-2.5 text-small text-saffron">
      <CircleAlert aria-hidden className="mt-0.5 size-[18px] shrink-0" />
      {over ? `${rupees(summary.total - budget)} above your usual ${rupees(budget)}` : "Above ₹2,000"}
      {over && high && ", and above ₹2,000"}
    </p>
  );
}

/** What the person agrees to: the dishes, the amount, what is not certain, and where it goes. */
export function ReviewBody({ decision, budget }: { decision: Decision; budget: number }) {
  const { summary } = decision.order;
  const stale = decision.kind === "expired";
  const asking = decision.kind === "approve";
  return (
    // On a phone held sideways it goes in two columns, so the warnings are not hidden below the button.
    <div className="space-y-5 px-6 pb-5 low:space-y-3 low:pb-2 short:columns-2 short:gap-8 [&>*]:break-inside-avoid">
      {asking && <Money decision={decision} budget={budget} />}
      <ul className={cn("figures space-y-3 low:space-y-1.5", stale && "text-faint")}>
        {summary.items.map((line) => (
          <li key={line.dish_id} className="flex items-center gap-3">
            <DishPicture dish={line.name} sizes="72px" className={cn("size-12 shrink-0 rounded-chip low:size-10", stale && "opacity-50")} />
            <span className="min-w-0 flex-1 leading-snug">
              {line.quantity > 1 && <span className="font-[650]">{line.quantity} × </span>}
              {line.name}
            </span>
            <span className="font-[620]">{rupees(line.line_total)}</span>
          </li>
        ))}
      </ul>
      <div className="space-y-2 border-t border-line pt-4 low:pt-2.5">
        <p className="figures flex items-baseline justify-between">
          <span className="text-soft">Total</span>
          <span className={cn("type-heading text-page low:text-title", stale && "text-faint line-through")}>{rupees(summary.total)}</span>
        </p>
        {!asking && <Money decision={decision} budget={budget} />}
      </div>
      {summary.allergen_notice && (
        <div className="flex gap-2.5 text-small">
          <Info aria-hidden className="mt-0.5 size-[18px] shrink-0 text-saffron" />
          <div>
            <p className="font-[650]">Allergens are not guaranteed</p>
            <p className="text-soft">{summary.allergen_notice}</p>
          </div>
        </div>
      )}
      <div className="space-y-1.5 text-small text-soft low:space-y-0.5">
        <p className="flex gap-2.5">
          <MapPin aria-hidden className="mt-0.5 size-[18px] shrink-0" />
          {summary.deliver_to}
        </p>
        {summary.eta_minutes !== null && (
          <p className="figures flex gap-2.5">
            <Clock aria-hidden className="mt-0.5 size-[18px] shrink-0" />
            About {summary.eta_minutes} min
          </p>
        )}
      </div>
      {summary.checks && <Checks checks={summary.checks} />}
    </div>
  );
}

/** Buttons that have just appeared ignore a click for half a second, so a double click cannot answer twice. */
function useArmed(promptId: string | null): boolean {
  const [armed, setArmed] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setArmed(promptId), 500);
    return () => clearTimeout(timer);
  }, [promptId]);
  return armed === promptId;
}

/** The only place in the product that agrees to an order. The reply carries the id of the question shown here. */
export function ReviewActions({ decision, now, offline, saving = false, onEdit }: { decision: Decision; now: number; offline: boolean; saving?: boolean; onEdit?: () => void }) {
  const { send } = useChatActions();
  const ask = "promptId" in decision ? decision : null;
  const armed = useArmed(ask?.promptId ?? null);

  if (decision.kind === "answering") {
    return (
      <p className="flex min-h-14 items-center gap-3">
        <Mark lit className="size-7" />
        Genie is reading your answer
      </p>
    );
  }
  if (!ask) {
    return (
      <div className="space-y-3">
        <p className="text-small text-soft">
          <strong className="font-[650] text-ink">This price has run out.</strong> Nothing was ordered.
        </p>
        <Button variant="primary" size="lg" className="w-full" disabled={offline || saving} onClick={() => send("checkout")}>
          Get a new price
        </Button>
      </div>
    );
  }
  const { label, then } = step(ask);
  const left = ask.until === null ? null : Math.max(0, Math.ceil((ask.until - now) / 1000));
  const off = offline || saving || !armed;
  return (
    <div className="short:flex short:items-center short:gap-5">
      {then && <p className="mb-3 text-small text-soft short:hidden">{then}</p>}
      <div className="flex gap-2.5 short:flex-1">
        <Button variant="primary" size="lg" className="min-w-0 flex-1 px-4 leading-tight whitespace-normal short:h-11" disabled={off} onClick={() => send(ask.accept.reply, ask.promptId)}>
          {label}
        </Button>
        <Button size="lg" className="px-4 short:h-11" disabled={off} onClick={() => send(ask.decline.reply, ask.promptId)}>
          Not now
        </Button>
      </div>
      <div className="mt-1 -mb-2 flex min-h-11 items-center justify-between gap-3 text-small text-soft short:m-0 short:gap-5">
        <p className="figures">
          {offline
            ? "You are offline."
            : left !== null && left <= 120
              ? `Price held for ${left} more seconds`
              : ask.until !== null && `Price held until ${clock(ask.until)}`}
        </p>
        {onEdit && (
          <Button variant="text" size="bare" onClick={onEdit}>
            Edit items
          </Button>
        )}
      </div>
    </div>
  );
}
