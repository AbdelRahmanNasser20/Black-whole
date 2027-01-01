/**
 * `/map` — listing-first lot ↔ buyer map (CRM-R300).
 *
 * Three panes: the listing rail, the map, and nearby/lists. The two outer
 * panes collapse to nothing (chevron, or `[` and `]`) so the map can go
 * full-bleed. This file is the shell — it owns selection, the radius draft and
 * the camera, and hands everything else to `components/lotmap/*`.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Layers, Users } from "lucide-react";
import { toast } from "sonner";

import { useDriveRoute, useDriveTable } from "@/api/hooks";
import {
  useBuyerLists,
  useFavoriteBuyers,
  useListMembersMap,
  useLotMapListings,
  useLotMatches,
  useMatchSettings,
  useSaveLotList,
  useSetLotRadius,
  type MatchItem,
} from "@/api/lotmap";
import { ErrorBoundary } from "@/components/common/ErrorBoundary";
import { useChatPanel } from "@/components/chat/ChatPanel";
import { useTheme } from "@/components/theme-provider";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { ListingRail } from "@/components/lotmap/ListingRail";
import { ListsPanel, FAVORITES_LIST } from "@/components/lotmap/ListsPanel";
import { MapCanvas, type CameraCmd, type OriginPin } from "@/components/lotmap/MapCanvas";
import { MoveLotForm } from "@/components/lotmap/MoveLotForm";
import { NearbyPanel } from "@/components/lotmap/NearbyPanel";
import { SettingsPopover } from "@/components/lotmap/SettingsPopover";
import { useLotMapState } from "@/components/lotmap/useLotMapState";
import { boundsOf, ringBounds } from "@/lib/geo";
import { fmtDuration, fmtMiles, type Drive, type LatLon } from "@/lib/routing";
import { useIsMobile } from "@/lib/useMediaQuery";
import { cn } from "@/lib/utils";

/** Slider moves are cheap to draw and expensive to fetch — wait for a pause. */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return settled;
}

const latlon = (o: { lat: number | null; lon: number | null }): LatLon | null =>
  o.lat != null && o.lon != null ? { lat: o.lat, lon: o.lon } : null;

function Stat({ value, label }: { value: number | string; label: string }) {
  return (
    <div className="rounded-lg bg-card/90 px-2.5 py-1 text-center shadow-sm backdrop-blur">
      <div className="tabular text-sm font-bold leading-none">{value}</div>
      <div className="text-[10px] text-muted-foreground">{label}</div>
    </div>
  );
}

function LegendDot({ className, label }: { className: string; label: string }) {
  return (
    <span className="flex items-center gap-1">
      <span className={cn("h-2 w-2 rounded-full", className)} />
      {label}
    </span>
  );
}

