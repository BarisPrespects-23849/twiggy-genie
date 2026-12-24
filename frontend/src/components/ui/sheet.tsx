"use client";

import { X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { Dialog } from "radix-ui";
import { useRef, type ReactNode } from "react";

import { cn } from "@/lib/cn";

const FROM = {
  left: { hidden: { x: "-100%" }, shape: "inset-y-0 left-0 w-[min(20rem,86vw)]" },
  bottom: { hidden: { y: "100%" }, shape: "inset-x-0 bottom-0 mx-auto max-h-[92dvh] max-w-[40rem] rounded-t-stage short:max-h-dvh short:max-w-[56rem]" },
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
  const { hidden, shape } = FROM[side];
  const opener = useRef<Element | null>(null);
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <AnimatePresence>
        {open && (
          <Dialog.Portal forceMount>
            <Dialog.Overlay asChild forceMount>
              <motion.div
                className="fixed inset-0 z-40 bg-shade"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
              />
            </Dialog.Overlay>
            <Dialog.Content
              data-order={side === "bottom" || undefined}
              asChild
              forceMount
              // Radix only returns focus to its own trigger; ours are opened from several places.
              onOpenAutoFocus={() => {
                opener.current = document.activeElement;
              }}
              onCloseAutoFocus={() => {
                if (opener.current instanceof HTMLElement) opener.current.focus();
              }}
              {...(description ? {} : { "aria-describedby": undefined })}
            >
              <motion.div
                className={cn("fixed z-50 flex flex-col bg-panel outline-none", shape)}
                initial={hidden}
                animate={{ x: 0, y: 0 }}
                exit={hidden}
                transition={{ duration: 0.32, ease: [0.22, 0.8, 0.3, 1] }}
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
              </motion.div>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </AnimatePresence>
    </Dialog.Root>
  );
}
