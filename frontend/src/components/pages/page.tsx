import type { ReactNode } from "react";

/** The frame of every page that is not a conversation: one scroll box, one width. Focusable, so the keyboard scrolls it. */
export function Page({ children }: { children: ReactNode }) {
  return (
    <div className="scroll-quiet min-h-0 flex-1 overflow-y-auto -outline-offset-2" tabIndex={0} role="region" aria-label="Page">
      <div className="mx-auto w-full max-w-[64rem] px-5 pt-4 pb-16 md:px-8 lg:pt-6 wide:px-12">{children}</div>
    </div>
  );
}
