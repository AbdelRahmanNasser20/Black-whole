/**
 * `/api/lotmap/*` — the listing ↔ nearby-customer surface behind `/map`
 * (CRM-R300).
 *
 * The listing key (`lot:<lot_id>` / `fav:<asset_id>/<account_id>`) carries `:`
 * and `/`, so it never goes in the path: every per-listing route takes it as a
 * URL-encoded `?key=` query param. That is the contract with the API
 * (`api/schemas/lotmap.py`) — don't "tidy" it into a path segment.
 *
 * Dev fixture mode: load `/map?mock` on a dev server and every read/write here
 * is served from `lotmap.fixtures.ts` instead of the network, so the page can
 * be built and looked at without the API. `process.env.NODE_ENV !== "production"` folds to
 * `false` in a production build, which makes the branch — and the dynamically
 * imported fixture module — disappear from the bundle.
 */

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api, qs } from "./client";
import type { FavoriteMapList } from "./types";

// ── Types (mirror api/schemas/lotmap.py) ────────────────────────────────────

export type Precision = "exact" | "zip" | "city" | "state";
export type Bucket = "in_ring" | "rough" | "unknown";
export type Pool = "buyer" | "subscriber" | "org";
export type RadiusSource = "query" | "override" | "default" | "widened";

export interface LotMapListing {
  key: string;
  kind: "available" | "favorite";
  lot_id: string | null;
  asset_id: string | null;
  title: string | null;
  city: string | null;
  state: string | null;
  zip: string | null;
  lat: number | null;
  lon: number | null;
  precision: Precision | null;
  quantity: number | null;
  status: string | null;
  image_url: string | null;
  link: string | null;
  /** null for a `role=va` session — render nothing, never "$null". */
  price_per_chair: number | null;
  current_bid: number | null;
  bid_count: number | null;
  ends_at: string | null;
  hours_left: number | null;
  ended: boolean;
  radius_mi: number;
  radius_source: "override" | "default" | "widened";
  radius_override_mi: number | null;
  nearby: {
    buyers_in_ring: number;
    buyers_rough: number;
    chairs_wanted: number;
    subscribers: number;
    orgs: number;
  };
  list_name: string | null;
  list_archived: boolean;
}

export interface MatchItem {
  pool: Pool;
  /** buyer id = api.ident.encode_id(thread_url); subscriber/org = str(row id) */
  id: string;
  name: string | null;
  city: string | null;
  state: string | null;
  lat: number | null;
  lon: number | null;
  precision: string | null;
  geo_source: string | null;
  bucket: Bucket;
  distance_mi: number | null;
  quantity: number | null;
  tier: string | null;
  awaiting_reply: boolean;
  /** last_outreach_at within 14 days — a badge, never a filter. */
  cooldown: boolean;
  last_outreach_at: string | null;
  last_msg_at: string | null;
  thread_url: string | null;
  email: string | null;
  phone: string | null;
  org_type: string | null;
  website: string | null;
  summary: string | null;
  is_favorite: boolean;
}

export interface MatchCounts {
  buyers_in_ring: number;
  buyers_rough: number;
  buyers_unknown: number;
  subscribers: number;
  orgs: number;
  chairs_wanted: number;
}

export interface LotMatches {
  listing: LotMapListing;
  radius_mi: number;
  radius_source: RadiusSource;
  widened_from: number | null;
  in_ring: MatchItem[];
  rough: MatchItem[];
  unknown: MatchItem[];
  counts: MatchCounts;
  /** orgs capped to the nearest 500, unknown to 300 (quantity desc). */
  truncated: { orgs: boolean; unknown: boolean };
}

export interface MatchSettings {
  enabled: boolean;
  default_radius_mi: number;
  widen_steps: number[];
  min_placed_buyers: number;
  recency_days: number;
  min_quantity: number;
  refresh_minutes: number;
  notify: boolean;
}

export interface LotMapListings {
  items: LotMapListing[];
  settings: MatchSettings;
}

