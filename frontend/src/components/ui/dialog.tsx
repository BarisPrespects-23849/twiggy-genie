"use client";

import { X } from "lucide-react";
import { Dialog as Radix } from "radix-ui";
import { useRef, type ReactNode } from "react";

import { cn } from "@/lib/cn";

/** One thing in the middle of the screen, from below on a phone. Escape and a press outside close it. */
export function Dialog({
  open,
  onClose,
  title,
  titleClassName,
  picture,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  titleClassName?: string;
  /** Fills the upper edge. */
  picture?: ReactNode;
  children: ReactNode;
}) {
  const opener = useRef<Element | null>(null);
  return (
    <Radix.Root open={open} onOpenChange={(next) => !next && onClose()}>
      <Radix.Portal>
        <Radix.Overlay className="fixed inset-0 z-40 bg-shade" />
        <Radix.Content
          aria-describedby={undefined}
          // Radix only returns focus to its own trigger; ours are opened from several places.
          onOpenAutoFocus={() => {
            opener.current = document.activeElement;
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            if (opener.current instanceof HTMLElement) opener.current.focus();
          }}
          className="scroll-quiet fixed inset-x-0 bottom-0 z-50 max-h-[92dvh] overflow-y-auto rounded-t-stage bg-panel outline-none md:inset-0 md:m-auto md:h-fit md:w-[30rem] md:rounded-stage short:max-h-dvh"
        >
          {picture}
          <div className="pb-safe px-6 pt-5">
            <Radix.Title className={cn("type-heading pr-10 text-title", titleClassName)}>{title}</Radix.Title>
            {children}
          </div>
          <Radix.Close aria-label="Close" className="absolute top-4 right-4 grid size-11 place-items-center rounded-full bg-ground text-ink hover:bg-lifted">
            <X aria-hidden className="size-5" />
          </Radix.Close>
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
