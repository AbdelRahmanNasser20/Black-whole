/**
 * The map half of `/map` — one MapLibre GL canvas, everything drawn as GPU
 * layers.
 *
 * Why no DOM markers: the org pool alone can be ~12,000 points, and a DOM
 * marker per point locks the main thread on every pan. Buyers, subscribers,
 * orgs, list members and the radius ring are all GeoJSON sources with circle /
 * symbol layers, which is why dragging the radius slider stays smooth while
 * thousands of dots re-bucket underneath it.
 *
 * Hover linking uses a dedicated one-feature highlight source rather than
 * `setFeatureState`, because feature ids are not stable on a clustered GeoJSON
 * source — a hovered row must highlight its dot whether or not the dot is
 * currently inside a cluster.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import MapGL, {
  AttributionControl,
  GeolocateControl,
  Layer,
  NavigationControl,
  Popup,
  ScaleControl,
  Source,
  type MapLayerMouseEvent,
  type MapRef,
} from "react-map-gl/maplibre";
import maplibregl, { type GeoJSONSource } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./mapcanvas.css";

import type { LotMapListing, MatchItem } from "@/api/lotmap";
import { circlePolygon, type Bounds } from "@/lib/geo";
import { fmtMiles, type LatLon, type Route } from "@/lib/routing";
import { endsAt, endsLabel, money } from "@/lib/format";
import { conversationUrl } from "@/lib/utils";
import { mapPalette } from "./palette";

export const LIGHT_STYLE =
  process.env.NEXT_PUBLIC_MAP_STYLE_URL ??
  "https://tiles.openfreemap.org/styles/positron";
export const DARK_STYLE =
  process.env.NEXT_PUBLIC_MAP_STYLE_DARK_URL ??
  "https://tiles.openfreemap.org/styles/dark";

export interface OriginPin extends LatLon {
  label: string;
}

/** A camera move. `nonce` is what makes "go there again" work. */
export interface CameraCmd {
  nonce: number;
  bounds?: Bounds | null;
  center?: LatLon | null;
  zoom?: number;
}

export interface Ring {
  lat: number;
  lon: number;
  miles: number;
}

interface Props {
  dark: boolean;
  listings: LotMapListing[];
  selectedKey: string | null;
  onSelectListing: (key: string) => void;
  /** Live ring for the selected listing — redraws as the slider moves. */
  ring: Ring | null;
  /** In-ring + rough matches of the selected listing (already pool-filtered). */
  matches: MatchItem[];
  /** Members of an opened list, when the Lists tab is driving the map. */
  members: MatchItem[];
  /** Row being hovered in a panel, or a dot being hovered on the map. */
  highlightId: string | null;
  /** Listing row being hovered in the rail — lights up its dot. */
  hoverListingKey: string | null;
  onHighlight: (id: string | null) => void;
  camera: CameraCmd | null;
  route: Route | null;
  origin: OriginPin | null;
  onOpenChat: (id: string) => void;
  onSetOrigin: (pin: OriginPin) => void;
  onRoute: (key: string, label: string, dest: LatLon) => void;
  onMoveLot: (lotId: string) => void;
}

const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

