/**
 * One place that decides what colour anything on the lot map is.
 *
 * The map is WebGL, so its colours have to be literal hex — Tailwind tokens
 * can't reach inside a paint expression. Keeping both themes' values here (and
 * the matching Tailwind classes for the panels) is what stops the rail and the
 * dots drifting apart.
 */

export interface MapPalette {
  lotAvailable: string;
  lotFavorite: string;
  lotDead: string;
  selection: string;
  ringFill: string;
  ringLine: string;
  buyerHot: string;
  buyerWarm: string;
  buyerCold: string;
  buyerDead: string;
  buyerUntiered: string;
  subscriber: string;
  org: string;
  awaiting: string;
  route: string;
  origin: string;
  clusterText: string;
  labelHalo: string;
}

const LIGHT: MapPalette = {
  lotAvailable: "#15803d",
  lotFavorite: "#c2620a",
  lotDead: "#94a3b8",
  selection: "#b45309",
  ringFill: "#d97706",
  ringLine: "#b45309",
  buyerHot: "#dc2626",
  buyerWarm: "#ea8104",
  buyerCold: "#2563eb",
  buyerDead: "#71717a",
  buyerUntiered: "#0891b2",
  subscriber: "#7c3aed",
  org: "#64748b",
  awaiting: "#dc2626",
  route: "#1d4ed8",
  origin: "#1d4ed8",
  clusterText: "#ffffff",
  labelHalo: "#ffffff",
};

const DARK: MapPalette = {
  lotAvailable: "#22c55e",
  lotFavorite: "#f59e0b",
  lotDead: "#64748b",
  selection: "#ffb300",
  ringFill: "#ffb300",
  ringLine: "#ffc94d",
  buyerHot: "#f87171",
  buyerWarm: "#fbbf24",
  buyerCold: "#60a5fa",
  buyerDead: "#8b8b96",
  buyerUntiered: "#22d3ee",
  subscriber: "#a78bfa",
  org: "#7c8ba1",
  awaiting: "#f87171",
  route: "#60a5fa",
  origin: "#60a5fa",
  clusterText: "#0b0e11",
  labelHalo: "#0b0e11",
};

export const mapPalette = (dark: boolean): MapPalette => (dark ? DARK : LIGHT);

/** Tailwind classes for the listing kind, used by the rail and the panels. */
export const KIND_CLASS: Record<"available" | "favorite", string> = {
  available:
    "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-emerald-950",
  favorite: "bg-amber-600 text-white dark:bg-amber-400 dark:text-amber-950",
};

export const POOL_LABEL: Record<string, string> = {
  buyer: "Buyers",
  subscriber: "Subscribers",
  org: "Orgs",
};

/** Small coloured dot class per pool, so a row reads like its dot on the map. */
export const POOL_DOT: Record<string, string> = {
  buyer: "bg-sky-500",
  subscriber: "bg-violet-500",
  org: "bg-slate-400",
};
