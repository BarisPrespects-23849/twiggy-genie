import { cn } from "@/lib/cn";
import { plainSrc, srcSet, type Picture as Photo } from "@/lib/food/photos";

/**
 * A photo from public/food filling its box, which gives the size, so nothing moves when it arrives. Until then the box
 * has the photo's own colour. next/image is not used: the files are ready in every width (scripts/pictures.mjs), and
 * converting them on request was what made them slow.
 */
export function Picture({ photo, sizes, alt = "", focus, eager = false, className }: { photo: Photo; sizes: string; alt?: string; focus?: string; /** On screen from the start. */ eager?: boolean; className?: string }) {
  return (
    <picture>
      <source type="image/avif" srcSet={srcSet(photo)} sizes={sizes} />
      <img
        // Before `src`: React sets them in this order, and Safari and Firefox would load a lazy picture at once.
        loading={eager ? "eager" : "lazy"}
        fetchPriority={eager ? "high" : undefined}
        decoding="async"
        src={plainSrc(photo)}
        alt={alt}
        className={cn("absolute inset-0 size-full object-cover", className)}
        style={{ backgroundColor: photo.colour, objectPosition: focus }}
      />
    </picture>
  );
}

/** Lets the browser fetch the picture before it has read the page. `media`: only where it is shown. */
export function PreloadPicture({ photo, sizes, media }: { photo: Photo; sizes: string; media?: string }) {
  return <link rel="preload" as="image" type="image/avif" imageSrcSet={srcSet(photo)} imageSizes={sizes} media={media} fetchPriority="high" />;
}
