// Shared lead-filter state for the Customers (Leads) and Pipeline pages.
//
// Filters round-trip through the URL (shareable/bookmarkable) AND persist to a
// single localStorage key. Because both pages read/write the SAME key and
// restore from it whenever they mount without their own URL filters, a filter
// set on one page automatically "translates over" to the other.

import * as React from "react";
import { useSearchParams } from "@/lib/router-shim";

import type { ContactFilters } from "@/api/types";
import { filtersFromParams } from "./contactsQuery";

// Filters persist here; the key is shared across pages on purpose.
export const FILTER_STORAGE_KEY = "crm-leads-filters";
// Per-visit params that are NOT part of the persisted filter set.
const NON_FILTER_KEYS = new Set(["sel", "page"]);

/** Apply a ContactFilters patch onto a URLSearchParams (in place). */
export function writePatch(n: URLSearchParams, patch: Partial<ContactFilters>) {
  const setOrDelete = (key: string, v: unknown) => {
    if (v === undefined || v === null || v === "" || v === false) n.delete(key);
    else n.set(key, String(v));
  };
  const setArray = (key: string, vals?: string[]) => {
    n.delete(key);
    (vals ?? []).forEach((v) => n.append(key, v));
  };
  if ("tier" in patch) setArray("tier", patch.tier);
  if ("stage" in patch) setArray("stage", patch.stage);
  if ("tag" in patch) setArray("tag", patch.tag);
  if ("quote_owed" in patch) setOrDelete("quote", patch.quote_owed && "1");
  if ("lists" in patch) setArray("list", patch.lists);
  if ("state" in patch) setArray("state", patch.state);
  if ("search" in patch) setOrDelete("q", patch.search);
  if ("min_score" in patch)
    setOrDelete("min_score", patch.min_score && patch.min_score > 1 ? patch.min_score : undefined);
  if ("max_score" in patch) setOrDelete("max_score", patch.max_score);
  if ("min_qty" in patch) setOrDelete("min_qty", patch.min_qty);
  if ("max_qty" in patch) setOrDelete("max_qty", patch.max_qty);
  if ("loc" in patch) setOrDelete("loc", patch.loc);
  if ("listing" in patch) setOrDelete("listing", patch.listing);
  if ("platform" in patch) setOrDelete("platform", patch.platform);
  if ("owner" in patch) setOrDelete("owner", patch.owner);
  if ("activity_from" in patch) setOrDelete("from", patch.activity_from);
  if ("activity_to" in patch) setOrDelete("to", patch.activity_to);
  if ("has_phone" in patch) setOrDelete("phone", patch.has_phone && "1");
  if ("has_email" in patch) setOrDelete("email", patch.has_email && "1");
  if ("has_red_flags" in patch) setOrDelete("flags", patch.has_red_flags && "1");
  if ("has_pending_draft" in patch) setOrDelete("draft", patch.has_pending_draft && "1");
  if ("include_hidden" in patch) setOrDelete("hidden", patch.include_hidden && "1");
  if ("favorites" in patch) setOrDelete("fav", patch.favorites && "1");
  if ("watchlist" in patch) setOrDelete("watch", patch.watchlist && "1");
  if ("awaiting_reply" in patch) setOrDelete("await", patch.awaiting_reply && "1");
  if ("unserious" in patch) setOrDelete("unserious", patch.unserious && "1");
  if ("sort" in patch) setOrDelete("sort", patch.sort === "score_qty" ? undefined : patch.sort);
  if ("order" in patch) setOrDelete("order", patch.order === "asc" ? "asc" : undefined);
}

/**
 * URL + localStorage backed filter state, shared by Leads and Pipeline.
 * Returns the live `ContactFilters`, plus `patch`/`onReset` writers and the raw
 * params (pages still own page-specific keys like `sel`/`page`/sort).
 */
export function useLeadFilters() {
  const [params, setParams] = useSearchParams();

  // Restore saved filters once, only when the URL carries no filters of its own.
  // URL params always win (shared links stay exact); `sel`/`page` are per-visit.
  const restoreDone = React.useRef(false);
  React.useEffect(() => {
    if (restoreDone.current) return;
    restoreDone.current = true;
    const hasUrlFilters = [...params.keys()].some((k) => !NON_FILTER_KEYS.has(k));
    if (hasUrlFilters) return;
    const saved = localStorage.getItem(FILTER_STORAGE_KEY);
    if (!saved) return;
    const savedParams = new URLSearchParams(saved);
    if ([...savedParams.keys()].length === 0) return;
    setParams(
      (prev) => {
        const n = new URLSearchParams(savedParams);
        const sel = prev.get("sel");
        if (sel) n.set("sel", sel);
        return n;
      },
      { replace: true }
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Persist the current filter params (not selection/pagination) on change.
  React.useEffect(() => {
    if (!restoreDone.current) return;
    const n = new URLSearchParams(params);
    NON_FILTER_KEYS.forEach((k) => n.delete(k));
    localStorage.setItem(FILTER_STORAGE_KEY, n.toString());
  }, [params]);

  const filters = React.useMemo(() => filtersFromParams(params), [params]);

  // Filter changes reset to the first page; pagination/selection don't.
  const patch = React.useCallback(
    (next: Partial<ContactFilters>) => {
      setParams(
        (prev) => {
          const n = new URLSearchParams(prev);
          writePatch(n, next);
          n.set("page", "0");
          return n;
        },
        { replace: true }
      );
    },
    [setParams]
  );

  const onReset = React.useCallback(() => {
    setParams(
      (prev) => {
        const n = new URLSearchParams();
        const sel = prev.get("sel");
        if (sel) n.set("sel", sel);
        return n;
      },
      { replace: true }
    );
  }, [setParams]);

  return { params, setParams, filters, patch, onReset };
}