const fc = (features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({
  type: "FeatureCollection",
  features,
});

const point = (
  lon: number,
  lat: number,
  properties: Record<string, string | number | boolean | null>
): GeoJSON.Feature<GeoJSON.Point> => ({
  type: "Feature",
  properties,
  geometry: { type: "Point", coordinates: [lon, lat] },
});

/** WebGL can be unavailable (old machine, blocklisted driver, headless). */
function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

const PEOPLE_LAYERS = ["people-dot", "people-cluster"];
const ORG_LAYERS = ["orgs-dot", "orgs-cluster"];
const MEMBER_LAYERS = ["members-dot", "members-cluster"];
const INTERACTIVE = ["listings-dot", ...PEOPLE_LAYERS, ...ORG_LAYERS, ...MEMBER_LAYERS];

type PopupState = { lon: number; lat: number; kind: "listing" | "match"; id: string } | null;

export function MapCanvas({
  dark,
  listings,
  selectedKey,
  onSelectListing,
  ring,
  matches,
  members,
  highlightId,
  hoverListingKey,
  onHighlight,
  camera,
  route,
  origin,
  onOpenChat,
  onSetOrigin,
  onRoute,
  onMoveLot,
}: Props) {
  const mapRef = useRef<MapRef | null>(null);
  const [popup, setPopup] = useState<PopupState>(null);
  const [ready, setReady] = useState(false);
  const c = useMemo(() => mapPalette(dark), [dark]);
  const supported = useMemo(webglAvailable, []);

  // ── Sources ───────────────────────────────────────────────────────────────

  const listingData = useMemo(
    () =>
      fc(
        listings
          .filter((l) => l.lat != null && l.lon != null)
          .map((l) =>
            point(l.lon!, l.lat!, {
              key: l.key,
              kind: l.kind,
              dead: l.ended || l.status === "sold_out" || l.status === "lost_sold_out",
              selected: l.key === selectedKey,
              qty: l.quantity ?? 0,
              label: l.quantity != null ? String(l.quantity) : l.kind === "favorite" ? "★" : "—",
            })
          )
      ),
    [listings, selectedKey]
  );

  const ringData = useMemo(
    () => (ring ? fc([circlePolygon(ring.lat, ring.lon, ring.miles)]) : EMPTY),
    [ring]
  );

  const matchFeature = useCallback(
    (m: MatchItem) =>
      point(m.lon!, m.lat!, {
        id: m.id,
        pool: m.pool,
        tier: m.tier ?? "",
        bucket: m.bucket,
        awaiting: m.awaiting_reply,
        cooldown: m.cooldown,
      }),
    []
  );

  const people = useMemo(
    () =>
      fc(
        matches
          .filter((m) => m.pool !== "org" && m.lat != null && m.lon != null)
          .map(matchFeature)
      ),
    [matches, matchFeature]
  );
  const orgs = useMemo(
    () =>
      fc(
        matches
          .filter((m) => m.pool === "org" && m.lat != null && m.lon != null)
          .map(matchFeature)
      ),
    [matches, matchFeature]
  );
  const memberData = useMemo(
    () => fc(members.filter((m) => m.lat != null && m.lon != null).map(matchFeature)),
    [members, matchFeature]
  );

  const byId = useMemo(() => {
    const map = new Map<string, MatchItem>();
    for (const m of members) map.set(m.id, m);
    for (const m of matches) map.set(m.id, m);
    return map;
  }, [matches, members]);

  const highlighted = highlightId ? byId.get(highlightId) : undefined;
  const hoveredListing = hoverListingKey
    ? listings.find((l) => l.key === hoverListingKey)
    : undefined;
  const highlightData = useMemo(() => {
    if (highlighted?.lat != null && highlighted.lon != null) {
      return fc([point(highlighted.lon, highlighted.lat, { id: highlighted.id })]);
    }
    if (hoveredListing?.lat != null && hoveredListing.lon != null) {
      return fc([point(hoveredListing.lon, hoveredListing.lat, { id: hoveredListing.key })]);
    }
    return EMPTY;
  }, [highlighted, hoveredListing]);

  const routeData = useMemo<GeoJSON.FeatureCollection>(
    () =>
      route && route.geometry.length > 1
        ? fc([
            {
              type: "Feature",
              properties: {},
              geometry: {
                type: "LineString",
                coordinates: route.geometry.map(([lat, lon]) => [lon, lat]),
              },
            },
          ])
        : EMPTY,
    [route]
  );

  const originData = useMemo(
    () => (origin ? fc([point(origin.lon, origin.lat, { label: origin.label })]) : EMPTY),
    [origin]
  );

  // ── Camera ────────────────────────────────────────────────────────────────

  useEffect(() => {
    const map = mapRef.current?.getMap();
    if (!map || !camera) return;
    if (camera.bounds) {
      map.fitBounds(camera.bounds, { padding: 72, duration: 900, maxZoom: 11 });
    } else if (camera.center) {
      map.flyTo({
        center: [camera.center.lon, camera.center.lat],
        zoom: camera.zoom ?? 9,
        duration: 900,
        essential: true,
      });
    }
    // Only the nonce should re-run this — a new object with the same target is
    // still "go there again", and a changed target without a nonce is not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [camera?.nonce]);

  // Frame the drawn drive once it arrives.
  useEffect(() => {
    const map = mapRef.current?.getMap();
    if (!map || !route || route.geometry.length < 2) return;
    let west = 180;
    let east = -180;
    let south = 90;
    let north = -90;
    for (const [lat, lon] of route.geometry) {
      west = Math.min(west, lon);
      east = Math.max(east, lon);
      south = Math.min(south, lat);
      north = Math.max(north, lat);
    }
    map.fitBounds(
      [
        [west, south],
        [east, north],
      ],
      { padding: 64, duration: 800 }
    );
  }, [route]);

  // ── The one bit of self-starting motion: the selected lot's halo ──────────

  useEffect(() => {
    const map = mapRef.current?.getMap();
    if (!map || !ready || !selectedKey) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      const phase = ((now - start) / 1800) % 1;
      const eased = 1 - Math.pow(1 - phase, 2);
      if (map.getLayer("listings-halo")) {
        map.setPaintProperty("listings-halo", "circle-radius", 16 + eased * 22);
        map.setPaintProperty("listings-halo", "circle-opacity", 0.28 * (1 - eased));
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [ready, selectedKey]);

  // ── Interaction ───────────────────────────────────────────────────────────

  const expandCluster = (sourceId: string, clusterId: number, lon: number, lat: number) => {
    const map = mapRef.current?.getMap();
    const src = map?.getSource(sourceId) as GeoJSONSource | undefined;
    if (!map || !src) return;
    void src
      .getClusterExpansionZoom(clusterId)
      .then((zoom) => map.easeTo({ center: [lon, lat], zoom: zoom + 0.2, duration: 600 }))
      .catch(() => map.easeTo({ center: [lon, lat], zoom: map.getZoom() + 2, duration: 600 }));
  };

  const onClick = (e: MapLayerMouseEvent) => {
    const f = e.features?.[0];
    if (!f) {
      setPopup(null);
      return;
    }
    const props = (f.properties ?? {}) as Record<string, unknown>;
    const geom = f.geometry;
    const [lon, lat] =
      geom.type === "Point" ? (geom.coordinates as [number, number]) : [e.lngLat.lng, e.lngLat.lat];

    if (typeof props.cluster_id === "number") {
      const sourceId = f.layer.id.startsWith("orgs")
        ? "orgs"
        : f.layer.id.startsWith("members")
          ? "members"
          : "people";
      expandCluster(sourceId, props.cluster_id, lon, lat);
      return;
    }
    if (f.layer.id === "listings-dot") {
      const key = String(props.key ?? "");
      onSelectListing(key);
      setPopup({ lon, lat, kind: "listing", id: key });
      return;
    }
    setPopup({ lon, lat, kind: "match", id: String(props.id ?? "") });
  };

  const onMouseMove = (e: MapLayerMouseEvent) => {
    const map = mapRef.current?.getMap();
    const f = e.features?.[0];
    if (map) map.getCanvas().style.cursor = f ? "pointer" : "";
    const props = (f?.properties ?? {}) as Record<string, unknown>;
    if (f && f.layer.id !== "listings-dot" && typeof props.cluster_id !== "number") {
      onHighlight(String(props.id ?? ""));
    } else if (!f) {
      onHighlight(null);
    }
  };

  // ── Paint expressions ─────────────────────────────────────────────────────

  const tierColor = useMemo(
    () =>
      [
        "match",
        ["get", "pool"],
        "subscriber",
        c.subscriber,
        "org",
        c.org,
        [
          "match",
          ["get", "tier"],
          "hot",
          c.buyerHot,
          "warm",
          c.buyerWarm,
          "cold",
          c.buyerCold,
          "dead",
          c.buyerDead,
          c.buyerUntiered,
        ],
      ] as unknown as never,
    [c]
  );

  const peoplePaint = useMemo(
    () => ({
      "circle-radius": [
        "interpolate",
        ["linear"],
        ["zoom"],
        3,
        3.4,
        6,
        5.5,
        10,
        8.5,
      ] as unknown as never,
      "circle-color": tierColor,
      "circle-opacity": [
        "case",
        ["==", ["get", "bucket"], "rough"],
        0.08,
        ["get", "cooldown"],
        0.4,
        0.88,
      ] as unknown as never,
      "circle-stroke-width": [
        "case",
        ["get", "awaiting"],
        2.2,
        ["==", ["get", "bucket"], "rough"],
        1.6,
        0.9,
      ] as unknown as never,
      "circle-stroke-color": ["case", ["get", "awaiting"], c.awaiting, tierColor] as unknown as never,
      "circle-stroke-opacity": 0.95 as unknown as never,
    }),
    [c, tierColor]
  );

  if (!supported) {
    return (
      <div className="flex h-full items-center justify-center bg-muted/30 p-8 text-center">
        <div className="max-w-sm space-y-2">
          <div className="text-2xl">🗺</div>
          <p className="text-sm font-medium">This browser can't draw the map</p>
          <p className="text-xs text-muted-foreground">
            The map needs WebGL. Turn on hardware acceleration, or use the listing rail and
            the nearby list — every number on this page works without the canvas.
          </p>
        </div>
      </div>
    );
  }

  const popupItem = popup?.kind === "match" ? byId.get(popup.id) : undefined;
  const popupListing =
    popup?.kind === "listing" ? listings.find((l) => l.key === popup.id) : undefined;

  return (
    <div className={`lotmap h-full w-full ${dark ? "lotmap-dark" : ""}`}>
      <MapGL
        ref={mapRef}
        initialViewState={{ longitude: -96.5, latitude: 38.5, zoom: 3.6 }}
        mapStyle={dark ? DARK_STYLE : LIGHT_STYLE}
        style={{ width: "100%", height: "100%" }}
        mapLib={maplibregl}
        interactiveLayerIds={INTERACTIVE}
        attributionControl={false}
        dragRotate={false}
        pitchWithRotate={false}
        touchZoomRotate
        onLoad={() => setReady(true)}
        onClick={onClick}
        onMouseMove={onMouseMove}
        onMouseOut={() => onHighlight(null)}
      >
        <NavigationControl position="top-right" showCompass={false} />
        <GeolocateControl position="top-right" trackUserLocation={false} />
        <ScaleControl position="bottom-left" unit="imperial" />
        <AttributionControl position="bottom-right" compact />

        {/* The ring sits under everything so dots stay readable on top of it. */}
        <Source id="ring" type="geojson" data={ringData}>
          <Layer
            id="ring-fill"
            type="fill"
            paint={{ "fill-color": c.ringFill, "fill-opacity": 0.08 }}
          />
          <Layer
            id="ring-line"
            type="line"
            paint={{
              "line-color": c.ringLine,
              "line-width": 1.6,
              "line-dasharray": [3, 2],
              "line-opacity": 0.85,
            }}
          />
        </Source>

        {/* Orgs: the big pool, clustered hard — small slate dots when apart. */}
        <Source
          id="orgs"
          type="geojson"
          data={orgs}
          cluster
          clusterRadius={52}
          clusterMaxZoom={9}
        >
          <Layer
            id="orgs-cluster"
            type="circle"
            filter={["has", "point_count"]}
            paint={{
              "circle-color": c.org,
              "circle-opacity": 0.55,
              "circle-radius": ["step", ["get", "point_count"], 11, 25, 15, 100, 20, 400, 27],
              "circle-stroke-width": 1,
              "circle-stroke-color": c.org,
            }}
          />
          <Layer
            id="orgs-cluster-count"
            type="symbol"
            filter={["has", "point_count"]}
            layout={{
              "text-field": ["get", "point_count_abbreviated"],
              "text-font": ["Noto Sans Bold"],
              "text-size": 11,
            }}
            paint={{ "text-color": c.clusterText }}
          />
          <Layer
            id="orgs-dot"
            type="circle"
            filter={["!", ["has", "point_count"]]}
            paint={{
              "circle-radius": ["interpolate", ["linear"], ["zoom"], 6, 2.4, 12, 5],
              "circle-color": c.org,
              "circle-opacity": 0.75,
            }}
          />
        </Source>

        {/* Buyers + subscribers: clustered only at national zoom, so a hovered
            row always has its own dot to light up once you're near a lot. */}
        <Source
          id="people"
          type="geojson"
          data={people}
          cluster
          clusterRadius={40}
          clusterMaxZoom={4}
        >
          <Layer
            id="people-cluster"
            type="circle"
            filter={["has", "point_count"]}
            paint={{
              "circle-color": c.buyerCold,
              "circle-opacity": 0.6,
              "circle-radius": ["step", ["get", "point_count"], 12, 20, 16, 80, 21],
              "circle-stroke-width": 1.5,
              "circle-stroke-color": c.buyerCold,
            }}
          />
          <Layer
            id="people-cluster-count"
            type="symbol"
            filter={["has", "point_count"]}
            layout={{
              "text-field": ["get", "point_count_abbreviated"],
              "text-font": ["Noto Sans Bold"],
              "text-size": 11,
            }}
            paint={{ "text-color": c.clusterText }}
          />
          <Layer
            id="people-dot"
            type="circle"
            filter={["!", ["has", "point_count"]]}
            paint={peoplePaint}
          />
        </Source>

        {/* An opened list drives its own layer, violet, so it never reads as
            "who is near this lot". */}
        <Source
          id="members"
          type="geojson"
          data={memberData}
          cluster
          clusterRadius={40}
          clusterMaxZoom={5}
        >
          <Layer
            id="members-cluster"
            type="circle"
            filter={["has", "point_count"]}
            paint={{
              "circle-color": c.subscriber,
              "circle-opacity": 0.6,
              "circle-radius": ["step", ["get", "point_count"], 12, 20, 16, 80, 21],
              "circle-stroke-width": 1.5,
              "circle-stroke-color": c.subscriber,
            }}
          />
          <Layer
            id="members-cluster-count"
            type="symbol"
            filter={["has", "point_count"]}
            layout={{
              "text-field": ["get", "point_count_abbreviated"],
              "text-font": ["Noto Sans Bold"],
              "text-size": 11,
            }}
            paint={{ "text-color": c.clusterText }}
          />
          <Layer
            id="members-dot"
            type="circle"
            filter={["!", ["has", "point_count"]]}
            paint={{
              "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 4, 10, 8],
              "circle-color": c.subscriber,
              "circle-opacity": 0.85,
              "circle-stroke-width": 1.4,
              "circle-stroke-color": c.labelHalo,
            }}
          />
        </Source>

        <Source id="route" type="geojson" data={routeData}>
          <Layer
            id="route-line"
            type="line"
            layout={{ "line-cap": "round", "line-join": "round" }}
            paint={{ "line-color": c.route, "line-width": 4.5, "line-opacity": 0.85 }}
          />
        </Source>

        {/* Listings last = always on top, always clickable. */}
        <Source id="listings" type="geojson" data={listingData}>
          <Layer
            id="listings-halo"
            type="circle"
            filter={["get", "selected"]}
            paint={{
              "circle-radius": 20,
              "circle-color": c.selection,
              "circle-opacity": 0.18,
            }}
          />
          <Layer
            id="listings-dot"
            type="circle"
            paint={{
              "circle-radius": ["case", ["get", "selected"], 13, 9],
              "circle-color": [
                "case",
                ["get", "dead"],
                c.lotDead,
                ["==", ["get", "kind"], "favorite"],
                c.lotFavorite,
                c.lotAvailable,
              ],
              "circle-opacity": 0.95,
              "circle-stroke-width": ["case", ["get", "selected"], 3, 1.6],
              "circle-stroke-color": ["case", ["get", "selected"], c.selection, c.labelHalo],
            }}
          />
          <Layer
            id="listings-qty"
            type="symbol"
            layout={{
              "text-field": ["get", "label"],
              "text-font": ["Noto Sans Bold"],
              "text-size": ["case", ["get", "selected"], 11, 9],
              "text-allow-overlap": true,
            }}
            paint={{ "text-color": dark ? "#0b0e11" : "#ffffff" }}
          />
        </Source>

        {/* Hover link: one ring, drawn wherever the hovered row's dot is. */}
        <Source id="highlight" type="geojson" data={highlightData}>
          <Layer
            id="highlight-ring"
            type="circle"
            paint={{
              "circle-radius": 13,
              "circle-color": c.selection,
              "circle-opacity": 0.12,
              "circle-stroke-width": 2.4,
              "circle-stroke-color": c.selection,
            }}
          />
        </Source>

        <Source id="origin" type="geojson" data={originData}>
          <Layer
            id="origin-dot"
            type="circle"
            paint={{
              "circle-radius": 7,
              "circle-color": c.origin,
              "circle-opacity": 0.5,
              "circle-stroke-width": 2.5,
              "circle-stroke-color": c.origin,
            }}
          />
        </Source>

        {popup && (popupItem || popupListing) && (
          <Popup
            longitude={popup.lon}
            latitude={popup.lat}
            anchor="bottom"
            offset={16}
            maxWidth="18rem"
            closeOnClick={false}
            onClose={() => setPopup(null)}
          >
            {popupListing ? (
              <ListingPopup
                listing={popupListing}
                origin={origin}
                onSetOrigin={onSetOrigin}
                onRoute={onRoute}
                onMoveLot={onMoveLot}
              />
            ) : popupItem ? (
              <MatchPopup
                item={popupItem}
                origin={origin}
                onOpenChat={onOpenChat}
                onSetOrigin={onSetOrigin}
                onRoute={onRoute}
              />
            ) : null}
          </Popup>
        )}
      </MapGL>
      {!ready && (
        <div className="pointer-events-none absolute inset-0 z-[5] flex items-center justify-center">
          <span className="rounded-full bg-card/90 px-3 py-1 text-xs text-muted-foreground shadow">
            Loading tiles…
          </span>
        </div>
      )}
    </div>
  );
}

// ── Popups ─────────────────────────────────────────────────────────────────

function PopupButton({
  onClick,
  children,
  title,
}: {
  onClick: () => void;
  children: React.ReactNode;
  title?: string;
}) {
  return (
    <button
      onClick={onClick}
      title={title}
      className="rounded bg-secondary px-2 py-1 text-[11px] font-medium text-secondary-foreground hover:bg-accent"
    >
      {children}
    </button>
  );
}

function PopupLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="rounded bg-secondary px-2 py-1 text-[11px] font-medium text-secondary-foreground hover:bg-accent"
    >
      {children}
    </a>
  );
}

function ListingPopup({
  listing,
  origin,
  onSetOrigin,
  onRoute,
  onMoveLot,
}: {
  listing: LotMapListing;
  origin: OriginPin | null;
  onSetOrigin: (pin: OriginPin) => void;
  onRoute: (key: string, label: string, dest: LatLon) => void;
  onMoveLot: (lotId: string) => void;
}) {
  const label = listing.title ?? listing.lot_id ?? listing.asset_id ?? "lot";
  const at = { lat: listing.lat!, lon: listing.lon! };
  const perChair = money(listing.price_per_chair);
  const bid = money(listing.current_bid);
  return (
    <div className="space-y-1.5">
      <div className="text-sm font-semibold leading-tight">
        {listing.kind === "favorite" ? "⭐ " : "🪑 "}
        {label}
      </div>
      <div className="text-xs text-muted-foreground">
        <span className="tabular">{listing.quantity ?? "?"}</span> chairs ·{" "}
        {[listing.city, listing.state].filter(Boolean).join(", ") || "location unknown"}
      </div>
      {listing.kind === "favorite" && (
        <div className="text-xs">
          <span className={listing.ended ? "text-muted-foreground" : "text-amber-600 dark:text-amber-400"}>
            ⏳ {endsLabel(listing.hours_left, listing.ended)}
          </span>
          {endsAt(listing.ends_at) && (
            <span className="text-muted-foreground"> · {endsAt(listing.ends_at)}</span>
          )}
        </div>
      )}
      {(perChair || bid) && (
        <div className="text-xs text-muted-foreground">
          {perChair && (
            <>
              💰 <span className="tabular">{perChair}</span>/chair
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
      <div className="text-xs">
        <span className="tabular font-semibold">{listing.nearby.buyers_in_ring}</span> buyers
        within <span className="tabular">{listing.radius_mi}</span> mi ·{" "}
        <span className="tabular">{listing.nearby.chairs_wanted.toLocaleString()}</span> chairs
        wanted
      </div>
      <div className="flex flex-wrap items-center gap-1 pt-0.5">
        {listing.lot_id && (
          <PopupButton onClick={() => onMoveLot(listing.lot_id!)} title="Change where this lot sits">
            📦 Move lot
          </PopupButton>
        )}
        {origin && (
          <PopupButton onClick={() => onRoute(listing.key, label, at)} title="Draw the drive here">
            🚗 Route
          </PopupButton>
        )}
        <PopupButton
          onClick={() => onSetOrigin({ label, ...at })}
          title="Measure every distance from here"
        >
          📍 From here
        </PopupButton>
        {listing.link && <PopupLink href={listing.link}>GovDeals ↗</PopupLink>}
      </div>
    </div>
  );
}

function MatchPopup({
  item,
  origin,
  onOpenChat,
  onSetOrigin,
  onRoute,
}: {
  item: MatchItem;
  origin: OriginPin | null;
  onOpenChat: (id: string) => void;
  onSetOrigin: (pin: OriginPin) => void;
  onRoute: (key: string, label: string, dest: LatLon) => void;
}) {
  const name = item.name ?? "(no name)";
  const at = { lat: item.lat!, lon: item.lon! };
  const chat = item.thread_url ? conversationUrl(item.thread_url) : null;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1.5 text-sm font-semibold leading-tight">
        {item.awaiting_reply && <span title="Awaiting your reply">🔴</span>}
        {name}
      </div>
      <div className="text-xs text-muted-foreground">
        {item.quantity != null && (
          <>
            <span className="tabular font-semibold">{item.quantity}</span> chairs ·{" "}
          </>
        )}
        {[item.city, item.state].filter(Boolean).join(", ") || "location unknown"}
        {item.distance_mi != null && (
          <>
            {" · "}
            <span className="tabular">{fmtMiles(item.distance_mi)}</span>
          </>
        )}
      </div>
      <div className="text-[11px] text-muted-foreground">
        {item.pool === "org" ? item.org_type ?? "organisation" : item.pool}
        {item.bucket === "rough" && " · same state, rough placement"}
        {item.cooldown && " · pitched in the last 14 days"}
      </div>
      {item.summary && <div className="text-[11px] text-muted-foreground">{item.summary}</div>}
      {(item.email || item.phone) && (
        <div className="text-[11px] text-muted-foreground">
          {item.email}
          {item.email && item.phone && " · "}
          {item.phone && <span className="tabular">{item.phone}</span>}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1 pt-0.5">
        {item.pool === "buyer" && (
          <PopupButton onClick={() => onOpenChat(item.id)}>💬 Messages</PopupButton>
        )}
        {chat && <PopupLink href={chat}>Messenger ↗</PopupLink>}
        {item.website && <PopupLink href={item.website}>Site ↗</PopupLink>}
        {origin && (
          <PopupButton onClick={() => onRoute(item.id, name, at)}>🚗 Route</PopupButton>
        )}
        <PopupButton onClick={() => onSetOrigin({ label: name, ...at })}>
          📍 From here
        </PopupButton>
      </div>
    </div>
  );
}
