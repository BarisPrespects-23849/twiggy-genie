import type { Metadata } from "next";
import Link from "next/link";

import { Logo } from "@/components/brand/logo";
import { screens } from "@/fixtures/screens";

export const metadata: Metadata = { title: "Prototype screens" };

const link = "flex min-h-14 items-center rounded-card bg-panel px-5 py-3 font-[560] hover:bg-raised";

/** For whoever builds or reviews the product. Not linked from any product screen. */
export default function Page() {
  return (
    <main className="scroll-quiet h-full overflow-y-auto px-5 py-10">
      <div className="mx-auto max-w-[60rem]">
        <Logo />
        <h1 className="type-display mt-8 text-page">Prototype screens</h1>
        <p className="mt-3 max-w-[62ch] text-soft">
          Stills for review and tests. Each shows a stream recorded from the real backend (with invented restaurants), stopped at one moment. They do not lead anywhere: to order something, use the demo.
        </p>
        <Link href="/prototype" className="mt-6 inline-flex h-14 items-center rounded-card bg-citrus px-6 font-[620] text-citrus-ink hover:bg-citrus-hover">
          Open the interactive demo
        </Link>
        <ul className="mt-10 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {Object.entries(screens).map(([slug, { title }]) => (
            <li key={slug}>
              <Link href={`/prototype/${slug}`} className={link}>
                {title}
              </Link>
            </li>
          ))}
          <li>
            <Link href="/prototype/design" className={link}>
              Design system
            </Link>
          </li>
        </ul>
      </div>
    </main>
  );
}
