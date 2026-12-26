import type { Metadata } from "next";
import Link from "next/link";

import { Logo } from "@/components/brand/logo";
import { Button } from "@/components/ui/button";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
  return (
    <main className="grid min-h-dvh place-items-center px-5">
      <div className="max-w-[30rem]">
        <Logo />
        <h1 className="type-display mt-8 text-page">There is no page here</h1>
        <p className="mt-3 text-soft">The address may be mistyped. Your cart, your orders and your conversations are where you left them.</p>
        <Button asChild variant="primary" size="lg" className="mt-6">
          <Link href="/">Back to Genie</Link>
        </Button>
      </div>
    </main>
  );
}
