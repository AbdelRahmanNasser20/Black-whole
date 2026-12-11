/**
 * Distances for the map — straight-line (haversine, instant, offline) and
 * driving (OSRM: Open Source Routing Machine, the open-source router that
 * powers openstreetmap.org's directions). No key, no account.
 *
 * The default endpoint is the public OSRM demo server. It is shared and has
 * no SLA — fine for one operator poking at a map, not for a cron. Point
 * `VITE_OSRM_URL` at a self-hosted OSRM (docker `osrm/osrm-backend`) if the
 * demo ever goes away; the request shapes are identical.
 */

export interface LatLon {
  lat: number;
  lon: number;
}

export interface Drive {
  /** metres, or null when OSRM found no road route */
  distance_m: number | null;
  /** seconds */
  duration_s: number | null;
}

export interface Route extends Drive {
  /** [lat, lon] pairs ready for a Leaflet polyline */
  geometry: [number, number][];
}

export const OSRM_URL: string =
  process.env.NEXT_PUBLIC_OSRM_URL?.replace(/\/$/, "") ||
  "https://router.project-osrm.org";

// The demo server caps `table` at 100 coordinates per request (origin + 99).
const TABLE_CHUNK = 99;

const R_MILES = 3958.7613;

/** Great-circle distance in miles. */
export function haversineMiles(a: LatLon, b: LatLon): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLon = toRad(b.lon - a.lon);
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLon / 2) ** 2;
  return 2 * R_MILES * Math.asin(Math.sqrt(s));
}

export const metresToMiles = (m: number) => m / 1609.344;

export function fmtMiles(mi: number | null | undefined): string {
  if (mi == null || !Number.isFinite(mi)) return "";
  return mi < 10 ? `${mi.toFixed(1)} mi` : `${Math.round(mi).toLocaleString()} mi`;
}

/** "4h 50m" / "35m" / "2d 3h" from seconds. */
export function fmtDuration(s: number | null | undefined): string {
  if (s == null || !Number.isFinite(s)) return "";
  const mins = Math.round(s / 60);
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h < 24) return m ? `${h}h ${m}m` : `${h}h`;
  const d = Math.floor(h / 24);
  return `${d}d ${h % 24}h`;
}

const coordStr = (p: LatLon) => `${p.lon.toFixed(5)},${p.lat.toFixed(5)}`;

/**
 * Driving distance + time from `origin` to every point, in order. One OSRM
 * `table` call per 99 points. A point OSRM cannot snap to a road comes back
 * as nulls rather than failing the whole batch.
 */
export async function driveTable(origin: LatLon, points: LatLon[]): Promise<Drive[]> {
  const out: Drive[] = [];
  for (let i = 0; i < points.length; i += TABLE_CHUNK) {
    const chunk = points.slice(i, i + TABLE_CHUNK);
    const coords = [origin, ...chunk].map(coordStr).join(";");
    const url =
      `${OSRM_URL}/table/v1/driving/${coords}` +
      `?sources=0&annotations=distance,duration`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`OSRM table ${res.status}`);
    const body = (await res.json()) as {
      code: string;
      distances?: (number | null)[][];
      durations?: (number | null)[][];
    };
    if (body.code !== "Ok") throw new Error(`OSRM ${body.code}`);
    const dist = body.distances?.[0] ?? [];
    const dur = body.durations?.[0] ?? [];
    chunk.forEach((_, j) => {
      // index 0 of each row is the origin itself
      out.push({ distance_m: dist[j + 1] ?? null, duration_s: dur[j + 1] ?? null });
    });
  }
  return out;
}

/** One driving route with its polyline, for drawing on the map. */
export async function driveRoute(origin: LatLon, dest: LatLon): Promise<Route> {
  const url =
    `${OSRM_URL}/route/v1/driving/${coordStr(origin)};${coordStr(dest)}` +
    `?overview=simplified&geometries=geojson`;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`OSRM route ${res.status}`);
  const body = (await res.json()) as {
    code: string;
    routes?: { distance: number; duration: number; geometry: { coordinates: [number, number][] } }[];
  };
  const r = body.routes?.[0];
  if (body.code !== "Ok" || !r) throw new Error(`OSRM ${body.code}`);
  return {
    distance_m: r.distance,
    duration_s: r.duration,
    geometry: r.geometry.coordinates.map(([lon, lat]) => [lat, lon] as [number, number]),
  };
}
