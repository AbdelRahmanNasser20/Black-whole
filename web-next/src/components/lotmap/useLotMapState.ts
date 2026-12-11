/**
 * Everything the operator has set on `/map`, in one place.
 *
 * Two homes, on purpose:
 *  - the *selected listing* lives in the URL (`?lot=lot:BOI-600`), so a
 *    Telegram ping or a card link can open the map already pointed at a lot;
 *  - every other preference lives in `localStorage["lotmap:prefs"]`, so the
 *    page comes back the way it was left without cluttering the link.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "@/lib/router-shim";

import type { Pool } from "@/api/lotmap";
import type { OriginPin } from "./MapCanvas";

export type SortKey = "demand" | "closing" | "quantity" | "title";
export type PanelTab = "nearby" | "lists";

export interface LotMapPrefs {
  showAvailable: boolean;
  showFavorites: boolean;
  includeSoldOut: boolean;
  includeEnded: boolean;
  sort: SortKey;
  pools: Pool[];
  tab: PanelTab;
  railCollapsed: boolean;
  panelCollapsed: boolean;
  origin: OriginPin | null;
}

const PREFS_KEY = "lotmap:prefs";

const DEFAULTS: LotMapPrefs = {
  showAvailable: true,
  showFavorites: true,
  includeSoldOut: false,
  includeEnded: false,
  sort: "demand",
  pools: ["buyer", "subscriber", "org"],
  tab: "nearby",
  railCollapsed: false,
  panelCollapsed: false,
  origin: null,
};

function loadPrefs(): LotMapPrefs {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return DEFAULTS;
    const parsed = JSON.parse(raw) as Partial<LotMapPrefs>;
    return { ...DEFAULTS, ...parsed, pools: parsed.pools?.length ? parsed.pools : DEFAULTS.pools };
  } catch {
    return DEFAULTS;
  }
}

export function useLotMapState() {
  const [prefs, setPrefs] = useState<LotMapPrefs>(loadPrefs);
  const [params, setParams] = useSearchParams();

  useEffect(() => {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch {
      /* private mode — prefs just don't persist */
    }
  }, [prefs]);

  const set = useCallback(
    <K extends keyof LotMapPrefs>(key: K, value: LotMapPrefs[K]) =>
      setPrefs((p) => ({ ...p, [key]: value })),
    []
  );

  const selectedKey = params.get("lot");

  /** `replace` so browsing the rail doesn't fill the back button with lots. */
  const selectListing = useCallback(
    (key: string | null) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (key) next.set("lot", key);
          else next.delete("lot");
          return next;
        },
        { replace: true }
      );
    },
    [setParams]
  );

  const togglePool = useCallback(
    (pool: Pool) =>
      setPrefs((p) => ({
        ...p,
        pools: p.pools.includes(pool) ? p.pools.filter((x) => x !== pool) : [...p.pools, pool],
      })),
    []
  );

  const poolSet = useMemo(() => new Set(prefs.pools), [prefs.pools]);

  return { prefs, set, selectedKey, selectListing, togglePool, poolSet };
}

export type LotMapState = ReturnType<typeof useLotMapState>;
