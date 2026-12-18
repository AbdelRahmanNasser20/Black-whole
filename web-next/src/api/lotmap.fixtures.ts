/**
 * Dev-only fixtures for `/map?mock` — a whole plausible dataset with no API.
 *
 * Reached only through `lotmap.ts`, and only behind `process.env.NODE_ENV !== "production"`, so
 * a production build tree-shakes this module away entirely (verify with
 * `grep -ri fixture web/dist/assets` after `npm run build`).
 *
 * The matcher below is a faithful copy of the server's rules
 * (`api/services/lot_match.py::classify` / `effective_radius`) so the slider,
 * the buckets and the counts behave exactly as they will against the real API.
 */

import { haversineMiles } from "@/lib/routing";
import type {
  BuyerListInfo,
  ListMembers,
  ListingsOptions,
  LotMapListing,
  LotMapListings,
  LotMatches,
  MatchItem,
  MatchOptions,
  MatchSettings,
  Pool,
  Precision,
  SaveListResult,
  SweepReport,
  LocationPatch,
} from "./lotmap";

// ── A tiny deterministic PRNG so every reload shows the same map ────────────

function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

interface Place {
  city: string;
  state: string;
  lat: number;
  lon: number;
}

/** Enough of the country that a 300-mi ring always has something in it. */
const PLACES: Place[] = [
  { city: "Phoenix", state: "AZ", lat: 33.448, lon: -112.074 },
  { city: "Tucson", state: "AZ", lat: 32.222, lon: -110.974 },
  { city: "Mesa", state: "AZ", lat: 33.415, lon: -111.831 },
  { city: "Las Vegas", state: "NV", lat: 36.17, lon: -115.139 },
  { city: "Albuquerque", state: "NM", lat: 35.084, lon: -106.65 },
  { city: "Los Angeles", state: "CA", lat: 34.052, lon: -118.244 },
  { city: "San Diego", state: "CA", lat: 32.716, lon: -117.161 },
  { city: "Fresno", state: "CA", lat: 36.738, lon: -119.787 },
  { city: "Sacramento", state: "CA", lat: 38.582, lon: -121.494 },
  { city: "Boise", state: "ID", lat: 43.615, lon: -116.202 },
  { city: "Nampa", state: "ID", lat: 43.54, lon: -116.563 },
  { city: "Salt Lake City", state: "UT", lat: 40.761, lon: -111.891 },
  { city: "Denver", state: "CO", lat: 39.739, lon: -104.99 },
  { city: "Colorado Springs", state: "CO", lat: 38.834, lon: -104.821 },
  { city: "Portland", state: "OR", lat: 45.512, lon: -122.658 },
  { city: "Seattle", state: "WA", lat: 47.606, lon: -122.332 },
  { city: "Spokane", state: "WA", lat: 47.659, lon: -117.425 },
  { city: "Dallas", state: "TX", lat: 32.777, lon: -96.797 },
  { city: "Houston", state: "TX", lat: 29.76, lon: -95.369 },
  { city: "Austin", state: "TX", lat: 30.267, lon: -97.743 },
  { city: "San Antonio", state: "TX", lat: 29.424, lon: -98.494 },
  { city: "Oklahoma City", state: "OK", lat: 35.468, lon: -97.521 },
  { city: "Kansas City", state: "MO", lat: 39.1, lon: -94.579 },
  { city: "St. Louis", state: "MO", lat: 38.627, lon: -90.199 },
  { city: "Memphis", state: "TN", lat: 35.149, lon: -90.049 },
  { city: "Nashville", state: "TN", lat: 36.163, lon: -86.781 },
  { city: "Knoxville", state: "TN", lat: 35.96, lon: -83.921 },
  { city: "Atlanta", state: "GA", lat: 33.749, lon: -84.388 },
  { city: "Marietta", state: "GA", lat: 33.953, lon: -84.55 },
  { city: "Macon", state: "GA", lat: 32.841, lon: -83.632 },
  { city: "Savannah", state: "GA", lat: 32.081, lon: -81.091 },
  { city: "Birmingham", state: "AL", lat: 33.521, lon: -86.802 },
  { city: "Jackson", state: "MS", lat: 32.299, lon: -90.185 },
  { city: "Columbus", state: "MS", lat: 33.496, lon: -88.427 },
  { city: "New Orleans", state: "LA", lat: 29.951, lon: -90.072 },
  { city: "Orlando", state: "FL", lat: 28.538, lon: -81.379 },
  { city: "Tampa", state: "FL", lat: 27.951, lon: -82.457 },
  { city: "Miami", state: "FL", lat: 25.762, lon: -80.192 },
  { city: "Jacksonville", state: "FL", lat: 30.332, lon: -81.656 },
  { city: "Charlotte", state: "NC", lat: 35.227, lon: -80.843 },
  { city: "Raleigh", state: "NC", lat: 35.779, lon: -78.638 },
  { city: "Greenville", state: "SC", lat: 34.853, lon: -82.394 },
  { city: "Columbia", state: "SC", lat: 34.001, lon: -81.035 },
  { city: "Richmond", state: "VA", lat: 37.541, lon: -77.436 },
  { city: "Norfolk", state: "VA", lat: 36.851, lon: -76.286 },
  { city: "Washington", state: "DC", lat: 38.907, lon: -77.037 },
  { city: "Baltimore", state: "MD", lat: 39.29, lon: -76.612 },
  { city: "Philadelphia", state: "PA", lat: 39.953, lon: -75.165 },
  { city: "Pittsburgh", state: "PA", lat: 40.441, lon: -79.996 },
  { city: "Newark", state: "NJ", lat: 40.736, lon: -74.172 },
  { city: "Brooklyn", state: "NY", lat: 40.678, lon: -73.944 },
  { city: "Buffalo", state: "NY", lat: 42.886, lon: -78.878 },
  { city: "Hartford", state: "CT", lat: 41.764, lon: -72.685 },
  { city: "Boston", state: "MA", lat: 42.36, lon: -71.058 },
  { city: "Cleveland", state: "OH", lat: 41.505, lon: -81.681 },
  { city: "Columbus", state: "OH", lat: 39.961, lon: -82.999 },
  { city: "Cincinnati", state: "OH", lat: 39.103, lon: -84.512 },
  { city: "Detroit", state: "MI", lat: 42.331, lon: -83.046 },
  { city: "Grand Rapids", state: "MI", lat: 42.963, lon: -85.668 },
  { city: "Indianapolis", state: "IN", lat: 39.768, lon: -86.158 },
  { city: "Chicago", state: "IL", lat: 41.878, lon: -87.63 },
  { city: "Milwaukee", state: "WI", lat: 43.039, lon: -87.906 },
  { city: "Minneapolis", state: "MN", lat: 44.978, lon: -93.265 },
  { city: "Des Moines", state: "IA", lat: 41.587, lon: -93.625 },
  { city: "Omaha", state: "NE", lat: 41.257, lon: -95.995 },
  { city: "Louisville", state: "KY", lat: 38.253, lon: -85.758 },
  { city: "Little Rock", state: "AR", lat: 34.746, lon: -92.29 },
];

