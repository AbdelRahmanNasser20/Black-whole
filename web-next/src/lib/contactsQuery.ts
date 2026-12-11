// Single source of truth for translating the Respond/Leads view state between
// the URL (shareable/bookmarkable), the `ContactFilters` the API expects, and
// the TanStack table state. Keeping it here means the page stays declarative
// and every filter round-trips through the address bar.

import type { ContactFilters, Tier } from "@/api/types";
import { CONTACT_TAGS } from "@/api/types";

export const PAGE_SIZE = 50;

const TIER_VALUES: Tier[] = ["hot", "warm", "cold", "dead"];

function num(v: string | null): number | undefined {
  if (v === null || v === "") return undefined;
  const n = Number(v);
  return Number.isFinite(n) ? n : undefined;
}

/** Build `ContactFilters` from the current URL search params. */
export function filtersFromParams(p: URLSearchParams): ContactFilters {
  const tier = p.getAll("tier").filter((t): t is Tier =>
    TIER_VALUES.includes(t as Tier)
  );
  // Any slug-shaped key is a valid stage filter: the built-in FSM keys plus
  // display-only custom buckets (custom_<slug>, BWCRM-37).
  const stage = p.getAll("stage").filter((s) => /^[a-z0-9_]+$/.test(s));
  const tag = p.getAll("tag").filter((t) => (CONTACT_TAGS as string[]).includes(t));
  const state = p.getAll("state").map((s) => s.toUpperCase());
  const lists = p.getAll("list");
  const page = Math.max(0, Math.trunc(num(p.get("page")) ?? 0));

  return {
    tier,
    stage: stage.length ? stage : undefined,
    tag: tag.length ? tag : undefined,
    quote_owed: p.get("quote") === "1" || undefined,
    lists: lists.length ? lists : undefined,
    state: state.length ? state : undefined,
    search: p.get("q") || undefined,
    min_score: num(p.get("min_score")),
    max_score: num(p.get("max_score")),
    min_qty: num(p.get("min_qty")),
    max_qty: num(p.get("max_qty")),
    loc: p.get("loc") || undefined,
    listing: p.get("listing") || undefined,
    platform: p.get("platform") || undefined,
    owner: p.get("owner") || undefined,
    activity_from: p.get("from") || undefined,
    activity_to: p.get("to") || undefined,
    has_phone: p.get("phone") === "1" || undefined,
    has_email: p.get("email") === "1" || undefined,
    has_red_flags: p.get("flags") === "1" || undefined,
    has_pending_draft: p.get("draft") === "1" || undefined,
    include_hidden: p.get("hidden") === "1" || undefined,
    favorites: p.get("fav") === "1" || undefined,
    watchlist: p.get("watch") === "1" || undefined,
    awaiting_reply: p.get("await") === "1" || undefined,
    unserious: p.get("unserious") === "1" || undefined,
    sort: p.get("sort") || "score_qty",
    order: p.get("order") === "asc" ? "asc" : "desc",
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  };
}

/**
 * Translate `ContactFilters` into the query-param object the API expects.
 * The only field whose name differs from its server param is `lists` → `list`
 * (the `/contacts` and `/drafts` endpoints both read `list`, singular). Every
 * other key already matches, so they pass through unchanged. Going through this
 * helper keeps the List facet actually filtering — bypassing it serializes
 * `lists=…`, which FastAPI silently drops.
 */
export function contactFilterParams(
  f: ContactFilters,
): Record<string, unknown> {
  const { lists, ...rest } = f;
  return { ...rest, list: lists };
}

/** Current page index (0-based) encoded in the URL. */
export function pageFromParams(p: URLSearchParams): number {
  return Math.max(0, Math.trunc(num(p.get("page")) ?? 0));
}

/** Number of active filters (excludes sort/page) — drives the Reset/Filters badges. */
export function activeFilterCount(f: ContactFilters): number {
  let n = 0;
  if (f.tier.length) n += f.tier.length;
  if (f.stage?.length) n += f.stage.length;
  if (f.tag?.length) n += f.tag.length;
  if (f.quote_owed) n += 1;
  if (f.lists?.length) n += f.lists.length;
  if (f.state?.length) n += f.state.length;
  if (f.search) n += 1;
  if (f.min_score && f.min_score > 1) n += 1;
  if (f.max_score) n += 1;
  if (f.min_qty) n += 1;
  if (f.max_qty) n += 1;
  if (f.loc) n += 1;
  if (f.listing) n += 1;
  if (f.platform) n += 1;
  if (f.owner) n += 1;
  if (f.activity_from) n += 1;
  if (f.activity_to) n += 1;
  if (f.has_phone) n += 1;
  if (f.has_email) n += 1;
  if (f.has_red_flags) n += 1;
  if (f.has_pending_draft) n += 1;
  if (f.include_hidden) n += 1;
  if (f.favorites) n += 1;
  if (f.watchlist) n += 1;
  if (f.awaiting_reply) n += 1;
  if (f.unserious) n += 1;
  return n;
}

/** Filters that live in the advanced Filters sheet (not the quick toolbar). */
export function advancedFilterCount(f: ContactFilters): number {
  let n = 0;
  if (f.state?.length) n += f.state.length;
  if (f.min_score && f.min_score > 1) n += 1;
  if (f.max_score) n += 1;
  if (f.min_qty) n += 1;
  if (f.max_qty) n += 1;
  if (f.loc) n += 1;
  if (f.listing) n += 1;
  if (f.platform) n += 1;
  if (f.owner) n += 1;
  if (f.activity_from) n += 1;
  if (f.activity_to) n += 1;
  if (f.has_phone) n += 1;
  if (f.has_email) n += 1;
  if (f.has_red_flags) n += 1;
  if (f.has_pending_draft) n += 1;
  if (f.include_hidden) n += 1;
  return n;
}
