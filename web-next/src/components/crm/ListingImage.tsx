import { useEffect, useState } from "react";

/**
 * Listing thumbnail that degrades to a 🪑 placeholder when there's no photo
 * URL or the image fails to load (e.g. a stale Facebook CDN URL that now
 * 403s). Prevents broken-image icons across the CRM (BWCRM-18).
 */
export function ListingImage({
  src,
  className = "h-9 w-9",
  emojiClassName = "",
  alt = "",
  title = "Listing photo unavailable",
}: {
  src?: string | null;
  className?: string;
  emojiClassName?: string;
  alt?: string;
  title?: string;
}) {
  const [failed, setFailed] = useState(false);

  // Reset the error state if the src changes (e.g. row reused in a list).
  useEffect(() => setFailed(false), [src]);

  if (src && !failed) {
    return (
      <img
        src={src}
        alt={alt}
        // max-w-none: defeat preflight's `img { max-width: 100% }`, which in an
        // auto-layout table collapses the (header-less) thumb column to 0 width.
        className={`${className} max-w-none shrink-0 rounded object-cover`}
        loading="lazy"
        onError={() => setFailed(true)}
      />
    );
  }
  return (
    <div
      className={`${className} flex items-center justify-center rounded bg-muted text-muted-foreground ${emojiClassName}`}
      title={title}
    >
      🪑
    </div>
  );
}