/** Mean of the places in a state — the same idea as the API's state centroid. */
const STATE_CENTROID: Record<string, { lat: number; lon: number }> = (() => {
  const acc: Record<string, { lat: number; lon: number; n: number }> = {};
  for (const p of PLACES) {
    const a = (acc[p.state] ??= { lat: 0, lon: 0, n: 0 });
    a.lat += p.lat;
    a.lon += p.lon;
    a.n += 1;
  }
  return Object.fromEntries(
    Object.entries(acc).map(([st, a]) => [st, { lat: a.lat / a.n, lon: a.lon / a.n }])
  );
})();

// ── Listings ───────────────────────────────────────────────────────────────

interface Seed {
  key: string;
  kind: "available" | "favorite";
  title: string;
  place: string;
  zip: string;
  quantity: number;
  status: string;
  price?: number;
  bid?: number;
  bids?: number;
  hours?: number;
}

const LISTING_SEEDS: Seed[] = [
  { key: "lot:BOI-600", kind: "available", title: "1,300 grey MTS 600 banquet chairs", place: "Boise", zip: "83709", quantity: 1300, status: "available", price: 14 },
  { key: "lot:PHX-FAL", kind: "available", title: "740 Falcon stack chairs, black", place: "Phoenix", zip: "85054", quantity: 740, status: "available", price: 16 },
  { key: "lot:ATL-BQT", kind: "available", title: "420 burgundy banquet chairs + 30 tables", place: "Marietta", zip: "30060", quantity: 420, status: "available", price: 18 },
  { key: "lot:DFW-STK", kind: "available", title: "260 Virco stack chairs, navy", place: "Dallas", zip: "75201", quantity: 260, status: "available", price: 15 },
  { key: "lot:CLE-CHR", kind: "available", title: "180 padded folding chairs, ivory", place: "Cleveland", zip: "44113", quantity: 180, status: "available", price: 12 },
  { key: "lot:ORL-HTL", kind: "available", title: "95 hotel ballroom chairs, gold frame", place: "Orlando", zip: "32801", quantity: 95, status: "available", price: 22 },
  { key: "lot:SLC-CAF", kind: "available", title: "310 cafeteria chairs, mixed colours", place: "Salt Lake City", zip: "84101", quantity: 310, status: "available", price: 9 },
  { key: "lot:MEM-OLD", kind: "available", title: "540 church sanctuary chairs, red", place: "Memphis", zip: "38103", quantity: 540, status: "sold_out", price: 11 },
  { key: "fav:56/9685", kind: "favorite", title: "Surplus banquet chairs — 900 ct", place: "Pittsburgh", zip: "15219", quantity: 900, status: "active", bid: 1250, bids: 7, hours: 39 },
  { key: "fav:118/4412", kind: "favorite", title: "School auditorium seating — 1,100 ct", place: "Columbus", zip: "43215", quantity: 1100, status: "active", bid: 2100, bids: 14, hours: 6 },
  { key: "fav:203/7731", kind: "favorite", title: "Conference centre stack chairs — 480 ct", place: "Kansas City", zip: "64106", quantity: 480, status: "active", bid: 640, bids: 3, hours: 92 },
  { key: "fav:411/2208", kind: "favorite", title: "Civic hall chairs + carts — 350 ct", place: "Spokane", zip: "99201", quantity: 350, status: "active", bid: 410, bids: 2, hours: 0.6 },
  { key: "fav:905/1180", kind: "favorite", title: "County annex chairs — 220 ct", place: "Little Rock", zip: "72201", quantity: 220, status: "closed", bid: 305, bids: 5, hours: -12 },
];

