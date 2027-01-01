import { forwardRef } from "react";

import type { LotMapListing } from "@/api/lotmap";
import { endsLabel, money } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The reach bar: in-ring buyers, same-state buyers, and orgs as three widths
 * of one hairline. It is the only chart on the page and it answers the only
 * question the rail exists to answer — can this lot actually be sold from
 * where it sits.
 */
function ReachBar({ listing }: { listing: LotMapListing }) {
  const { buyers_in_ring, buyers_rough, orgs } = listing.nearby;
  const total = buyers_in_ring + buyers_rough + orgs;
  if (total === 0) {
    return <div className="mt-1.5 h-1 rounded-full bg-muted" aria-hidden />;
  }
  const pct = (n: number) => `${Math.max(n > 0 ? 3 : 0, (n / total) * 100)}%`;
  return (
    <div className="mt-1.5 flex h-1 gap-px overflow-hidden rounded-full bg-muted" aria-hidden>
      <span className="bg-sky-500" style={{ width: pct(buyers_in_ring) }} />
      <span className="bg-sky-500/35" style={{ width: pct(buyers_rough) }} />
      <span className="bg-slate-400/60" style={{ width: pct(orgs) }} />
    </div>
  );
}

function Thumb({ listing }: { listing: LotMapListing }) {
  const glyph = listing.kind === "favorite" ? "⭐" : "🪑";
  return (
    <div
      className={cn(
        "relative h-14 w-14 shrink-0 overflow-hidden rounded-md border bg-muted",
        listing.kind === "favorite" ? "border-amber-500/40" : "border-emerald-600/30"
      )}
    >
      {listing.image_url ? (
        <img
          src={listing.image_url}
          alt=""
          loading="lazy"
          className="h-full w-full object-cover"
        />
      ) : (
        <span className="flex h-full w-full items-center justify-center text-lg opacity-60">
          {glyph}
        </span>
      )}
    </div>
  );
}

export interface ListingCardProps {
  listing: LotMapListing;
  selected: boolean;
  onSelect: () => void;
  onHover: (hovering: boolean) => void;
  onOpenList: (name: string) => void;
}

export const ListingCard = forwardRef<HTMLDivElement, ListingCardProps>(function ListingCard(
  { listing, selected, onSelect, onHover, onOpenList },
  ref
) {
  const dead = listing.ended || listing.status === "sold_out" || listing.status === "lost_sold_out";
  const place = [listing.city, listing.state].filter(Boolean).join(", ");
  const perChair = money(listing.price_per_chair);
  const bid = money(listing.current_bid);
  const { buyers_in_ring, buyers_rough, chairs_wanted, orgs } = listing.nearby;

  return (
    <div
      ref={ref}
      role="option"
      aria-selected={selected}
      onMouseEnter={() => onHover(true)}
      onMouseLeave={() => onHover(false)}
      onClick={onSelect}
      className={cn(
        "cursor-pointer border-l-2 border-b px-3 py-2.5 transition-colors",
        selected
          ? "border-l-primary bg-accent"
          : "border-l-transparent hover:bg-accent/50",
        dead && "opacity-60"
      )}
    >
      <div className="flex gap-2.5">
        <Thumb listing={listing} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start gap-1.5">
            <span className="min-w-0 flex-1 truncate text-sm font-semibold leading-snug">
              {listing.title ?? listing.lot_id ?? listing.asset_id}
            </span>
            {listing.kind === "favorite" && (
              <span
                title="⭐ favorited auction — a lot we might buy"
                className="mt-0.5 shrink-0 text-[10px] text-amber-600 dark:text-amber-400"
              >
                ⭐
              </span>
            )}
          </div>
          <div className="mt-0.5 truncate text-xs text-muted-foreground">
            <span className="tabular">{listing.quantity ?? "?"}</span> chairs
            {place && ` · ${place}`}
            {listing.kind === "favorite" ? (
              <span className={dead ? "" : " text-amber-600 dark:text-amber-400"}>
                {" · ⏳ "}
                {endsLabel(listing.hours_left, listing.ended)}
              </span>
            ) : (
              listing.status && listing.status !== "available" && ` · ${listing.status}`
            )}
          </div>
          {(perChair || bid) && (
            <div className="mt-0.5 truncate text-xs text-muted-foreground">
              {perChair && (
                <>
                  <span className="tabular">{perChair}</span>/chair
                </>
              )}
              {perChair && bid && " · "}
              {bid && (
                <>
                  bid <span className="tabular">{bid}</span>
                  {listing.bid_count != null && ` (${listing.bid_count})`}
                </>
              )}
            </div>
          )}
        </div>
      </div>

      <ReachBar listing={listing} />

      <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
        <span className="font-semibold">
          <span className="tabular">{buyers_in_ring}</span> buyers
        </span>
        <span className="text-muted-foreground">
          <span className="tabular">{chairs_wanted.toLocaleString()}</span> chairs wanted
        </span>
        <span className="text-muted-foreground">
          <span className="tabular">{orgs.toLocaleString()}</span> orgs
        </span>
        {buyers_rough > 0 && (
          <span className="text-muted-foreground">
            +<span className="tabular">{buyers_rough}</span> same state
          </span>
        )}
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-1">
        <span
          className={cn(
            "rounded-full px-1.5 py-0.5 text-[10px] tabular",
            listing.radius_source === "override"
              ? "bg-primary/20 text-primary"
              : "bg-muted text-muted-foreground"
          )}
          title={
            listing.radius_source === "override"
              ? "This lot has its own saved radius"
              : "Search radius"
          }
        >
          {listing.radius_mi} mi
        </span>
        {listing.radius_source === "widened" && (
          <span
            className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-400"
            title="Too few buyers at the default radius, so the search widened"
          >
            widened to <span className="tabular">{listing.radius_mi}</span> mi
          </span>
        )}
        {listing.list_name && (
          <button
            onClick={(e) => {
              e.stopPropagation();
              onOpenList(listing.list_name!);
            }}
            title={
              listing.list_archived
                ? "Saved list, archived while the lot is unavailable"
                : "Open this lot's saved buyer list"
            }
            className={cn(
              "max-w-[10rem] truncate rounded-full px-1.5 py-0.5 text-[10px] hover:underline",
              listing.list_archived
                ? "bg-muted text-muted-foreground line-through"
                : "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
            )}
          >
            📍 list
          </button>
        )}
      </div>
    </div>
  );
});