export interface BuyerListInfo {
  name: string;
  member_count: number;
  kind: string;
  lot_key: string | null;
  archived_at: string | null;
}

export interface ListMembers {
  name: string;
  items: MatchItem[];
  total: number;
  mapped: number;
  unmapped: number;
}

export interface SaveListResult {
  list_name: string;
  added: number;
  total: number;
}

export interface SweepReport {
  ran: boolean;
  created?: number;
  refreshed?: number;
  archived?: number;
  restored?: number;
  new_members?: number;
  skipped?: number;
  errors?: string[];
}

export interface ListingsOptions {
  includeSoldOut?: boolean;
  includeEnded?: boolean;
}

export interface MatchOptions {
  radius?: number | null;
  pools?: Pool[];
}

// ── Transport (network, or fixtures under ?mock in dev) ─────────────────────

/** True only on a dev server loaded with `?mock`. Folded to `false` in prod. */
export const LOTMAP_MOCK =
  process.env.NODE_ENV !== "production" &&
  typeof window !== "undefined" &&
  new URLSearchParams(window.location.search).has("mock");

type FixtureModule = typeof import("./lotmap.fixtures");
let fixtureLoad: Promise<FixtureModule> | null = null;
function fixtures(): Promise<FixtureModule> {
  if (!fixtureLoad) fixtureLoad = import("./lotmap.fixtures");
  return fixtureLoad;
}

const POOL_PARAM = (pools?: Pool[]) =>
  pools && pools.length ? pools.map((p) => `${p}s`).join(",") : undefined;

async function fetchListings(o: ListingsOptions): Promise<LotMapListings> {
  if (LOTMAP_MOCK) return (await fixtures()).mockListings(o);
  return api.get<LotMapListings>(
    "/lotmap/listings" +
      qs({ include_sold_out: !!o.includeSoldOut, include_ended: !!o.includeEnded })
  );
}

async function fetchMatches(key: string, o: MatchOptions): Promise<LotMatches> {
  if (LOTMAP_MOCK) return (await fixtures()).mockMatches(key, o);
  return api.get<LotMatches>(
    "/lotmap/matches" + qs({ key, radius: o.radius ?? undefined, pools: POOL_PARAM(o.pools) })
  );
}

// ── Queries ────────────────────────────────────────────────────────────────

/** Every listing we can sell from, plus the operator's match settings. */
export function useLotMapListings(o: ListingsOptions = {}) {
  return useQuery({
    queryKey: ["lotmap", "listings", !!o.includeSoldOut, !!o.includeEnded],
    queryFn: () => fetchListings(o),
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  });
}

/**
 * Who is near one listing. `placeholderData` keeps the previous answer on
 * screen while a new radius is in flight, so dragging the slider changes the
 * numbers without blanking the panel.
 */
export function useLotMatches(key: string | null, o: MatchOptions = {}) {
  return useQuery({
    queryKey: ["lotmap", "matches", key, o.radius ?? null, (o.pools ?? []).join(",")],
    queryFn: () => fetchMatches(key!, o),
    enabled: !!key,
    placeholderData: keepPreviousData,
  });
}

export function useBuyerLists(includeArchived = false) {
  return useQuery({
    queryKey: ["lotmap", "buyer-lists", includeArchived],
    queryFn: async () => {
      if (LOTMAP_MOCK) return (await fixtures()).mockBuyerLists(includeArchived);
      return api.get<{ items: BuyerListInfo[] }>(
        "/lotmap/buyer-lists" + qs({ include_archived: includeArchived })
      );
    },
  });
}

export function useListMembersMap(name: string | null) {
  return useQuery({
    queryKey: ["lotmap", "list-members", name],
    enabled: !!name,
    queryFn: async () => {
      if (LOTMAP_MOCK) return (await fixtures()).mockListMembers(name!);
      return api.get<ListMembers>("/lotmap/list-members" + qs({ name: name! }));
    },
  });
}