const placeOf = (name: string): Place => PLACES.find((p) => p.city === name) ?? PLACES[0];

function buildListing(seed: Seed): LotMapListing {
  const p = placeOf(seed.place);
  const ended = seed.kind === "favorite" && (seed.hours ?? 0) <= 0;
  return {
    key: seed.key,
    kind: seed.kind,
    lot_id: seed.kind === "available" ? seed.key.slice(4) : null,
    asset_id: seed.kind === "favorite" ? seed.key.slice(4) : null,
    title: seed.title,
    city: p.city,
    state: p.state,
    zip: seed.zip,
    lat: p.lat,
    lon: p.lon,
    precision: "zip",
    quantity: seed.quantity,
    status: seed.status,
    image_url: null,
    link:
      seed.kind === "favorite"
        ? `https://www.govdeals.com/en/asset/${seed.key.slice(4).replace("/", "/")}`
        : null,
    price_per_chair: seed.price ?? null,
    current_bid: seed.bid ?? null,
    bid_count: seed.bids ?? null,
    ends_at:
      seed.hours != null
        ? new Date(Date.now() + seed.hours * 3600_000).toISOString()
        : null,
    hours_left: seed.hours ?? null,
    ended,
    radius_mi: 300,
    radius_source: "default",
    radius_override_mi: null,
    nearby: { buyers_in_ring: 0, buyers_rough: 0, chairs_wanted: 0, subscribers: 0, orgs: 0 },
    list_name: null,
    list_archived: false,
  };
}

// ── Candidates ─────────────────────────────────────────────────────────────

interface Candidate {
  pool: Pool;
  id: string;
  name: string;
  state: string;
  city: string | null;
  lat: number | null;
  lon: number | null;
  precision: Precision | null;
  quantity: number | null;
  tier: string | null;
  awaiting_reply: boolean;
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
  geo_source: string | null;
}

