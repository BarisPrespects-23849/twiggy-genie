"use client";

import { LogOut, PanelLeft, Plus, ReceiptText, SlidersHorizontal, X, type LucideIcon } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import type { ReactNode } from "react";

import { Logo, Mark } from "@/components/brand/logo";
import { useChatActions, type Place } from "@/components/chat/actions";
import { cn } from "@/lib/cn";
import type { ConversationSummary, Me } from "@/lib/contracts/rest";

export interface SidebarProps {
  me: Me;
  conversations: ConversationSummary[];
  /** The conversation on screen, or the page that took its place. */
  active: string | null;
  now: number;
  /** Under the name in the account button. */
  accountNote?: string;
  /** More entries for the account menu. */
  accountMenu?: ReactNode;
  /** Without it the entry says that there is no session to end. */
  onLogOut?: () => void;
  /** Asks before it deletes. */
  onDelete?: (conversation: ConversationSummary) => void;
  /** After any choice, so that the drawer closes. */
  onNavigate?: () => void;
}

const row = "flex w-full items-center gap-3 rounded-control text-small text-soft hover:bg-raised hover:text-ink";

const DAY = 86_400_000;

function groups(all: ConversationSummary[], now: number): [string, ConversationSummary[]][] {
  const day = (t: number) => Math.floor((t + 19_800_000) / DAY); // days in India
  const age = (c: ConversationSummary) => day(now) - day(Date.parse(c.updated_at));
  const parts: [string, ConversationSummary[]][] = [
    ["Today", all.filter((c) => age(c) <= 0)],
    ["Yesterday", all.filter((c) => age(c) === 1)],
    ["Earlier", all.filter((c) => age(c) > 1)],
  ];
  return parts.filter(([, cs]) => cs.length > 0);
}

/** An order left waiting is the one thing in the history that still needs the person. */
const WAITING = ["awaiting_confirmation", "awaiting_approval"];

/** Used twice: fixed on wide screens (or as a rail of icons), and inside the drawer on small ones. */
export function Sidebar({ me, conversations, active, now, accountNote, accountMenu, onLogOut, onDelete, onNavigate, rail = false, toggle }: SidebarProps & { rail?: boolean; toggle?: ReactNode }) {
  const actions = useChatActions();
  const name = me.display_name ?? "You";
  const go = (to: Place) => {
    onNavigate?.();
    actions.go(to);
  };
  const page = (Icon: LucideIcon, label: string, to: "orders" | "preferences") => (
    <button
      type="button"
      onClick={() => go(to)}
      title={rail ? label : undefined}
      aria-current={active === to ? "page" : undefined}
      className={cn(row, "h-11", rail ? "justify-center" : "px-3", active === to && "bg-raised text-ink")}
    >
      <Icon aria-hidden className="size-5 shrink-0" />
      <span className={cn(rail && "sr-only")}>{label}</span>
    </button>
  );

  return (
    <nav aria-label="Main" className="flex h-full flex-col bg-panel px-3 pb-3">
      <div className={cn("flex shrink-0 items-center", rail ? "flex-col gap-1.5 pt-3.5 pb-2" : "h-[4.5rem] justify-between pl-2")}>
        {rail ? <Mark className="size-9" /> : <Logo />}
        {toggle}
      </div>
      <button
        type="button"
        onClick={() => go("new")}
        title={rail ? "New conversation" : undefined}
        className={cn("flex h-12 shrink-0 items-center gap-3 rounded-control bg-raised text-small font-[620] hover:bg-lifted", rail ? "justify-center" : "px-3")}
      >
        <Plus aria-hidden className="size-5 shrink-0 text-citrus" strokeWidth={2.5} />
        <span className={cn(rail && "sr-only")}>New conversation</span>
      </button>

      <div className="scroll-quiet mt-6 min-h-0 flex-1 overflow-y-auto">
        {!rail &&
          groups(conversations, now).map(([label, all]) => (
            <section key={label} className="mb-6">
              <h2 className="px-3 pb-1.5 text-caption text-faint">{label}</h2>
              <ul>
                {all.map((c) => (
                  <li key={c.id} className="group relative">
                    <button
                      type="button"
                      aria-current={c.id === active ? "page" : undefined}
                      onClick={() => go({ conversation: c.id })}
                      className={cn(row, "min-h-11 px-3 py-2 text-left leading-tight", c.id === active && "bg-raised text-ink", onDelete && "pr-11")}
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate">{c.title}</span>
                        {c.id !== active && WAITING.includes(c.phase) && <span className="mt-0.5 block text-caption text-saffron">Waiting for your yes</span>}
                      </span>
                    </button>
                    {onDelete && (
                      <button
                        type="button"
                        aria-label={`Delete ${c.title}`}
                        onClick={() => {
                          onNavigate?.();
                          onDelete(c);
                        }}
                        className="absolute inset-y-0 right-0 grid h-11 w-10 place-items-center rounded-control text-faint hover:text-ink focus-visible:opacity-100 pointer-fine:opacity-0 group-hover:opacity-100"
                      >
                        <X aria-hidden className="size-4" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
      </div>

      <div className="space-y-0.5 pt-3">
        {page(ReceiptText, "Orders", "orders")}
        {page(SlidersHorizontal, "Preferences", "preferences")}
        <DropdownMenu.Root modal={false}>
          <DropdownMenu.Trigger aria-label={`Account of ${name}`} className={cn(row, "h-14 text-left data-[state=open]:bg-raised", rail ? "justify-center" : "px-2")}>
            <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-full bg-citrus font-[680] text-citrus-ink">
              {name.charAt(0)}
            </span>
            {!rail && (
              <span className="min-w-0 flex-1 leading-tight">
                <span className="block truncate text-ink">{name}</span>
                <span className="block truncate text-caption text-faint">{accountNote ?? me.email}</span>
              </span>
            )}
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content side="top" align="start" sideOffset={8} collisionPadding={12} className="z-50 w-64 rounded-card bg-raised p-2 shadow-float outline-none">
              <p className="truncate px-3 pt-2 pb-2.5 text-small text-soft">{me.email}</p>
              <MenuItem onSelect={() => go("preferences")}>Diet, allergies and budget</MenuItem>
              {accountMenu}
              <MenuItem disabled={!onLogOut} onSelect={onLogOut}>
                <LogOut aria-hidden className="mt-0.5 size-[18px] shrink-0" />
                <span>
                  Log out
                  {!onLogOut && <span className="block text-caption">There is no account in the demo</span>}
                </span>
              </MenuItem>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </div>
    </nav>
  );
}

export function MenuItem({ className, ...props }: React.ComponentProps<typeof DropdownMenu.Item>) {
  return (
    <DropdownMenu.Item
      className={cn(
        "flex min-h-11 cursor-pointer items-start gap-2.5 rounded-control px-3 py-2.5 text-small outline-none data-disabled:cursor-default data-disabled:text-faint data-highlighted:bg-lifted",
        className,
      )}
      {...props}
    />
  );
}

export function SidebarToggle({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" aria-label={label} onClick={onClick} className="grid size-11 place-items-center rounded-control text-soft hover:bg-raised hover:text-ink">
      <PanelLeft aria-hidden className="size-5" />
    </button>
  );
}
