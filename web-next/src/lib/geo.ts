/**
 * Geometry for the lot ↔ buyer map.
 *
 * The radius ring is drawn client-side so it redraws while the slider is still
 * moving — no request, no waiting. Everything here is pure and offline;
 * driving distances stay in `routing.ts`.
 */

import { haversineMiles, type LatLon } from "./routing";

/** Miles between two points (great-circle). Re-exported so map code has one import. */
export const milesBetween = haversineMiles;

/** Earth's mean radius in miles — the same constant the API's haversine uses. */
const R_MILES = 3958.7613;

const toRad = (d: number) => (d * Math.PI) / 180;
const toDeg = (r: number) => (r * 180) / Math.PI;

/** Web Mercator dies at the poles; MapLibre clamps at ~85.05°. */
const clampLat = (lat: number) => Math.max(-85, Math.min(85, lat));

/**
 * A geodesic circle around (lat, lon) as a closed GeoJSON polygon.
 *
 * Bearing-and-distance destination points, not a flat `x + r·cos θ` ellipse:
 * at 600 mi the flat version is visibly wrong at the top and bottom of the
 * ring. Longitudes are unwrapped relative to the centre so a ring that crosses
 * the antimeridian stays one shape instead of snapping across the world.
 */
export function circlePolygon(
  lat: number,
  lon: number,
  miles: number,
  steps = 96
): GeoJSON.Feature<GeoJSON.Polygon> {
  const ring: [number, number][] = [];
  const d = Math.max(0, miles) / R_MILES; // angular distance
  const lat1 = toRad(lat);
  const sinLat1 = Math.sin(lat1);
  const cosLat1 = Math.cos(lat1);

  for (let i = 0; i <= steps; i++) {
    const brng = (2 * Math.PI * i) / steps;
    const sinLat2 = sinLat1 * Math.cos(d) + cosLat1 * Math.sin(d) * Math.cos(brng);
    const lat2 = Math.asin(Math.max(-1, Math.min(1, sinLat2)));
    const dLon = Math.atan2(
      Math.sin(brng) * Math.sin(d) * cosLat1,
      Math.cos(d) - sinLat1 * sinLat2
    );
    ring.push([lon + toDeg(dLon), clampLat(toDeg(lat2))]);
  }
  // Close the ring exactly on the first vertex (GeoJSON requires it).
  ring[ring.length - 1] = ring[0];

  return {
    type: "Feature",
    properties: {},
    geometry: { type: "Polygon", coordinates: [ring] },
  };
}

/** `[[west, south], [east, north]]` — MapLibre's `LngLatBoundsLike` tuple form. */
export type Bounds = [[number, number], [number, number]];

/**
 * The bounding box of some points, optionally grown by `padMiles`.
 * `null` when there is nothing to frame, so callers can skip the camera move.
 */
export function boundsOf(points: LatLon[], padMiles = 0): Bounds | null {
  if (points.length === 0) return null;
  let west = 180;
  let east = -180;
  let south = 90;
  let north = -90;
  for (const p of points) {
    if (!Number.isFinite(p.lat) || !Number.isFinite(p.lon)) continue;
    west = Math.min(west, p.lon);
    east = Math.max(east, p.lon);
    south = Math.min(south, p.lat);
    north = Math.max(north, p.lat);
  }
  if (west > east || south > north) return null;

  if (padMiles > 0) {
    const dLat = padMiles / 69.0;
    const midLat = (south + north) / 2;
    // A degree of longitude shrinks with latitude; at 60°N it is half a degree
    // of latitude, so padding has to be divided by cos(lat) to stay circular.
    const dLon = padMiles / Math.max(1, 69.0 * Math.cos(toRad(midLat)));
    west -= dLon;
    east += dLon;
    south -= dLat;
    north += dLat;
  }
  return [
    [Math.max(-179.9, west), clampLat(south)],
    [Math.min(179.9, east), clampLat(north)],
  ];
}

/** The ring's own bounding box — what the camera frames when a lot is picked. */
export function ringBounds(lat: number, lon: number, miles: number): Bounds | null {
  const poly = circlePolygon(lat, lon, miles, 48);
  return boundsOf(
    poly.geometry.coordinates[0].map(([lng, la]) => ({ lat: la, lon: lng })),
    0
  );
}