const FIRST = "James Maria Robert Linda Michael Patricia David Jennifer William Elizabeth Richard Barbara Joseph Susan Thomas Jessica Charles Sarah Chris Karen Daniel Nancy Matthew Lisa Anthony Betty Mark Sandra Donald Ashley Steven Kimberly Paul Emily Andrew Donna Josh Michelle Kenneth Carol Kevin Amanda Brian Melissa George Deborah Tim Stephanie Ronald Rebecca Jason Laura Edward Sharon Jeff Cynthia Ryan Kathleen Jacob Amy Gary Angela Nicholas Shirley Eric Anna Jonathan Ruth Stephen Brenda Larry Pamela Justin Nicole Scott Katherine Brandon Samantha Benjamin Christine Samuel Catherine Gregory Virginia Alex Debra Patrick Rachel Frank Carolyn Raymond Janet Jack Maria Dennis Heather Jerry Diane".split(" ");
const LAST = "Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Hernandez Lopez Gonzalez Wilson Anderson Thomas Taylor Moore Jackson Martin Lee Perez Thompson White Harris Sanchez Clark Ramirez Lewis Robinson Walker Young Allen King Wright Scott Torres Nguyen Hill Flores Green Adams Nelson Baker Hall Rivera Campbell Mitchell Carter Roberts Gomez Phillips Evans Turner Diaz Parker Cruz Edwards Collins Reyes Stewart Morris Morales Murphy Cook Rogers Gutierrez Ortiz Morgan Cooper Peterson Bailey Reed Kelly Howard Ramos Kim Cox Ward Richardson Watson Brooks Chavez Wood James Bennett Gray Mendoza Ruiz Hughes Price Alvarez Castillo Sanders Patel Myers Long Ross Foster Jimenez".split(" ");

const ORG_KINDS = ["church", "school", "banquet_hall", "community_center", "funeral_home", "mosque", "event_venue"];
const ORG_PREFIX = "Grace First Trinity New Hope Mount Zion St. Mary Bethel Calvary Cornerstone Redeemer Living Water Emmanuel Faith Temple Unity Northside Southside Eastview Westgate Riverside Hillcrest Oakwood Pinecrest Maplewood Lakeside Cedar Ridge".split(/(?= [A-Z])/);

