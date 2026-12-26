import { headers } from "next/headers";
import type { ReactNode } from "react";

import { Logo } from "@/components/brand/logo";
import { Picture, PreloadPicture } from "@/components/food/picture";
import { EARLY } from "@/lib/early";
import { hero } from "@/lib/food/photos";

/** As wide as a 3:2 picture of the window's height. */
const SIZES = "150vh";

/** Log-in and sign-up: the form, and on wide screens the dish of the start page beside it. */
export async function AccountFrame({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,1fr)_minmax(0,40vw)]">
      {/* Browsers hide the nonce from scripts, so the two drawings never agree about it. */}
      <script nonce={nonce} suppressHydrationWarning dangerouslySetInnerHTML={{ __html: EARLY }} />
      <main className="px-5 pt-6 pb-16 md:px-12 lg:pt-10">
        <div className="mx-auto max-w-[38rem]">
          <Logo />
          <h1 className="type-display mt-10 text-page md:mt-14 md:text-display">{title}</h1>
          <p className="mt-3 max-w-[46ch] text-lead text-soft">{text}</p>
          {children}
        </div>
      </main>
      <div aria-hidden className="sticky top-0 h-dvh max-lg:hidden">
        <div className="relative h-full overflow-hidden rounded-l-stage">
          {/* Small screens don't show it, so they must not load it either: hence `media`, and not `eager`. */}
          <PreloadPicture photo={hero} sizes={SIZES} media="(min-width: 1024px)" />
          <Picture photo={hero} sizes={SIZES} focus="42% 46%" />
        </div>
      </div>
    </div>
  );
}
