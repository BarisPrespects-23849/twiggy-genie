import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// Our own text sizes: without this, tailwind-merge reads "text-small" as a colour and drops it.
const merge = extendTailwindMerge({
  extend: {
    theme: { text: ["caption", "small", "body", "lead", "title", "display"] },
  },
});

export const cn = (...classes: ClassValue[]): string => merge(clsx(classes));