function buildCandidates(): Candidate[] {
  const r = rng(20260918);
  const out: Candidate[] = [];
  const pick = <T,>(arr: T[]) => arr[Math.floor(r() * arr.length)];
  const jitter = (v: number, deg: number) => v + (r() - 0.5) * deg;
  const daysAgo = (d: number) => new Date(Date.now() - d * 86400_000).toISOString();

  // ~400 Facebook buyers. Most have a real zip/city; a slice are state-only
  // (the "rough" bucket) and a slice have no location at all ("unknown").
  for (let i = 0; i < 400; i++) {
    const p = pick(PLACES);
    const roll = r();
    const precision: Precision | null = roll < 0.08 ? null : roll < 0.22 ? "state" : roll < 0.6 ? "city" : "zip";
    const located = precision !== null;
    const stateOnly = precision === "state";
    const tierRoll = r();
    const tier = tierRoll < 0.18 ? "hot" : tierRoll < 0.5 ? "warm" : tierRoll < 0.86 ? "cold" : "dead";
    const qty = [10, 12, 20, 24, 30, 40, 50, 60, 80, 100, 120, 150, 200, 250, 300, 400][Math.floor(r() * 16)];
    const outreach = r() < 0.22 ? daysAgo(Math.floor(r() * 40)) : null;
    const center = stateOnly ? STATE_CENTROID[p.state] : p;
    out.push({
      pool: "buyer",
      id: `b${i}`,
      name: `${pick(FIRST)} ${pick(LAST)}`,
      state: p.state,
      city: stateOnly ? null : p.city,
      lat: located ? jitter(center.lat, precision === "zip" ? 0.35 : 0.1) : null,
      lon: located ? jitter(center.lon, precision === "zip" ? 0.35 : 0.1) : null,
      precision,
      quantity: qty,
      tier,
      awaiting_reply: r() < 0.14,
      cooldown: outreach != null && Date.now() - Date.parse(outreach) < 14 * 86400_000,
      last_outreach_at: outreach,
      last_msg_at: daysAgo(Math.floor(r() * 170)),
      thread_url: `https://www.facebook.com/messages/t/${3500000000000 + i * 7919}/`,
      email: null,
      phone: null,
      org_type: null,
      website: null,
      summary: qty >= 100 ? `Wants ${qty} chairs for a hall, asked about delivery.` : null,
      is_favorite: r() < 0.12,
      geo_source: r() < 0.1 ? "operator" : null,
    });
  }

  // A handful of storefront subscribers (the real table has 3 rows today).
  const subs = ["Northgate Events", "Sunrise Catering", "Deacon Hall Rentals", "Verdi Banquets", "Cypress Conference Co."];
  subs.forEach((name, i) => {
    const p = pick(PLACES);
    out.push({
      pool: "subscriber",
      id: `s${i}`,
      name,
      state: p.state,
      city: p.city,
      lat: jitter(p.lat, 0.2),
      lon: jitter(p.lon, 0.2),
      precision: "zip",
      quantity: [60, 120, 250, 400, 900][i],
      tier: null,
      awaiting_reply: false,
      cooldown: false,
      last_outreach_at: null,
      last_msg_at: null,
      thread_url: null,
      email: `hello@${name.toLowerCase().replace(/[^a-z]+/g, "")}.com`,
      phone: null,
      org_type: null,
      website: null,
      summary: null,
      is_favorite: false,
      geo_source: "operator",
    });
  });

  // ~3,000 churches / schools / halls. City precision at best — this is the
  // layer that has to be a clustered GPU circle layer, never DOM markers.
  for (let i = 0; i < 3000; i++) {
    const p = pick(PLACES);
    const kind = pick(ORG_KINDS);
    const name = `${pick(ORG_PREFIX).trim()} ${kind === "school" ? "Academy" : kind === "church" ? "Church" : kind === "mosque" ? "Islamic Center" : "Hall"}`;
    out.push({
      pool: "org",
      id: `o${i}`,
      name,
      state: p.state,
      city: p.city,
      lat: jitter(p.lat, 0.5),
      lon: jitter(p.lon, 0.5),
      precision: "city",
      quantity: null,
      tier: null,
      awaiting_reply: false,
      cooldown: false,
      last_outreach_at: r() < 0.1 ? daysAgo(Math.floor(r() * 60)) : null,
      last_msg_at: null,
      thread_url: null,
      email: `office@${name.toLowerCase().replace(/[^a-z]+/g, "")}.org`,
      phone: `(${200 + Math.floor(r() * 700)}) 555-${String(1000 + Math.floor(r() * 8999))}`,
      org_type: kind,
      website: null,
      summary: null,
      is_favorite: false,
      geo_source: null,
    });
  }
  return out;
}

// ── Mutable fixture state (so the writes visibly do something) ──────────────

const listings: LotMapListing[] = LISTING_SEEDS.map(buildListing);
const candidates: Candidate[] = buildCandidates();
let settings: MatchSettings = {
  enabled: true,
  default_radius_mi: 300,
  widen_steps: [450, 600],
  min_placed_buyers: 15,
  recency_days: 180,
  min_quantity: 10,
  refresh_minutes: 360,
  notify: true,
};

const savedLists: BuyerListInfo[] = [
  { name: "📍 1,300 grey MTS 600 banquet chairs — Boise, ID · BOI-600", member_count: 0, kind: "list", lot_key: "lot:BOI-600", archived_at: null },
  { name: "📍 740 Falcon stack chairs, black — Phoenix, AZ · PHX-FAL", member_count: 0, kind: "list", lot_key: "lot:PHX-FAL", archived_at: null },
  { name: "🪑 100+ buyers last 8 mo — ranked 09-03", member_count: 202, kind: "list", lot_key: null, archived_at: null },
  { name: "ATL pickup shortlist", member_count: 73, kind: "channel", lot_key: null, archived_at: null },
  { name: "📍 540 church sanctuary chairs, red — Memphis, TN · MEM-OLD", member_count: 61, kind: "list", lot_key: "lot:MEM-OLD", archived_at: "2026-09-02T18:20:00Z" },
];
listings.find((l) => l.key === "lot:BOI-600")!.list_name = savedLists[0].name;
listings.find((l) => l.key === "lot:PHX-FAL")!.list_name = savedLists[1].name;
const memLot = listings.find((l) => l.key === "lot:MEM-OLD")!;
memLot.list_name = savedLists[4].name;
memLot.list_archived = true;

