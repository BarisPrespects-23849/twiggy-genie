import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "Prototype", robots: { index: false } };

export default function PrototypeLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-dvh flex-col">
      {/* Always in view: nobody should take these conversations for the real Genie. */}
      <aside aria-label="About this page" className="shrink-0 bg-saffron px-3 text-center text-[0.75rem] leading-5 font-[620] text-ground">
        Simulated prototype<span className="max-sm:hidden">: invented food and scripted replies, not connected to Twiggy</span>
      </aside>
      <div className="min-h-0 flex-1 overflow-hidden">{children}</div>
    </div>
  );
}
