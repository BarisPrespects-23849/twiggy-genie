import Image from "next/image";
import type { ReactNode } from "react";

import { Logo } from "@/components/brand/logo";

/** Log-in and sign-up: the form, and on wide screens the dish of the start page beside it. */
export function AccountFrame({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,1fr)_minmax(0,40vw)]">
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
          {/* As wide as a 3:2 picture of the window's height. */}
          <Image src="/food/hero.jpg" alt="" fill preload quality={82} sizes="150vh" className="object-cover object-[42%_46%]" />
        </div>
      </div>
    </div>
  );
}
