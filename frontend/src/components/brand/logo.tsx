import { cn } from "@/lib/cn";

/** A lamp that is a bowl, with a citrus leaf for a flame. The flame moves while Genie works, and only then. */
export function Mark({ className, lit = false }: { className?: string; lit?: boolean }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden className={cn("size-8", className)}>
      <path
        d="M1.500 17.200h20.800c2.200 0 3.700-.8 4.900-2.300l1-1.300c.8-1 2.300-.4 2.200.9C29.800 23.500 23.500 30 14.900 30 7.300 30 1.500 24.600 1.500 17.200Z"
        fill="var(--color-ink)"
      />
      <path
        className={cn(lit && "animate-flame")}
        style={{ transformOrigin: "12px 14.500px" }}
        d="M12 14.600C4.800 10.800 6.600 3.300 17.300 1.200c3.300 7 1.100 12.600-5.300 13.400Z"
        fill="var(--color-citrus)"
      />
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <Mark className="size-8 shrink-0" />
      <span className="type-display text-[1.3125rem] leading-none whitespace-nowrap">Twiggy Genie</span>
    </span>
  );
}