// ── The matcher (mirrors api/services/lot_match.py) ─────────────────────────

const DAY = 86400_000;

function classify(
  c: Candidate,
  lot: LotMapListing,
  radius: number
): { bucket: MatchItem["bucket"] | null; distance: number | null } {
  const placed = c.lat != null && c.lon != null && c.precision != null;
  if (!placed) return { bucket: c.pool === "org" ? null : "unknown", distance: null };
  const lotPlaced = lot.lat != null && lot.lon != null;
  if (!lotPlaced) {
    if (c.pool === "org") return { bucket: null, distance: null };
    return c.state === lot.state ? { bucket: "rough", distance: null } : { bucket: null, distance: null };
  }
  const distance = haversineMiles(
    { lat: lot.lat!, lon: lot.lon! },
    { lat: c.lat!, lon: c.lon! }
  );
  if (c.precision === "state") {
    const near = radius <= 0 || distance <= radius || c.state === lot.state;
    return near ? { bucket: "rough", distance } : { bucket: null, distance };
  }
  return radius <= 0 || distance <= radius
    ? { bucket: "in_ring", distance }
    : { bucket: null, distance };
}

const toItem = (c: Candidate, bucket: MatchItem["bucket"], distance: number | null): MatchItem => ({
  pool: c.pool,
  id: c.id,
  name: c.name,
  city: c.city,
  state: c.state,
  lat: c.lat,
  lon: c.lon,
  precision: c.precision,
  geo_source: c.geo_source,
  bucket,
  distance_mi: distance == null ? null : Math.round(distance * 10) / 10,
  quantity: c.quantity,
  tier: c.tier,
  awaiting_reply: c.awaiting_reply,
  cooldown: c.last_outreach_at != null && Date.now() - Date.parse(c.last_outreach_at) < 14 * DAY,
  last_outreach_at: c.last_outreach_at,
  last_msg_at: c.last_msg_at,
  thread_url: c.thread_url,
  email: c.email,
  phone: c.phone,
  org_type: c.org_type,
  website: c.website,
  summary: c.summary,
  is_favorite: c.is_favorite,
});

function poolsWanted(pools?: Pool[]): Set<Pool> {
  return new Set<Pool>(pools && pools.length ? pools : ["buyer", "subscriber", "org"]);
}

function inRingBuyers(lot: LotMapListing, radius: number): number {
  let n = 0;
  for (const c of candidates) {
    if (c.pool !== "buyer") continue;
    if (classify(c, lot, radius).bucket === "in_ring") n++;
  }
  return n;
}

/** `(radius, source, widened_from)` — requested wins, then override, then auto-widen. */
function effectiveRadius(
  lot: LotMapListing,
  requested?: number | null
): { radius: number; source: LotMatches["radius_source"]; widened_from: number | null } {
  if (requested != null) return { radius: requested, source: "query", widened_from: null };
  if (lot.radius_override_mi != null)
    return { radius: lot.radius_override_mi, source: "override", widened_from: null };
  const base = settings.default_radius_mi;
  let radius = base;
  if (inRingBuyers(lot, radius) < settings.min_placed_buyers) {
    for (const step of settings.widen_steps) {
      radius = step;
      if (inRingBuyers(lot, radius) >= settings.min_placed_buyers) break;
    }
    return { radius, source: "widened", widened_from: base };
  }
  return { radius, source: "default", widened_from: null };
}

