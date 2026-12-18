import { useEffect, useMemo, useRef } from "react";

import type { LotMapListing } from "@/api/lotmap";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { ListingCard } from "./ListingCard";
import type { LotMapPrefs, SortKey } from "./useLotMapState";

const SORTS: { id: SortKey; label: string }[] = [
  { id: "demand", label: "most buyers nearby" },
  { id: "closing", label: "closing soonest" },
  { id: "quantity", label: "biggest lot" },
  { id: "title", label: "name" },
];

function Chip({
  on,
  onClick,
  children,
  tone = "neutral",
  title,
}: {
  on: boolean;
  onClick: () => void;
  children: React.ReactNode;
  tone?: "neutral" | "green" | "amber";
  title?: string;
}) {
  const active =
    tone === "green"
      ? "border-emerald-600/60 bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
      : tone === "amber"
        ? "border-amber-500/60 bg-amber-500/15 text-amber-700 dark:text-amber-400"
        : "border-primary/60 bg-primary/15 text-foreground";
  return (
    <button
      onClick={onClick}
      title={title}
      aria-pressed={on}
      className={cn(
        "rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
        on ? active : "border-transparent text-muted-foreground hover:bg-accent"
      )}
    >
      {children}
    </button>
  );
}

export interface ListingRailProps {
  listings: LotMapListing[];
  loading: boolean;
  error: boolean;
  query: string;
  onQuery: (q: string) => void;
  prefs: LotMapPrefs;
  set: <K extends keyof LotMapPrefs>(key: K, value: LotMapPrefs[K]) => void;
  selectedKey: string | null;
  onSelect: (key: string) => void;
  onHoverListing: (key: string | null) => void;
  onOpenList: (name: string) => void;
}

/** Filter + sort the listings the way the chips and the sort box say. */
export function visibleListings(
  listings: LotMapListing[],
  prefs: LotMapPrefs,
  query: string
): LotMapListing[] {
  const needle = query.trim().toLowerCase();
  const hit = (l: LotMapListing) =>
    !needle ||
    [l.title, l.city, l.state, l.zip, l.lot_id, l.asset_id]
      .filter(Boolean)
      .some((s) => s!.toLowerCase().includes(needle));

  const kept = listings.filter(
    (l) =>
      hit(l) &&
      (l.kind === "available" ? prefs.showAvailable : prefs.showFavorites)
  );

  const sorted = [...kept];
  if (prefs.sort === "demand") {
    sorted.sort((a, b) => b.nearby.buyers_in_ring - a.nearby.buyers_in_ring);
  } else if (prefs.sort === "closing") {
    const t = (l: LotMapListing) => (l.hours_left == null || l.ended ? Infinity : l.hours_left);
    sorted.sort((a, b) => t(a) - t(b));
  } else if (prefs.sort === "quantity") {
    sorted.sort((a, b) => (b.quantity ?? 0) - (a.quantity ?? 0));
  } else {
    sorted.sort((a, b) => (a.title ?? "").localeCompare(b.title ?? ""));
  }
  return sorted;
}