/**
 * The ⭐ favourite buyers, shaped as list members so the Lists tab has one row
 * renderer. Reads the same `/api/favorites/map` the old map used.
 */
export function useFavoriteBuyers(enabled: boolean) {
  return useQuery({
    queryKey: ["lotmap", "favorite-buyers"],
    enabled,
    queryFn: async () => {
      if (LOTMAP_MOCK) return (await fixtures()).mockFavoriteBuyers();
      const data = await api.get<FavoriteMapList>("/favorites/map");
      return favoritesAsMembers(data);
    },
  });
}

/** `/api/favorites/map` rows → `MatchItem`s (no distance, no bucket maths). */
export function favoritesAsMembers(data: FavoriteMapList): ListMembers {
  const items: MatchItem[] = data.items.map((b) => ({
    pool: "buyer",
    id: b.id,
    name: b.buyer_name,
    city: b.city,
    state: b.state,
    lat: b.lat,
    lon: b.lon,
    precision: b.precision,
    geo_source: null,
    bucket: b.lat != null && b.lon != null ? "in_ring" : "unknown",
    distance_mi: null,
    quantity: b.quantity,
    tier: b.tier,
    awaiting_reply: b.awaiting_reply,
    cooldown: false,
    last_outreach_at: null,
    last_msg_at: null,
    thread_url: b.thread_url,
    email: null,
    phone: null,
    org_type: null,
    website: null,
    summary: b.summary,
    is_favorite: true,
  }));
  return {
    name: "⭐ Favorite buyers",
    items,
    total: data.total,
    mapped: data.mapped,
    unmapped: data.unmapped,
  };
}

export function useMatchSettings() {
  return useQuery({
    queryKey: ["lotmap", "settings"],
    queryFn: async () => {
      if (LOTMAP_MOCK) return (await fixtures()).mockSettings();
      return api.get<MatchSettings>("/lotmap/settings");
    },
  });
}

// ── Mutations ──────────────────────────────────────────────────────────────

/** Every write invalidates the whole `lotmap` tree — counts move together. */
function useLotMapMutation<TArgs, TResult>(fn: (args: TArgs) => Promise<TResult>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["lotmap"] }),
  });
}

/** Pin this listing's own radius (or clear it back to the global default). */
export function useSetLotRadius() {
  return useLotMapMutation(async ({ key, radius }: { key: string; radius: number | null }) => {
    if (LOTMAP_MOCK) return (await fixtures()).mockSetRadius(key, radius);
    return api.put<LotMapListing>("/lotmap/radius" + qs({ key }), { radius_mi: radius });
  });
}

export function useSaveLotList() {
  return useLotMapMutation(async ({ key, radius }: { key: string; radius?: number }) => {
    if (LOTMAP_MOCK) return (await fixtures()).mockSaveList(key, radius);
    return api.post<SaveListResult>("/lotmap/save-list" + qs({ key }), { radius_mi: radius });
  });
}

export interface LocationPatch {
  city?: string | null;
  state?: string | null;
  zip?: string | null;
}

/** Operator-set buyer location (`geo_source='operator'`). 422 = unplaceable. */
export function useSetBuyerLocation() {
  return useLotMapMutation(async ({ id, patch }: { id: string; patch: LocationPatch }) => {
    if (LOTMAP_MOCK) return (await fixtures()).mockSetLocation(id, patch);
    return api.patch<MatchItem>(`/lotmap/buyers/${encodeURIComponent(id)}/location`, patch);
  });
}

export function usePatchMatchSettings() {
  return useLotMapMutation(async (patch: Partial<MatchSettings>) => {
    if (LOTMAP_MOCK) return (await fixtures()).mockPatchSettings(patch);
    return api.patch<MatchSettings>("/lotmap/settings", patch);
  });
}

export function useRunSweep() {
  return useLotMapMutation(async () => {
    if (LOTMAP_MOCK) return (await fixtures()).mockRunSweep();
    return api.post<SweepReport>("/lotmap/run");
  });
}
