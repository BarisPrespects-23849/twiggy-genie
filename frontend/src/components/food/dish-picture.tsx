import Image from "next/image";

import { cn } from "@/lib/cn";
import { splitName } from "@/lib/format";
import { photoFor } from "@/lib/food/photos";

/** Deep food colours for a dish without a photo. The name picks one, so a dish always looks the same. */
const TILES = ["bg-[#5b2413]", "bg-[#4d3a10]", "bg-[#26402a]", "bg-[#4a1f33]", "bg-[#1f3b42]"];
const tile = (name: string) => TILES[[...name].reduce((n, c) => (n * 31 + c.charCodeAt(0)) % 9973, 7) % TILES.length];

/**
 * A dish, filling its box. Without a fitting photo it is a coloured tile with the dish's name in our display type, like
 * a line on a painted menu board: clearly on purpose, and never a wrong picture. In small boxes only the first letter
 * fits. Decorative either way: the name is always written next to it.
 */
export function DishPicture({ dish, sizes, className, priority = false }: { dish: string; sizes: string; className?: string; priority?: boolean }) {
  // `sizes` is the width of the whole 4:3 picture: in a square box that is a third more than the box.
  const found = photoFor(dish);
  const { base } = splitName(dish);
  return (
    <div aria-hidden className={cn("@container relative overflow-hidden bg-raised", className)}>
      {found ? (
        <Image
          src={`/food/${found.id}.jpg`}
          alt=""
          fill
          sizes={sizes}
          quality={82}
          preload={priority}
          className="object-cover"
          style={{ objectPosition: found.focus }}
        />
      ) : (
        <span className={cn("type-display absolute inset-0 flex items-end p-[7cqw] text-ink", tile(base))}>
          <span className="text-[17cqw] leading-[0.95] @max-[9rem]:hidden">{base}</span>
          <span className="m-auto text-[56cqw] leading-none @min-[9rem]:hidden">{base.charAt(0)}</span>
        </span>
      )}
    </div>
  );
}
