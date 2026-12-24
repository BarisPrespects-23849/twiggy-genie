"use client";

import { X } from "lucide-react";
import { Dialog } from "radix-ui";
import { useRef, type ReactNode } from "react";

import { cn } from "@/lib/cn";

const FROM = {
  left: "inset-y-0 left-0 w-[min(20rem,86vw)] data-[state=open]:animate-slide-in data-[state=closed]:animate-slide-out",
  bottom:
    "inset-x-0 bottom-0 mx-auto max-h-[92dvh] max-w-[40rem] rounded-t-stage data-[state=open]:animate-rise data-[state=closed]:animate-sink short:max-h-dvh short:max-w-[56rem]",
} as const;

/** A drawer (left) or a sheet from below. Radix handles the focus trap and Escape. */
export function Sheet({
  open,
  onOpenChange,
  side,
  title,
  description,
  aside,
  footer,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  side: keyof typeof FROM;
  title: string;
  description?: string;
  /** Beside the description. */
  aside?: ReactNode;
  /** Stays in reach of the thumb while the content scrolls. */
  footer?: ReactNode;
  children: ReactNode;
}) {
  const opener = useRef<Element | null>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      {/* Radix keeps both until their closing animation has ended. */}
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-shade data-[state=open]:animate-appear data-[state=closed]:animate-vanish" />
        <Dialog.Content
          data-order={side === "bottom" || undefined}
          // Radix only returns focus to its own trigger; ours are opened from several places.
          onOpenAutoFocus={() => {
            opener.current = document.activeElement;
          }}
          onCloseAutoFocus={() => {
            if (opener.current instanceof HTMLElement) opener.current.focus();
          }}
          {...(description ? {} : { "aria-describedby": undefined })}
          className={cn("fixed z-50 flex flex-col bg-panel outline-none", FROM[side])}
        >
          <header className={cn("flex items-center gap-3 px-6", side === "bottom" ? "pt-5 pb-3 short:pt-2 short:pb-1" : "sr-only")}>
            <div className="min-w-0 flex-1">
              <Dialog.Title className="type-heading truncate text-title">{title}</Dialog.Title>
              {description && (
                <div className="flex flex-wrap items-center gap-x-4">
                  <Dialog.Description className="text-small text-soft">{description}</Dialog.Description>
                  {aside}
                </div>
              )}
            </div>
            <Dialog.Close
              className="-mr-2 grid size-11 shrink-0 place-items-center rounded-full bg-raised text-soft hover:bg-lifted hover:text-ink"
              aria-label="Close"
            >
              <X aria-hidden className="size-5" />
            </Dialog.Close>
          </header>
          <div className="scroll-quiet min-h-0 flex-1 overflow-y-auto">{children}</div>
          {footer && <div className={"pb-safe border-t border-line px-6 pt-4 short:pt-2"}>{footer}</div>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
