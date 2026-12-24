import { CircleAlert, Info, OctagonX, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

type Tone = "info" | "attention" | "blocked";

const LOOK: Record<Tone, { icon: LucideIcon; box: string; mark: string }> = {
  info: { icon: Info, box: "bg-raised", mark: "text-soft" },
  attention: { icon: CircleAlert, box: "bg-saffron-wash", mark: "text-saffron" },
  blocked: { icon: OctagonX, box: "bg-chilli-wash", mark: "text-chilli" },
};

/** A message that must be read. It has no close button and is never cut short. */
export function Notice({
  tone,
  title,
  children,
  className,
}: {
  tone: Tone;
  title?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  const { icon: Icon, box, mark } = LOOK[tone];
  return (
    <div className={cn("flex gap-3 rounded-control p-4 text-small text-ink", box, className)}>
      <Icon aria-hidden className={cn("mt-px size-5 shrink-0", mark)} strokeWidth={2} />
      <div className="min-w-0 flex-1">
        {title && <p className="font-[650]">{title}</p>}
        {children}
      </div>
    </div>
  );
}