function matchFor(lot: LotMapListing, radius: number, pools: Set<Pool>) {
  const in_ring: MatchItem[] = [];
  const rough: MatchItem[] = [];
  const unknown: MatchItem[] = [];
  const counts = {
    buyers_in_ring: 0,
    buyers_rough: 0,
    buyers_unknown: 0,
    subscribers: 0,
    orgs: 0,
    chairs_wanted: 0,
  };
  for (const c of candidates) {
    const { bucket, distance } = classify(c, lot, radius);
    if (!bucket) continue;
    if (c.pool === "buyer") {
      if (bucket === "in_ring") counts.buyers_in_ring++;
      else if (bucket === "rough") counts.buyers_rough++;
      else counts.buyers_unknown++;
      if (bucket !== "unknown") counts.chairs_wanted += c.quantity ?? 0;
    } else if (c.pool === "subscriber") {
      counts.subscribers++;
    } else {
      counts.orgs++;
    }
    if (!pools.has(c.pool)) continue;
    const item = toItem(c, bucket, distance);
    (bucket === "in_ring" ? in_ring : bucket === "rough" ? rough : unknown).push(item);
  }
  const byDistance = (a: MatchItem, b: MatchItem) =>
    (a.distance_mi ?? Infinity) - (b.distance_mi ?? Infinity);
  in_ring.sort(byDistance);
  rough.sort(byDistance);
  unknown.sort((a, b) => (b.quantity ?? 0) - (a.quantity ?? 0));

  // Same caps the API applies: nearest 500 orgs, 300 unknowns.
  const orgsIn = in_ring.filter((i) => i.pool === "org");
  const truncatedOrgs = orgsIn.length > 500;
  const trimmedRing = truncatedOrgs
    ? [...in_ring.filter((i) => i.pool !== "org"), ...orgsIn.slice(0, 500)].sort(byDistance)
    : in_ring;
  const truncatedUnknown = unknown.length > 300;
  return {
    in_ring: trimmedRing,
    rough,
    unknown: truncatedUnknown ? unknown.slice(0, 300) : unknown,
    counts,
    truncated: { orgs: truncatedOrgs, unknown: truncatedUnknown },
  };
}

// ── The mock endpoints ─────────────────────────────────────────────────────

/** A little latency so loading states are real in fixture mode. */
const settle = <T,>(value: T, ms = 120): Promise<T> =>
  new Promise((resolve) => setTimeout(() => resolve(value), ms));

const find = (key: string) => listings.find((l) => l.key === key);

export async function mockListings(o: ListingsOptions): Promise<LotMapListings> {
  const all = new Set<Pool>(["buyer", "subscriber", "org"]);
  const items = listings
    .filter((l) => (o.includeSoldOut ? true : l.status !== "sold_out" && l.status !== "lost_sold_out"))
    .filter((l) => (o.includeEnded ? true : !l.ended))
    .map((l) => {
      const { radius, source } = effectiveRadius(l);
      const m = matchFor(l, radius, all);
      return {
        ...l,
        radius_mi: radius,
        radius_source: source === "query" ? "default" : source,
        nearby: {
          buyers_in_ring: m.counts.buyers_in_ring,
          buyers_rough: m.counts.buyers_rough,
          chairs_wanted: m.counts.chairs_wanted,
          subscribers: m.counts.subscribers,
          orgs: m.counts.orgs,
        },
      } as LotMapListing;
    });
  return settle({ items, settings });
}

export async function mockMatches(key: string, o: MatchOptions): Promise<LotMatches> {
  const lot = find(key);
  if (!lot) throw new Error("404: no such listing");
  const { radius, source, widened_from } = effectiveRadius(lot, o.radius ?? null);
  const m = matchFor(lot, radius, poolsWanted(o.pools));
  const listing: LotMapListing = {
    ...lot,
    radius_mi: radius,
    radius_source: source === "query" ? "default" : source,
    nearby: {
      buyers_in_ring: m.counts.buyers_in_ring,
      buyers_rough: m.counts.buyers_rough,
      chairs_wanted: m.counts.chairs_wanted,
      subscribers: m.counts.subscribers,
      orgs: m.counts.orgs,
    },
  };
  return settle({ listing, radius_mi: radius, radius_source: source, widened_from, ...m }, 160);
}

export async function mockSetRadius(key: string, radius: number | null): Promise<LotMapListing> {
  const lot = find(key);
  if (!lot) throw new Error("404: no such listing");
  lot.radius_override_mi = radius;
  return settle(lot);
}

