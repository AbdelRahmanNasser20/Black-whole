import { useState } from "react";

import type { LotMapListing, LotMatches, MatchItem, MatchSettings, Pool } from "@/api/lotmap";
import { Button } from "@/components/ui/button";
import type { Drive } from "@/lib/routing";
import { cn } from "@/lib/utils";
import { MatchRow } from "./MatchRow";
import { RadiusControl } from "./RadiusControl";
import { SetLocationForm } from "./SetLocationForm";
import { POOL_LABEL } from "./palette";

const POOLS: Pool[] = ["buyer", "subscriber", "org"];

function Section({
  title,
  hint,
  count,
  open,
  onToggle,
  children,
}: {
  title: string;
  hint?: string;
  count: number;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <div>
      <button
        onClick={onToggle}
        className="sticky top-0 z-[1] flex w-full items-center gap-2 border-b bg-card/95 px-3 py-1.5 text-left backdrop-blur"
      >
        <span className={cn("text-[10px] transition-transform", open && "rotate-90")}>▶</span>
        <span className="text-xs font-semibold">{title}</span>
        <span className="tabular text-xs text-muted-foreground">{count}</span>
        {hint && <span className="ml-auto truncate text-[10px] text-muted-foreground">{hint}</span>}
      </button>
      {open && children}
    </div>
  );
}

export interface NearbyPanelProps {
  listing: LotMapListing | null;
  matches: LotMatches | undefined;
  loading: boolean;
  fetching: boolean;
  error: boolean;
  settings: MatchSettings | undefined;
  pools: Pool[];
  onTogglePool: (pool: Pool) => void;
  radius: number;
  onRadius: (miles: number) => void;
  onSaveRadius: () => void;
  onResetRadius: () => void;
  savingRadius: boolean;
  onSaveList: () => void;
  savingList: boolean;
  onOpenList: (name: string) => void;
  selectedMatchId: string | null;
  onSelectMatch: (item: MatchItem) => void;
  onHighlight: (id: string | null) => void;
  driveFor: (id: string) => Drive | null;
  onOpenChat: (id: string) => void;
  onRoute: (item: MatchItem) => void;
}

