import type { Metadata } from "next";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { Picture } from "@/components/food/picture";
import credits from "@/lib/food/credits.json";
import { photos } from "@/lib/food/photos";

const pictures = new Map(photos.map((p) => [p.id, p]));

export const metadata: Metadata = { title: "Photo credits" };

export default function Credits() {
  return (
    <main className="mx-auto max-w-[760px] px-5 py-12">
      <Link href="/" className="-ml-1 inline-flex min-h-11 items-center gap-2 px-1 text-small text-soft hover:text-ink">
        <ArrowLeft aria-hidden className="size-[18px]" />
        Back to the start page
      </Link>
      <h1 className="mt-4 type-display text-page">Photo credits</h1>
      <p className="mt-4 text-soft">
        These photos show the kind of dish, not what a restaurant will send you. They come from Wikimedia Commons and
        Flickr under the licences below. We cropped them, made them smaller and adjusted their brightness and colour;
        the adapted pictures are available under the same licences.
      </p>
      <ul className="mt-8 divide-y divide-line">
        {credits.map((p) => (
          <li key={p.id} className="flex gap-4 py-4">
            <div className="relative h-20 w-28 shrink-0 overflow-hidden rounded-control">
              <Picture photo={pictures.get(p.id)!} alt={p.alt} sizes="112px" />
            </div>
            <p className="min-w-0 text-small break-words">
              <a href={p.source} className="underline decoration-edge underline-offset-4 hover:decoration-citrus">
                {p.title}
              </a>
              <span className="block text-soft">by {p.author}</span>
              <a href={p.licenceUrl} className="text-soft underline decoration-edge underline-offset-4">
                {p.licence}
              </a>
            </p>
          </li>
        ))}
      </ul>
    </main>
  );
}