export function ListingRail({
  listings,
  loading,
  error,
  query,
  onQuery,
  prefs,
  set,
  selectedKey,
  onSelect,
  onHoverListing,
  onOpenList,
}: ListingRailProps) {
  const items = useMemo(() => visibleListings(listings, prefs, query), [listings, prefs, query]);
  const counts = useMemo(
    () => ({
      available: listings.filter((l) => l.kind === "available").length,
      favorite: listings.filter((l) => l.kind === "favorite").length,
      chairs: items.reduce((n, l) => n + (l.quantity ?? 0), 0),
    }),
    [listings, items]
  );

  const selectedRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [selectedKey]);

  const move = (delta: number) => {
    if (items.length === 0) return;
    const at = items.findIndex((l) => l.key === selectedKey);
    const next = at < 0 ? (delta > 0 ? 0 : items.length - 1) : at + delta;
    const clamped = Math.max(0, Math.min(items.length - 1, next));
    onSelect(items[clamped].key);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      move(1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      move(-1);
    } else if (e.key === "Home") {
      e.preventDefault();
      if (items[0]) onSelect(items[0].key);
    } else if (e.key === "End") {
      e.preventDefault();
      if (items.length) onSelect(items[items.length - 1].key);
    } else if (e.key === "Enter" && selectedKey) {
      e.preventDefault();
      onSelect(selectedKey);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-card">
      <div className="border-b p-3">
        <h1 className="text-base font-bold tracking-tight">Lots &amp; who's near them</h1>
        <p className="mt-0.5 text-[11px] text-muted-foreground">
          Pick a lot; the map shows its reach and the panel lists the customers inside it.
        </p>
        <Input
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder="Search lots by name, city or id…"
          className="mt-2 h-8"
        />
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <Chip
            on={prefs.showAvailable}
            tone="green"
            onClick={() => set("showAvailable", !prefs.showAvailable)}
            title="Our own chair lots"
          >
            Available <span className="tabular opacity-70">{counts.available}</span>
          </Chip>
          <Chip
            on={prefs.showFavorites}
            tone="amber"
            onClick={() => set("showFavorites", !prefs.showFavorites)}
            title="⭐ favorited GovDeals auctions"
          >
            ⭐ Favorites <span className="tabular opacity-70">{counts.favorite}</span>
          </Chip>
        </div>
        <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={prefs.includeSoldOut}
              onChange={(e) => set("includeSoldOut", e.target.checked)}
            />
            sold out too
          </label>
          <label className="flex cursor-pointer items-center gap-1">
            <input
              type="checkbox"
              checked={prefs.includeEnded}
              onChange={(e) => set("includeEnded", e.target.checked)}
            />
            ended too
          </label>
        </div>
        <div className="mt-2 flex items-center gap-1 text-[11px] text-muted-foreground">
          <span className="shrink-0">Sort</span>
          <select
            value={prefs.sort}
            onChange={(e) => set("sort", e.target.value as SortKey)}
            className="h-7 min-w-0 flex-1 rounded border bg-background px-1 text-[11px]"
          >
            {SORTS.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex items-center justify-between border-b bg-background/40 px-3 py-1 text-[11px] text-muted-foreground">
        <span>
          <span className="tabular">{items.length}</span> shown ·{" "}
          <span className="tabular">{counts.chairs.toLocaleString()}</span> chairs
        </span>
        <span className="hidden xl:inline">↑ ↓ to move · [ ] hide panes</span>
      </div>

      <div
        role="listbox"
        aria-label="Listings"
        tabIndex={0}
        onKeyDown={onKeyDown}
        className="min-h-0 flex-1 overflow-y-auto outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        {loading && items.length === 0 && (
          <div className="space-y-2 p-3">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="flex gap-2.5">
                <div className="h-14 w-14 animate-pulse rounded-md bg-muted" />
                <div className="flex-1 space-y-2 py-1">
                  <div className="h-3 w-3/4 animate-pulse rounded bg-muted" />
                  <div className="h-2.5 w-1/2 animate-pulse rounded bg-muted" />
                  <div className="h-1 w-full animate-pulse rounded bg-muted" />
                </div>
              </div>
            ))}
          </div>
        )}
        {error && (
          <div className="p-4 text-sm">
            <p className="font-medium">Listings didn't load</p>
            <p className="mt-1 text-xs text-muted-foreground">
              The API isn't answering. The map still works; reload once it's back.
            </p>
          </div>
        )}
        {!loading && !error && items.length === 0 && (
          <div className="p-6 text-center text-sm text-muted-foreground">
            {listings.length === 0
              ? "No lots yet. Add stock in Listings, or star an auction in the admin Auctions tab."
              : "Nothing matches those filters. Turn a chip back on or clear the search."}
          </div>
        )}
        {items.map((l) => (
          <ListingCard
            key={l.key}
            ref={l.key === selectedKey ? selectedRef : undefined}
            listing={l}
            selected={l.key === selectedKey}
            onSelect={() => onSelect(l.key)}
            onHover={(hovering) => onHoverListing(hovering ? l.key : null)}
            onOpenList={onOpenList}
          />
        ))}
      </div>
    </div>
  );
}
