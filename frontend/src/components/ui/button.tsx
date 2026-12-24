import { cva, type VariantProps } from "class-variance-authority";
import { Slot } from "radix-ui";
import type { ComponentProps } from "react";

import { cn } from "@/lib/cn";

/** Every size is at least 44 px high: the same control is used with a mouse and a thumb. */
const styles = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-control text-small font-[620] whitespace-nowrap transition-[background-color,border-color,color,transform] duration-150 active:scale-[0.98] disabled:pointer-events-none disabled:opacity-45 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        // One per screen: the step that moves the order forward.
        primary: "bg-citrus text-citrus-ink hover:bg-citrus-hover",
        secondary: "bg-lifted text-ink hover:bg-edge/50",
        outline: "border border-edge/70 text-ink hover:border-ink hover:bg-raised",
        quiet: "text-soft hover:bg-raised hover:text-ink",
        text: "text-ink underline decoration-edge underline-offset-4 hover:decoration-citrus",
        danger: "border border-chilli/60 text-chilli hover:border-chilli hover:bg-chilli-wash",
      },
      size: {
        md: "h-11 px-4",
        lg: "h-14 rounded-card px-6 text-body",
        icon: "size-11",
        bare: "min-h-11 px-0",
      },
    },
    defaultVariants: { variant: "secondary", size: "md" },
  },
);

export interface ButtonProps extends ComponentProps<"button">, VariantProps<typeof styles> {
  asChild?: boolean;
}

export function Button({ className, variant, size, asChild, type = "button", ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : "button";
  return <Comp type={asChild ? undefined : type} className={cn(styles({ variant, size }), className)} {...props} />;
}