export function NearbyPanel(props: NearbyPanelProps) {
  const {
    listing,
    matches,
    loading,
    fetching,
    error,
    settings,
    pools,
    onTogglePool,
    radius,
    onRadius,
    onSaveRadius,
    onResetRadius,
    savingRadius,
    onSaveList,
    savingList,
    onOpenList,
    selectedMatchId,
    onSelectMatch,
    onHighlight,
    driveFor,
    onOpenChat,
    onRoute,
  } = props;

  const [open, setOpen] = useState({ in_ring: true, rough: false, unknown: false });
  const [editing, setEditing] = useState<string | null>(null);

  if (!listing) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
        <span className="text-2xl">📍</span>
        <p className="text-sm font-medium">Pick a listing to see who's near it</p>
        <p className="max-w-[16rem] text-xs text-muted-foreground">
          Every lot carries its own radius. Choose one on the left and this panel fills with the
          buyers, subscribers and organisations inside it.
        </p>
      </div>
    );
  }

  const place = [listing.city, listing.state].filter(Boolean).join(", ");
  const counts = matches?.counts;
  const rows = (items: MatchItem[], allowSetLocation: boolean) =>
    items.map((item) => (
      <div key={`${item.pool}:${item.id}`}>
        <MatchRow
          item={item}
          selected={selectedMatchId === item.id}
          drive={driveFor(item.id)}
          onSelect={() => onSelectMatch(item)}
          onHover={(hovering) => onHighlight(hovering ? item.id : null)}
          onOpenChat={onOpenChat}
          onRoute={item.lat != null ? () => onRoute(item) : undefined}
          onSetLocation={
            allowSetLocation && item.pool === "buyer"
              ? () => setEditing(editing === item.id ? null : item.id)
              : undefined
          }
        />
        {editing === item.id && (
          <SetLocationForm item={item} onDone={() => setEditing(null)} />
        )}
      </div>
    ));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="border-b px-3 py-2">
        <div className="truncate text-sm font-semibold" title={listing.title ?? undefined}>
          {listing.kind === "favorite" ? "⭐ " : "🪑 "}
          {listing.title ?? listing.lot_id ?? listing.asset_id}
        </div>
        <div className="mt-0.5 text-[11px] text-muted-foreground">
          {place || "location unknown"}
          {listing.precision && listing.precision !== "exact" && (
            <> · pinned by {listing.precision}, so the ring is approximate</>
          )}
        </div>
        {counts && (
          <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 text-xs">
            <span className="font-semibold">
              <span className="tabular">{counts.buyers_in_ring}</span> buyers
            </span>
            <span className="text-muted-foreground">
              <span className="tabular">{counts.chairs_wanted.toLocaleString()}</span> chairs wanted
            </span>
            <span className="text-muted-foreground">
              <span className="tabular">{counts.orgs.toLocaleString()}</span> orgs
            </span>
            <span className="text-muted-foreground">
              <span className="tabular">{counts.subscribers}</span> subs
            </span>
          </div>
        )}
      </div>

      <RadiusControl
        value={radius}
        onChange={onRadius}
        settings={settings}
        source={matches?.radius_source ?? "default"}
        widenedFrom={matches?.widened_from ?? null}
        override={listing.radius_override_mi}
        onSave={onSaveRadius}
        onReset={onResetRadius}
        saving={savingRadius}
      />

      <div className="flex items-center gap-1 border-b px-3 py-1.5">
        {POOLS.map((p) => (
          <button
            key={p}
            onClick={() => onTogglePool(p)}
            aria-pressed={pools.includes(p)}
            className={cn(
              "rounded-full border px-2 py-0.5 text-[11px] transition-colors",
              pools.includes(p)
                ? "border-primary/60 bg-primary/15"
                : "border-transparent text-muted-foreground hover:bg-accent"
            )}
          >
            {POOL_LABEL[p]}
          </button>
        ))}
        {fetching && <span className="ml-auto text-[10px] text-muted-foreground">updating…</span>}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && (
          <div className="p-4 text-sm">
            <p className="font-medium">Couldn't load who's nearby</p>
            <p className="mt-1 text-xs text-muted-foreground">
              The match service didn't answer. The radius and the map still work.
            </p>
          </div>
        )}
        {loading && !matches && (
          <div className="space-y-2 p-3">
            {[0, 1, 2, 3, 4].map((i) => (
              <div key={i} className="h-6 animate-pulse rounded bg-muted" />
            ))}
          </div>
        )}
        {matches && (
          <>
            <Section
              title="In ring"
              hint={matches.truncated.orgs ? "nearest 500 orgs shown" : "nearest first"}
              count={matches.in_ring.length}
              open={open.in_ring}
              onToggle={() => setOpen((o) => ({ ...o, in_ring: !o.in_ring }))}
            >
              {matches.in_ring.length === 0 ? (
                <p className="px-3 py-3 text-xs text-muted-foreground">
                  Nobody placed inside {radius} mi. Widen the radius, or set locations on the
                  unknown group below.
                </p>
              ) : (
                rows(matches.in_ring, false)
              )}
            </Section>

            <Section
              title="Same state, rough"
              hint="state-level location only"
              count={matches.rough.length}
              open={open.rough}
              onToggle={() => setOpen((o) => ({ ...o, rough: !o.rough }))}
            >
              {matches.rough.length === 0 ? (
                <p className="px-3 py-3 text-xs text-muted-foreground">
                  No state-only customers for this lot.
                </p>
              ) : (
                rows(matches.rough, true)
              )}
            </Section>

            <Section
              title="Unknown location"
              hint={matches.truncated.unknown ? "top 300 by quantity" : "never silently dropped"}
              count={matches.unknown.length}
              open={open.unknown}
              onToggle={() => setOpen((o) => ({ ...o, unknown: !o.unknown }))}
            >
              {matches.unknown.length === 0 ? (
                <p className="px-3 py-3 text-xs text-muted-foreground">
                  Everyone in the pool has a location.
                </p>
              ) : (
                rows(matches.unknown, true)
              )}
            </Section>
          </>
        )}
      </div>

      <div className="flex items-center gap-1 border-t bg-card px-3 py-2">
        <Button size="sm" className="h-7 text-[11px]" onClick={onSaveList} disabled={savingList}>
          {savingList ? "Saving…" : "Save as list"}
        </Button>
        {listing.list_name && (
          <Button
            size="sm"
            variant="ghost"
            className="h-7 max-w-[11rem] truncate text-[11px]"
            onClick={() => onOpenList(listing.list_name!)}
          >
            Open list{listing.list_archived ? " (archived)" : ""}
          </Button>
        )}
        <span className="ml-auto text-[10px] text-muted-foreground">buyers only</span>
      </div>
    </div>
  );
}