export async function mockSaveList(key: string, radius?: number): Promise<SaveListResult> {
  const lot = find(key);
  if (!lot) throw new Error("404: no such listing");
  const r = radius ?? effectiveRadius(lot).radius;
  const m = matchFor(lot, r, new Set<Pool>(["buyer"]));
  const total = m.in_ring.length + m.rough.length;
  const name =
    lot.list_name ??
    `📍 ${(lot.title ?? "lot").slice(0, 48)} — ${lot.city}, ${lot.state} · ${lot.lot_id ?? lot.asset_id}`;
  const existing = savedLists.find((l) => l.name === name);
  const added = existing ? Math.max(0, total - existing.member_count) : total;
  if (existing) {
    existing.member_count = total;
    existing.archived_at = null;
  } else {
    savedLists.unshift({ name, member_count: total, kind: "list", lot_key: key, archived_at: null });
  }
  lot.list_name = name;
  lot.list_archived = false;
  return settle({ list_name: name, added, total });
}

export async function mockBuyerLists(includeArchived: boolean): Promise<{ items: BuyerListInfo[] }> {
  const items = savedLists
    .map((l) => {
      if (!l.lot_key) return l;
      const lot = find(l.lot_key);
      if (!lot) return l;
      const m = matchFor(lot, effectiveRadius(lot).radius, new Set<Pool>(["buyer"]));
      return { ...l, member_count: m.in_ring.length + m.rough.length };
    })
    .filter((l) => includeArchived || !l.archived_at);
  return settle({ items });
}

export async function mockListMembers(name: string): Promise<ListMembers> {
  const info = savedLists.find((l) => l.name === name);
  let items: MatchItem[];
  if (info?.lot_key && find(info.lot_key)) {
    const lot = find(info.lot_key)!;
    const m = matchFor(lot, effectiveRadius(lot).radius, new Set<Pool>(["buyer"]));
    items = [...m.in_ring, ...m.rough];
  } else {
    // Hand-curated lists: a deterministic slice of the buyer pool.
    const buyers = candidates.filter((c) => c.pool === "buyer");
    const size = Math.min(info?.member_count ?? 40, buyers.length);
    items = buyers.slice(0, size).map((c) => toItem(c, c.precision ? "in_ring" : "unknown", null));
  }
  const mapped = items.filter((i) => i.lat != null && i.lon != null).length;
  return settle({ name, items, total: items.length, mapped, unmapped: items.length - mapped });
}

export async function mockFavoriteBuyers(): Promise<ListMembers> {
  const items = candidates
    .filter((c) => c.pool === "buyer" && c.is_favorite)
    .map((c) => toItem(c, c.precision ? "in_ring" : "unknown", null));
  const mapped = items.filter((i) => i.lat != null && i.lon != null).length;
  return settle({
    name: "⭐ Favorite buyers",
    items,
    total: items.length,
    mapped,
    unmapped: items.length - mapped,
  });
}

export async function mockSettings(): Promise<MatchSettings> {
  return settle(settings);
}

export async function mockPatchSettings(patch: Partial<MatchSettings>): Promise<MatchSettings> {
  settings = { ...settings, ...patch };
  return settle(settings);
}

export async function mockSetLocation(id: string, patch: LocationPatch): Promise<MatchItem> {
  const c = candidates.find((x) => x.id === id);
  if (!c) throw new Error("404: no such buyer");
  const state = (patch.state ?? "").trim().toUpperCase();
  const city = (patch.city ?? "").trim();
  const zip = (patch.zip ?? "").trim();
  const hit =
    PLACES.find((p) => city && p.city.toLowerCase() === city.toLowerCase() && (!state || p.state === state)) ??
    (zip.length === 5 ? PLACES.find((p) => p.state === state) : undefined) ??
    (state && STATE_CENTROID[state] ? { city: city || null, state, ...STATE_CENTROID[state] } : undefined);
  if (!hit) throw new Error(`422: could not place ${[city, state, zip].filter(Boolean).join(" ") || "that"}`);
  c.city = hit.city ?? (city || null);
  c.state = hit.state;
  c.lat = hit.lat;
  c.lon = hit.lon;
  c.precision = zip ? "zip" : city ? "city" : "state";
  c.geo_source = "operator";
  return settle(toItem(c, "in_ring", null));
}

export async function mockRunSweep(): Promise<SweepReport> {
  return settle(
    { ran: true, created: 1, refreshed: 4, archived: 1, restored: 0, new_members: 12, skipped: 6, errors: [] },
    500
  );
}
