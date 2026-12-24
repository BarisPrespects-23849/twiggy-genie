"use client";

import { Logo } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";

/** The backend did not answer, so nobody knows who this is. That is not the same as being signed out. */
export function Unreachable() {
  return (
    <main className="grid min-h-dvh place-items-center px-5">
      <div className="max-w-[30rem]">
        <Logo />
        <h1 className="type-display mt-8 text-page">Twiggy can&apos;t be reached</h1>
        <p className="mt-3 text-soft">Nothing you ordered is affected. Try again in a moment.</p>
        <Button variant="primary" size="lg" className="mt-6" onClick={() => window.location.reload()}>
          Try again
        </Button>
      </div>
    </main>
  );
}