export function MapPage() {
  const { prefs, set, selectedKey, selectListing, togglePool } = useLotMapState();
  const { resolvedTheme } = useTheme();
  const isMobile = useIsMobile();
  const { toggle: openChat } = useChatPanel();

  const [query, setQuery] = useState("");
  const [radiusDraft, setRadiusDraft] = useState<number | null>(null);
  const [openList, setOpenList] = useState<string | null>(null);
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const [hoverListingKey, setHoverListingKey] = useState<string | null>(null);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null);
  const [movingLot, setMovingLot] = useState<string | null>(null);
  const [routeDest, setRouteDest] = useState<{ label: string; to: LatLon } | null>(null);
  const [camera, setCamera] = useState<CameraCmd | null>(null);
  const [railSheet, setRailSheet] = useState(false);
  const [panelSheet, setPanelSheet] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [locating, setLocating] = useState(false);
  const nonce = useRef(0);

  const listingsQuery = useLotMapListings({
    includeSoldOut: prefs.includeSoldOut,
    includeEnded: prefs.includeEnded,
  });
  const listings = useMemo(() => listingsQuery.data?.items ?? [], [listingsQuery.data]);
  const settingsQuery = useMatchSettings();
  const settings = listingsQuery.data?.settings ?? settingsQuery.data;

  const listing = useMemo(
    () => listings.find((l) => l.key === selectedKey) ?? null,
    [listings, selectedKey]
  );

  // The radius the ring is drawn at: the draft while dragging, otherwise
  // whatever the server decided (override / default / auto-widened).
  const shownRadius = radiusDraft ?? listing?.radius_mi ?? settings?.default_radius_mi ?? 300;
  const debouncedRadius = useDebounced(radiusDraft, 250);

  const matchesQuery = useLotMatches(selectedKey, {
    radius: debouncedRadius,
    pools: prefs.pools,
  });
  const matches = matchesQuery.data;

  const setRadius = useSetLotRadius();
  const saveList = useSaveLotList();
  const listsQuery = useBuyerLists(showArchived);
  const membersQuery = useListMembersMap(
    openList && openList !== FAVORITES_LIST ? openList : null
  );
  const favoritesQuery = useFavoriteBuyers(openList === FAVORITES_LIST);
  const members = openList === FAVORITES_LIST ? favoritesQuery.data : membersQuery.data;
  /** The Lists tab only takes over the map while it is the tab on screen. */
  const listDriving = prefs.tab === "lists" && openList != null;

  // ── Camera ────────────────────────────────────────────────────────────────

  const flyTo = useCallback((center: LatLon, zoom = 9) => {
    nonce.current += 1;
    setCamera({ nonce: nonce.current, center, zoom });
  }, []);

  // A new selection starts clean.
  useEffect(() => {
    setRadiusDraft(null);
    setSelectedMatchId(null);
  }, [selectedKey]);

  // Frame the whole ring — on selection, and again once a dragged radius
  // settles, so widening the search doesn't leave the ring off screen.
  useEffect(() => {
    if (!listing || listDriving) return;
    const at = latlon(listing);
    if (!at) return;
    const bounds = ringBounds(at.lat, at.lon, shownRadius);
    nonce.current += 1;
    setCamera({ nonce: nonce.current, bounds });
    // Deliberately not `shownRadius`: that changes on every slider tick.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listing?.key, debouncedRadius, listDriving]);

  // ── Origin + driving numbers ──────────────────────────────────────────────

  const origin: OriginPin | null = useMemo(() => {
    if (prefs.origin) return prefs.origin;
    const at = listing ? latlon(listing) : null;
    return at ? { label: listing!.title ?? listing!.key, ...at } : null;
  }, [prefs.origin, listing]);

  // Only the in-ring rows of the selected lot get drive times — one OSRM table
  // call, capped the same way it always was.
  const drivePins = useMemo(() => {
    const rows = (matches?.in_ring ?? []).filter((m) => m.lat != null && m.lon != null).slice(0, 99);
    return rows.map((m) => ({ id: m.id, p: { lat: m.lat!, lon: m.lon! } }));
  }, [matches]);
  const driveQuery = useDriveTable(origin, drivePins.map((x) => x.p));
  const driveFor = useCallback(
    (id: string): Drive | null => {
      const at = drivePins.findIndex((x) => x.id === id);
      return at < 0 ? null : driveQuery.data?.[at] ?? null;
    },
    [drivePins, driveQuery.data]
  );

  const routeQuery = useDriveRoute(origin, routeDest?.to ?? null);
  const route = routeQuery.data ?? null;

  // ── Actions ───────────────────────────────────────────────────────────────

  const selectMatch = (item: MatchItem) => {
    setSelectedMatchId(item.id);
    const at = latlon(item);
    if (at) flyTo(at, 8);
  };

  const onSelectListing = (key: string) => {
    selectListing(key);
    setOpenList(null);
    if (isMobile) setRailSheet(false);
  };

  const openListByName = (name: string | null) => {
    setOpenList(name);
    if (name) set("tab", "lists");
  };

  const jumpToListing = (lotKey: string) => {
    selectListing(lotKey);
    setOpenList(null);
    set("tab", "nearby");
  };

  const saveRadius = async () => {
    if (!listing) return;
    await setRadius.mutateAsync({ key: listing.key, radius: shownRadius });
    setRadiusDraft(null);
    toast.success(`${listing.title ?? "Lot"} now searches ${shownRadius} mi`);
  };

  const resetRadius = async () => {
    if (!listing) return;
    await setRadius.mutateAsync({ key: listing.key, radius: null });
    setRadiusDraft(null);
    toast.success("Back to the global default");
  };

  const doSaveList = async () => {
    if (!listing) return;
    try {
      const res = await saveList.mutateAsync({ key: listing.key, radius: shownRadius });
      toast.success(`${res.added} added · ${res.total} on "${res.list_name}"`);
      openListByName(res.list_name);
    } catch (e) {
      toast.error(e instanceof Error ? e.message.replace(/^\d+:\s*/, "") : "Couldn't save the list");
    }
  };

  const useMyLocation = () => {
    if (!navigator.geolocation) return;
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        set("origin", {
          label: "my location",
          lat: pos.coords.latitude,
          lon: pos.coords.longitude,
        });
        setLocating(false);
      },
      () => setLocating(false),
      { maximumAge: 60_000, timeout: 10_000 }
    );
  };

  // `[` and `]` hide the outer panes; ignored while typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el?.isContentEditable) return;
      if (e.key === "[") set("railCollapsed", !prefs.railCollapsed);
      else if (e.key === "]") set("panelCollapsed", !prefs.panelCollapsed);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [prefs.railCollapsed, prefs.panelCollapsed, set]);

  // ── Map data ──────────────────────────────────────────────────────────────

  const mapMatches = useMemo(
    () => (listDriving ? [] : [...(matches?.in_ring ?? []), ...(matches?.rough ?? [])]),
    [matches, listDriving]
  );
  const mapMembers = useMemo(
    () => (listDriving ? members?.items ?? [] : []),
    [listDriving, members]
  );
  const ring = useMemo(() => {
    const at = listing ? latlon(listing) : null;
    return at && !listDriving ? { lat: at.lat, lon: at.lon, miles: shownRadius } : null;
  }, [listing, shownRadius, listDriving]);

  // An opened list takes the camera too — otherwise its members land off screen.
  useEffect(() => {
    if (!listDriving) return;
    const pins = mapMembers
      .map((m) => latlon(m))
      .filter((p): p is LatLon => p !== null);
    const bounds = boundsOf(pins, 40);
    if (!bounds) return;
    nonce.current += 1;
    setCamera({ nonce: nonce.current, bounds });
  }, [listDriving, mapMembers]);

  const movingListing = movingLot ? listings.find((l) => l.lot_id === movingLot) ?? null : null;

  // ── Panes ─────────────────────────────────────────────────────────────────

  const rail = (
    <ListingRail
      listings={listings}
      loading={listingsQuery.isLoading}
      error={listingsQuery.isError}
      query={query}
      onQuery={setQuery}
      prefs={prefs}
      set={set}
      selectedKey={selectedKey}
      onSelect={onSelectListing}
      onHoverListing={setHoverListingKey}
      onOpenList={openListByName}
    />
  );

  const panel = (
    <div className="flex h-full min-h-0 flex-col bg-card">
      <div className="flex shrink-0 items-center gap-1 border-b px-2 py-1.5">
        {(["nearby", "lists"] as const).map((t) => (
          <button
            key={t}
            onClick={() => set("tab", t)}
            className={cn(
              "rounded px-2 py-1 text-xs font-medium capitalize transition-colors",
              prefs.tab === t ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:bg-accent/50"
            )}
          >
            {t}
          </button>
        ))}
        {openList && prefs.tab === "lists" && (
          <span className="ml-auto truncate text-[10px] text-muted-foreground">
            list is driving the map
          </span>
        )}
      </div>
      <div className="min-h-0 flex-1">
        {prefs.tab === "nearby" ? (
          <NearbyPanel
            listing={listing}
            matches={matches}
            loading={matchesQuery.isLoading}
            fetching={matchesQuery.isFetching}
            error={matchesQuery.isError}
            settings={settings}
            pools={prefs.pools}
            onTogglePool={togglePool}
            radius={shownRadius}
            onRadius={setRadiusDraft}
            onSaveRadius={saveRadius}
            onResetRadius={resetRadius}
            savingRadius={setRadius.isPending}
            onSaveList={doSaveList}
            savingList={saveList.isPending}
            onOpenList={openListByName}
            selectedMatchId={selectedMatchId}
            onSelectMatch={selectMatch}
            onHighlight={setHighlightId}
            driveFor={driveFor}
            onOpenChat={openChat}
            onRoute={(item) =>
              setRouteDest({ label: item.name ?? "customer", to: { lat: item.lat!, lon: item.lon! } })
            }
          />
        ) : (
          <ListsPanel
            lists={listsQuery.data?.items}
            loading={listsQuery.isLoading}
            error={listsQuery.isError}
            includeArchived={showArchived}
            onIncludeArchived={setShowArchived}
            openList={openList}
            onOpenList={setOpenList}
            members={members}
            membersLoading={membersQuery.isLoading || favoritesQuery.isLoading}
            selectedMatchId={selectedMatchId}
            onSelectMatch={selectMatch}
            onHighlight={setHighlightId}
            onOpenChat={openChat}
            onJumpToListing={jumpToListing}
          />
        )}
      </div>
    </div>
  );

  return (
    <div className="flex h-full min-h-0">
      {!isMobile && (
        <aside
          className={cn(
            "shrink-0 overflow-hidden border-r transition-[width] duration-200",
            prefs.railCollapsed ? "w-0" : "w-[21rem]"
          )}
        >
          <div className="relative h-full w-[21rem]">
            {rail}
            <button
              onClick={() => set("railCollapsed", true)}
              title="Hide the listings ( [ )"
              className="absolute right-0 top-1/2 z-[420] -translate-y-1/2 rounded-l border border-r-0 bg-card px-0.5 py-3 text-muted-foreground shadow hover:text-foreground"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
          </div>
        </aside>
      )}

      {/* Mobile: both panes are drawers over a full-width map. */}
      <Sheet open={railSheet} onOpenChange={setRailSheet}>
        <SheetContent side="left" className="flex w-[21rem] max-w-[88vw] flex-col p-0">
          <SheetTitle className="sr-only">Listings</SheetTitle>
          {rail}
        </SheetContent>
      </Sheet>
      <Sheet open={panelSheet} onOpenChange={setPanelSheet}>
        <SheetContent side="right" className="flex w-[23rem] max-w-[88vw] flex-col p-0">
          <SheetTitle className="sr-only">Nearby customers</SheetTitle>
          {panel}
        </SheetContent>
      </Sheet>

      <section className="relative isolate min-h-0 min-w-0 flex-1">
        <ErrorBoundary label="map">
          <MapCanvas
            dark={resolvedTheme === "dark"}
            listings={listings}
            selectedKey={selectedKey}
            onSelectListing={onSelectListing}
            ring={ring}
            matches={mapMatches}
            members={mapMembers}
            highlightId={highlightId}
            hoverListingKey={hoverListingKey}
            onHighlight={setHighlightId}
            camera={camera}
            route={route}
            origin={origin}
            onOpenChat={openChat}
            onSetOrigin={(pin) => set("origin", pin)}
            onRoute={(_key, label, to) => setRouteDest({ label, to })}
            onMoveLot={setMovingLot}
          />
        </ErrorBoundary>

        {/* Collapsed panes leave a slim tab on the map edge. */}
        {!isMobile && prefs.railCollapsed && (
          <button
            onClick={() => set("railCollapsed", false)}
            title="Show the listings ( [ )"
            className="absolute left-0 top-1/2 z-[420] -translate-y-1/2 rounded-r border border-l-0 bg-card px-0.5 py-4 shadow hover:bg-accent"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        )}
        {!isMobile && prefs.panelCollapsed && (
          <button
            onClick={() => set("panelCollapsed", false)}
            title="Show nearby customers ( ] )"
            className="absolute right-0 top-1/2 z-[420] -translate-y-1/2 rounded-l border border-r-0 bg-card px-0.5 py-4 shadow hover:bg-accent"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
        )}

        {/* Mobile: one pair of buttons at the bottom, clear of the map's own
            controls at the top-right and the scale bar at the bottom-left. */}
        {isMobile && (
          <div className="absolute bottom-9 left-1/2 z-[420] flex -translate-x-1/2 gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setRailSheet(true)}
              className="gap-1.5 shadow-lg"
            >
              <Layers className="h-4 w-4" />
              Lots
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setPanelSheet(true)}
              className="gap-1.5 shadow-lg"
            >
              <Users className="h-4 w-4" />
              Nearby
            </Button>
          </div>
        )}

        <div className="pointer-events-none absolute left-1/2 top-3 z-[410] flex max-w-[min(28rem,70%)] -translate-x-1/2 flex-col items-center gap-1">
          <div className="flex gap-1.5">
            {listDriving && members ? (
              <>
                <Stat value={members.total} label="in this list" />
                <Stat value={members.mapped} label="on the map" />
                {members.unmapped > 0 && <Stat value={members.unmapped} label="no location" />}
              </>
            ) : (
              matches?.counts && (
                <>
                  <Stat value={matches.counts.buyers_in_ring} label="buyers" />
                  <Stat
                    value={matches.counts.chairs_wanted.toLocaleString()}
                    label="chairs wanted"
                  />
                  <Stat value={matches.counts.orgs.toLocaleString()} label="orgs" />
                </>
              )
            )}
          </div>
          {!listDriving && listing?.precision && listing.precision !== "exact" && (
            <span className="truncate rounded-full bg-card/90 px-2.5 py-0.5 text-[10px] text-muted-foreground shadow backdrop-blur">
              {listing.city ?? "This lot"} is pinned by {listing.precision} — the ring is
              approximate
            </span>
          )}
        </div>

        <div className="absolute right-3 top-3 z-[410] flex flex-col items-end gap-1.5">
          <SettingsPopover />
          <button
            onClick={useMyLocation}
            disabled={locating}
            title="Measure distances from where I am"
            className="rounded-lg bg-card/90 px-2 py-1 text-xs shadow-md backdrop-blur hover:bg-accent disabled:opacity-50"
          >
            {locating ? "…" : "🧭"}
          </button>
        </div>

        <div className="pointer-events-none absolute bottom-3 left-1/2 z-[410] hidden -translate-x-1/2 items-center gap-3 whitespace-nowrap rounded-full bg-card/90 px-3 py-1 text-[10px] text-muted-foreground shadow backdrop-blur md:flex">
          <LegendDot className="bg-emerald-600 dark:bg-emerald-500" label="our lots" />
          <LegendDot className="bg-amber-600 dark:bg-amber-400" label="⭐ auctions" />
          <LegendDot className="bg-sky-500" label="buyers" />
          <LegendDot className="bg-violet-500" label="subscribers" />
          <LegendDot className="bg-slate-400" label="orgs" />
        </div>

        {movingListing && (
          <div className="absolute left-1/2 top-16 z-[430] w-72 -translate-x-1/2">
            <MoveLotForm listing={movingListing} onDone={() => setMovingLot(null)} />
          </div>
        )}

        {routeDest && origin && (
          <div className="absolute bottom-12 left-1/2 z-[420] flex -translate-x-1/2 items-center gap-2 rounded-lg bg-card/95 px-3 py-1.5 text-xs shadow-md backdrop-blur">
            <span className="truncate">
              🚗 <b>{origin.label}</b> → <b>{routeDest.label}</b>
            </span>
            <span className="tabular whitespace-nowrap font-semibold">
              {routeQuery.isFetching
                ? "routing…"
                : route?.distance_m != null
                  ? `${fmtMiles(route.distance_m / 1609.344)} · ${fmtDuration(route.duration_s)}`
                  : routeQuery.isError
                    ? "no road route"
                    : ""}
            </span>
            <button
              onClick={() => setRouteDest(null)}
              className="rounded px-1 hover:bg-accent"
              title="Clear the route"
            >
              ✕
            </button>
          </div>
        )}
      </section>

      {!isMobile && (
        <aside
          className={cn(
            "shrink-0 overflow-hidden border-l transition-[width] duration-200",
            prefs.panelCollapsed ? "w-0" : "w-[23rem]"
          )}
        >
          <div className="relative h-full w-[23rem]">
            {panel}
            <button
              onClick={() => set("panelCollapsed", true)}
              title="Hide nearby customers ( ] )"
              className="absolute left-0 top-1/2 z-[420] -translate-y-1/2 rounded-r border border-l-0 bg-card px-0.5 py-3 text-muted-foreground shadow hover:text-foreground"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </aside>
      )}
    </div>
  );
}
