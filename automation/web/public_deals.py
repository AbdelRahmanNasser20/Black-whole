"""Server-side read model for the PUBLIC /deals page ("Surplus Radar").

Two halves, one shape:

* **GovDeals** rows come from `deal_lots` (comps, quantity, outcomes, the
  archived-lot viewer) — paged and filtered in SQL.
* **Every other recorder source** (AllSurplus, GSA, Purple Wave, Public
  Surplus, Municibid, MiBid) comes from `listing_snapshots` through
  `deals_sources` — a 5-min memo of normalised rows, filtered in memory.

`fetch_page` / `fetch_pins` / `fetch_facets` UNION the two. Three rules,
enforced so no caller can forget them:

1. **Operator picks stay private.** Every lot in `tracked_lots` /
   `auction_favorites` / `deal_list_items` (the three places the operator
   marks interest) is hidden from every public surface. Seating lots are
   PUBLIC like any other category (operator decision 2026-11-15);
   `PUBLIC_DEALS_HIDE_SEATING=1` brings the old chair-buyer isolation back
   (seating category + seating words in the title). The SQL form
   (`exclusion_where`) guards `deal_lots`; the table-agnostic form
   (`OperatorPicks` + `is_excluded`) guards the snapshot half.
2. **No verdicts, no home distance, no archived photos.** `PUBLIC_COLS` is
   the allow-list; the LLM verdict join, `DEALS_HOME_*` distance and our own
   archived copies of auction photos never reach a public response. The lot
   page may hotlink the SOURCE site's own photo URL (`lot_pages`), nothing else.
3. **One connection per request; facets/pins cached 5 min.** The pooler
   handshake is ~1.3 s, so rows+count share a connection and the expensive
   whole-table stats are memoized in-process.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any

from .. import db
from . import deal_lot_urls, deals_query, swr
from deals.fees import fee_model_from_env
from deals.quantity import lot_quantity, unit_price

# ── policy (env-overridable, comma lists) ────────────────────────────────────
_DEFAULT_CATS = "seating_furniture"
_DEFAULT_WORDS = ("chair,chairs,seating,stool,stools,bench,benches,pew,pews,"
                  "barstool,barstools,sofa,sofas,couch,couches,banquet")


def _csv(name: str, default: str) -> list[str]:
    raw = os.getenv(name) or default
    return [x.strip() for x in raw.split(",") if x.strip()]


EXCLUDED_CATEGORIES: frozenset[str] = frozenset(_csv("PUBLIC_DEALS_EXCLUDE_CATEGORIES", _DEFAULT_CATS))
_WORDS_ALT = "|".join(re.escape(w) for w in _csv("PUBLIC_DEALS_EXCLUDE_KEYWORDS", _DEFAULT_WORDS))
# Two dialects of the same whole-word regex. Python `re` spells a word boundary
# `\b`; Postgres ARE spells it `\y` — and reads `\b` as BACKSPACE, so the
# Python form matches nothing in SQL (found on the 2026-09-04 live smoke:
# "Salon Chairs" sailed through). Never hand the Python one to the DB.
EXCLUDED_TITLE_RE: str = r"\b(?:" + _WORDS_ALT + r")\b"
EXCLUDED_TITLE_SQL_RE: str = r"\y(?:" + _WORDS_ALT + r")\y"
_TITLE_RX = re.compile(EXCLUDED_TITLE_RE, re.I)

PUBLIC_COLS = (
    "asset_id, account_id, auction_id, title, canonical_category, "
    "native_category_name, city, state, bid_count, current_bid, currency_code, "
    "end_utc, outcome, final_bid, final_bid_count, outcome_complete, "
    "first_seen_at, lat, lng, site, native_id, hero_image_url"
)
# `hero_image_url` is the SOURCE site's own photo link (never archived_hero_url /
# gallery_urls, our private copies). It leaves as `photo_url` after
# deals_sources.safe_photo_url, like a snapshot row — the feed card hotlinks it
# under the same site setting as the lot page (lot_pages.show_photos).

# ZIP + miles ("near me"): (lat, lng, radius_mi). Resolved once per request from
# the typed place by `resolve_origin`; a place that does not resolve is an
# empty result with `near.resolved = False`, never a silent "everything".
RADIUS_CHOICES = (25, 50, 100, 250, 500)
RADIUS_MAX = 1000
_ORIGIN_SQL = ("2 * 3958.8 * asin(sqrt(power(sin((radians(lat) - radians(%s)) / 2), 2) "
               "+ cos(radians(%s)) * cos(radians(lat)) * power(sin((radians(lng) - radians(%s)) / 2), 2))) <= %s")


def resolve_origin(near: str | None, radius: float | None) -> dict | None:
    """None when nothing was typed. `{"lat","lng","radius","label","resolved"}`
    otherwise; `resolved` False when the place is unknown (lat/lng None)."""
    if not near or not str(near).strip():
        return None
    from automation.alerts import geo
    label = str(near).strip()[:80]
    try:
        r = float(radius) if radius is not None else 100.0
    except (TypeError, ValueError):
        r = 100.0
    r = max(1.0, min(r, float(RADIUS_MAX)))
    city, state, zip_code = geo.parse_place(label)
    lat, lng, _prec = geo.resolve_place(city, state, zip_code)
    if lat is None:
        return {"label": label, "radius": r, "lat": None, "lng": None, "resolved": False}
    return {"label": label, "radius": r, "lat": float(lat), "lng": float(lng), "resolved": True}


def _origin_tuple(origin: dict | None):
    if not origin or not origin.get("resolved"):
        return None
    return (origin["lat"], origin["lng"], origin["radius"])


# A state is "plausible" for a radius search when its centroid lies within the
# radius plus half a big state. A lot whose stored point sits inside the circle
# but whose state is nowhere near it is bad source data (GovDeals gives some
# remarketing accounts one fixed Phoenix point for Indiana and Pennsylvania
# lots, 2026-11-19: 12 accounts, 48,951 rows) — the state wins, the point loses.
STATE_SLACK_MI = 450.0


def plausible_states(lat: float, lng: float, radius: float) -> list[str]:
    from automation.alerts import geo
    return sorted(code for code, (slat, slng) in geo.STATE_CENTROIDS.items()
                  if geo.haversine_miles(lat, lng, slat, slng) <= radius + STATE_SLACK_MI)
PUBLIC_SORTS = {"ends": "end_utc", "newest": "first_seen_at",
                "bid": "current_bid", "bids": "bid_count"}
PER_PAGE_CHOICES = (25, 50, 100)
MAX_PAGE = 400
PINS_CAP = 5000
CACHE_TTL = 300
GOVDEALS = "govdeals"

# Pins + facets memo. Stale-while-revalidate (swr.py): an expired answer is
# served at once while one background reload runs, so no visitor waits on the
# 15-40 s reads every 5 minutes. A cold key still loads in the caller's thread.
# A loader returns `swr.Short(value)` for a partial answer (the snapshot memo
# still loading), which is memoised for swr.SHORT_TTL only.
# max_stale: an answer older than MAX_STALE is never served — the reload runs
# inline and a failure answers 503 (no-store), never an old set forever.
MAX_STALE = 6 * CACHE_TTL
_MEMO = swr.Memo("public-deals", CACHE_TTL, max_stale=MAX_STALE)


# Operator picks for a STALE snapshot memo. A memo older than PICKS_TTL is
# re-filtered with picks read at most PICKS_TTL ago (a small read of three tiny
# tables, never served stale: max_stale = ttl), so a lot the operator stars
# leaves every public surface within PICKS_TTL even while the heavy reload
# fails. Unreadable picks raise: nothing is published unfiltered.
PICKS_TTL = 60.0


def _read_operator_picks() -> "OperatorPicks":
    with db.connect() as conn:
        return load_operator_picks(conn)


_PICKS = swr.Memo("operator-picks", PICKS_TTL, max_stale=PICKS_TTL)


def current_operator_picks() -> "OperatorPicks":
    return _PICKS.get("all", lambda: _read_operator_picks())


def clear_cache() -> None:
    _MEMO.clear()
    _PICKS.clear()


def _cached(key: str, loader):
    return _MEMO.get(key, loader)


def _cached_with_age(key: str, loader):
    return _MEMO.get_with_age(key, loader)


# ── exclusion policy ─────────────────────────────────────────────────────────

def hide_seating() -> bool:
    """Seating lots are public since 2026-11-15 (operator decision). Set
    PUBLIC_DEALS_HIDE_SEATING=1 to hide them again (category + title words)."""
    return os.getenv("PUBLIC_DEALS_HIDE_SEATING", "").strip() == "1"


# ── the keys a star can be stored under ──────────────────────────────────────
# `tracked_lots` and `deal_list_items` key on deal_lots' own integer ids (real
# for GovDeals / AllSurplus, synthetic for every other site), so an id join
# covers every source. `auction_favorites.asset_id` is TEXT and has two shapes:
#   GovDeals / AllSurplus   "<asset_id>/<account_id>"
#   every other site        "<prefix>:<last part of the native id>"
#                           (tx:<auction_lot_id>, ps:<auc>, bs:<lot guid> — written by
#                            app.py's favorite-key parser and deals/listings_bridge.asset_key)
# A foreign site's deal_lots row carries synthetic integer ids that never appear
# in a star, so the pair alone hid nothing (PR #174 review). One helper + its SQL
# twin, built from the same constant map.
FAVORITE_PREFIX: dict[str, str] = {"txauction": "tx", "publicsurplus": "ps", "bidspotter": "bs"}


def favorite_keys(*, site: Any = None, native_id: Any = None,
                  asset_id: Any = None, account_id: Any = None) -> list[str]:
    """Every `auction_favorites.asset_id` value that can mean this lot."""
    keys: list[str] = []
    if asset_id is not None and account_id is not None:
        keys.append(f"{asset_id}/{account_id}")
    prefix = FAVORITE_PREFIX.get(str(site or ""))
    last = str(native_id or "").rsplit("/", 1)[-1].strip()
    if prefix and last:
        keys.append(f"{prefix}:{last}")
    return keys


# SQL twin of `favorite_keys` for a `deal_lots` row. Constants only (the map
# above is code, never input); a site with no prefix yields NULL, which IN ignores.
_FAVORITE_KEYS_SQL = (
    "deal_lots.asset_id::text || '/' || deal_lots.account_id::text, "
    "CASE deal_lots.site "
    + "".join(f"WHEN '{site}' THEN '{prefix}:' || regexp_replace(deal_lots.native_id, '^.*/', '') "
              for site, prefix in FAVORITE_PREFIX.items())
    + "END"
)


def exclusion_where() -> tuple[str, list]:
    """SQL fragment (and args) that hides every lot the public must not see:
    the operator's picks always, seating lots only when `hide_seating()`."""
    seat, args = "", []
    if hide_seating():
        seat = ("(canonical_category IS NULL OR canonical_category <> ALL(%s)) "
                "AND COALESCE(title, '') !~* %s AND ")
        args = [sorted(EXCLUDED_CATEGORIES), EXCLUDED_TITLE_SQL_RE]
    where = (
        f"{seat}"
        "NOT EXISTS (SELECT 1 FROM tracked_lots t "
        "  WHERE t.asset_id = deal_lots.asset_id AND t.account_id = deal_lots.account_id) "
        "AND NOT EXISTS (SELECT 1 FROM auction_favorites f "
        f"  WHERE f.asset_id IN ({_FAVORITE_KEYS_SQL})) "
        "AND NOT EXISTS (SELECT 1 FROM deal_list_items li "
        "  WHERE li.asset_id = deal_lots.asset_id AND li.account_id = deal_lots.account_id "
        "    AND li.auction_id = deal_lots.auction_id)"
    )
    return where, args


def seating_where() -> tuple[str, list]:
    """The exact SQL inverse of the category + title half of `exclusion_where`
    (same constants, same args): the operator-only Chairs feed reads
    `deal_lots WHERE {seating_where}`, /deals reads the NOT of it, so a lot is
    in exactly one of the two views. NULL-safe: a NULL category is not seating."""
    return ("(COALESCE(canonical_category = ANY(%s), false) "
            "OR COALESCE(title, '') ~* %s)",
            [sorted(EXCLUDED_CATEGORIES), EXCLUDED_TITLE_SQL_RE])


def is_seating(row: dict) -> bool:
    """Python twin of `seating_where` (category + title). The operator-only
    Chairs feed keeps exactly these lots, whatever the public policy is."""
    if (row.get("canonical_category") or "") in EXCLUDED_CATEGORIES:
        return True
    return bool(_TITLE_RX.search(row.get("title") or ""))


def is_excluded(row: dict) -> bool:
    """Pure half of the PUBLIC policy: a seating lot, and only while
    `hide_seating()` is on. Membership needs the DB — see `is_operator_lot`
    (deal_lots keys) or `is_operator_pick` (any source)."""
    return hide_seating() and is_seating(row)


def is_operator_lot(asset_id: int, account_id: int, auction_id: int, *,
                    site: Any = None, native_id: Any = None) -> bool:
    """Is this `deal_lots` row one the operator tracks, starred or listed?
    Pass the row's `site` + `native_id`: a star on a non-GovDeals lot is stored
    under its prefixed native key (`favorite_keys`), not the integer pair."""
    keys = favorite_keys(site=site, native_id=native_id, asset_id=asset_id, account_id=account_id)
    row = db.fetch_one(
        "SELECT EXISTS (SELECT 1 FROM tracked_lots WHERE asset_id=%s AND account_id=%s) "
        "OR EXISTS (SELECT 1 FROM auction_favorites WHERE asset_id = ANY(%s)) "
        "OR EXISTS (SELECT 1 FROM deal_list_items WHERE asset_id=%s AND account_id=%s AND auction_id=%s) "
        "AS hit",
        (asset_id, account_id, keys, asset_id, account_id, auction_id),
    )
    return bool(row and row["hit"])


# ── operator picks, for public read models that are NOT `deal_lots` ──────────
# `exclusion_where()` joins on deal_lots' integer keys. A read model built on
# another table (the recorder's `listing_snapshots`, behind `deals_sources`)
# cannot use it, so the same rule lives here in a table-agnostic form: load the
# three pick tables once (they are tiny), then test each lot by maestro id pair,
# by native id, by URL and by title. Matching is deliberately greedy — hiding a
# lot the operator did not pick costs nothing, showing one he did is the leak.
PICKS_ROW_CAP = 5000
_MAESTRO_KEY_RE = re.compile(r"^(\d+)/(\d+)(?:/\d+)?$")
_ASSET_URL_RE = re.compile(r"/asset/(\d+)/(\d+)")


def _norm_title(s: Any) -> str:
    return re.sub(r"\W+", " ", str(s or "").lower()).strip()


def _norm_url(u: Any) -> str:
    s = str(u or "").strip().lower().split("#", 1)[0]
    s = re.sub(r"^https?://(www\.)?", "", s)
    return s.rstrip("/")


class OperatorPicks:
    """Everything the operator has starred / tracked / listed, as lookup sets."""
    __slots__ = ("pairs", "ids", "urls", "titles")

    def __init__(self, pairs=(), ids=(), urls=(), titles=()):
        self.pairs = frozenset(pairs)
        self.ids = frozenset(i for i in ids if i)
        self.urls = frozenset(u for u in urls if u)
        self.titles = frozenset(t for t in titles if t)


def load_operator_picks(conn) -> OperatorPicks:
    """Read tracked_lots + auction_favorites + deal_list_items on `conn`.
    Raises on failure — a caller that cannot load the picks must not publish."""
    pairs: set[tuple[int, int]] = set()
    ids: set[str] = set()
    urls: set[str] = set()
    titles: set[str] = set()

    def _link(link: Any) -> None:
        if not link:
            return
        urls.add(_norm_url(link))
        m = _ASSET_URL_RE.search(str(link))
        if m:
            pairs.add((int(m.group(1)), int(m.group(2))))

    for r in conn.execute("SELECT asset_id, account_id, title, url FROM tracked_lots LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        pairs.add((int(r["asset_id"]), int(r["account_id"])))
        titles.add(_norm_title(r.get("title")))
        _link(r.get("url"))
    for r in conn.execute("SELECT asset_id, link, title FROM auction_favorites LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        key = str(r.get("asset_id") or "").strip()
        ids.add(key)
        ids.add(key.split(":", 1)[-1])          # "bs:<uuid>" → "<uuid>"
        m = _MAESTRO_KEY_RE.match(key)
        if m:
            pairs.add((int(m.group(1)), int(m.group(2))))
        titles.add(_norm_title(r.get("title")))
        _link(r.get("link"))
    for r in conn.execute("SELECT asset_id, account_id FROM deal_list_items LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        pairs.add((int(r["asset_id"]), int(r["account_id"])))
    return OperatorPicks(pairs, ids, urls, titles)


def is_operator_pick(picks: OperatorPicks, *, source_lot_id: Any,
                     title: Any = None, url: Any = None) -> bool:
    """True when a lot from ANY source is one the operator marked interest in."""
    key = str(source_lot_id or "").strip()
    if key and (key in picks.ids or key.split(":", 1)[-1] in picks.ids):
        return True
    m = _MAESTRO_KEY_RE.match(key)
    if m and (int(m.group(1)), int(m.group(2))) in picks.pairs:
        return True
    if url:
        if _norm_url(url) in picks.urls:
            return True
        m = _ASSET_URL_RE.search(str(url))
        if m and (int(m.group(1)), int(m.group(2))) in picks.pairs:
            return True
    t = _norm_title(title)
    return bool(t and t in picks.titles)


# ── query building ───────────────────────────────────────────────────────────

def build_public_where(*, q=None, category=None, state=None, max_bids=None,
                       ending_within=None, status="active", min_price=None,
                       max_price=None, bbox=None, origin=None) -> tuple[str, list]:
    where, args = deals_query.build_where(
        q=q, category=category, state=state, max_bids=max_bids,
        ending_within=ending_within, status=status, min_price=min_price,
        max_price=max_price, bbox=bbox, search_fields=("title",),
    )
    ex_where, ex_args = exclusion_where()
    where, args = f"{where} AND {ex_where}", [*args, *ex_args]
    o = _origin_tuple(origin) if isinstance(origin, dict) else origin
    if o is not None:                 # (lat, lng, radius_mi); a NULL lat never passes
        lat, lng, radius = o
        where += f" AND lat IS NOT NULL AND lng IS NOT NULL AND {_ORIGIN_SQL} AND state = ANY(%s)"
        args += [lat, lat, lng, radius, plausible_states(lat, lng, radius)]
    return where, args


def public_sort(sort: str, direction: str | None) -> tuple[str, str]:
    col = PUBLIC_SORTS.get(sort) or PUBLIC_SORTS["ends"]
    if direction not in ("asc", "desc"):
        direction = "asc" if col == "end_utc" else "desc"
    return col, direction


def public_order(sort: str, direction: str | None) -> str:
    col, direction = public_sort(sort, direction)
    return f"ORDER BY {col} {direction.upper()} NULLS LAST"


def clamp_page(page: int, per_page: int) -> tuple[int, int]:
    per_page = per_page if per_page in PER_PAGE_CHOICES else PER_PAGE_CHOICES[0]
    return max(1, min(int(page or 1), MAX_PAGE)), per_page


def _with_source(row: dict) -> dict:
    """deal_lots.site -> the public `source` field (snapshot rows already carry one)."""
    row["source"] = row.pop("site", None) or GOVDEALS
    return row


def enrich_public(row: dict, fees) -> dict:
    site = row.get("source") or GOVDEALS
    hero = row.pop("hero_image_url", None)
    row = deals_query.enrich(row, fees)  # PUBLIC_COLS already excludes private fields
    row["source"] = site                 # enrich() stamps govdeals; keep the row's real site
    from . import deals_sources
    row["photo_url"] = deals_sources.safe_photo_url(hero)
    # Public rows link the canonical lot page; the id-trio URL is the operator view.
    row["viewer_url"] = deal_lot_urls.for_row(row)
    return row


def enrich_snapshot(row: dict, fees=None) -> dict:
    """Quantity + $/unit for a non-GovDeals row. No landed cost: the fee model
    is GovDeals' buyer premium and we will not invent another site's."""
    qty, src = lot_quantity(row.get("title"))
    row["quantity"] = qty
    row["quantity_source"] = src
    row["unit_bid"] = unit_price(row.get("current_bid"), qty)
    row["landed_cost"] = None
    row["unit_landed"] = None
    return row


def govdeals_half(site: str | None) -> bool:
    """Does the `deal_lots` half take part under this `site` filter?"""
    return not site or site == GOVDEALS


def _merge_sorted(rows: list[dict], col: str, direction: str) -> list[dict]:
    """ORDER BY col direction NULLS LAST, across both halves."""
    def val(r):
        v = r.get(col)
        if isinstance(v, datetime):
            return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
        return float(v) if v is not None else None
    present = [r for r in rows if val(r) is not None]
    present.sort(key=val, reverse=(direction == "desc"))
    return present + [r for r in rows if val(r) is None]


def _snapshot_rows(*, status, q, category, state, max_bids, ending_within,
                   min_price, max_price, bbox, site, now, origin=None) -> tuple[list[dict], list[str]]:
    """(rows, missing sites). Never the heavy snapshot read inside a request: a
    cold memo starts it in the background. Asked for ONE snapshot site, a cold or
    failed memo raises (`Warming` → the route answers 503 warming, never "0 lots").
    For a mixed feed the GovDeals half answers and `missing` names the sites left
    out, so the caller labels the answer partial."""
    from . import deals_sources
    if site and site == GOVDEALS:
        return [], []
    try:
        items = deals_sources.lots(status, now=now, wait=False)
    except Exception:
        if site:
            raise
        return [], sorted(deals_sources.SOURCES)
    return deals_sources.apply_filters(
        items, q=q, category=category, state=state,
        max_bids=max_bids, ending_within=ending_within, min_price=min_price,
        max_price=max_price, bbox=bbox, site=site, now=now, origin=_origin_tuple(origin)), []


def _mark_partial(out: dict, missing: list[str]) -> dict:
    if missing:
        out["partial"] = True
        out["missing_sites"] = list(missing)
    return out


# ── reads ────────────────────────────────────────────────────────────────────

def fetch_page(*, q=None, category=None, state=None, max_bids=None,
               ending_within=None, status="active", min_price=None,
               max_price=None, bbox=None, site=None, sort="ends", dir=None,
               page=1, per_page=25, origin=None) -> dict:
    page, per_page = clamp_page(page, per_page)
    col, direction = public_sort(sort, dir)
    now = datetime.now(timezone.utc)
    fees = fee_model_from_env()
    gd_rows: list[dict] = []
    gd_total = 0
    if origin and not origin.get("resolved"):
        # A typed place we cannot place: say so, show nothing. Not "everything".
        return {"rows": [], "total": 0, "page": 1, "per_page": per_page, "pages": 1,
                "near": {"label": origin["label"], "resolved": False, "radius": origin["radius"]}}
    if govdeals_half(site):
        where, args = build_public_where(
            q=q, category=category, state=state, max_bids=max_bids,
            ending_within=ending_within, status=status, min_price=min_price,
            max_price=max_price, bbox=bbox, origin=origin)
        order = f"ORDER BY {col} {direction.upper()} NULLS LAST"
        # Top-N (N = page × per_page) from SQL is enough: anything in the true
        # top N of the union is either in deal_lots' top N or in the snapshot set.
        with db.connect() as conn:
            rows = conn.execute(
                f"SELECT {PUBLIC_COLS} FROM deal_lots WHERE {where} {order} LIMIT %s",
                (*args, page * per_page),
            ).fetchall()
            gd_total = conn.execute(
                f"SELECT count(*) AS c FROM deal_lots WHERE {where}", tuple(args)
            ).fetchone()["c"]
        gd_rows = [enrich_public(_with_source(dict(r)), fees) for r in rows]
    snap_rows, missing = _snapshot_rows(
        status=status, q=q, category=category, state=state, max_bids=max_bids,
        ending_within=ending_within, min_price=min_price, max_price=max_price,
        bbox=bbox, site=site, now=now, origin=origin)
    snap = [enrich_snapshot(r, fees) for r in snap_rows]
    merged = _merge_sorted(gd_rows + snap, col, direction)
    total = gd_total + len(snap)
    start = (page - 1) * per_page
    out = {
        "rows": merged[start:start + per_page],
        "total": total, "page": page, "per_page": per_page,
        "pages": max(1, -(-total // per_page)),
    }
    if origin:
        out["near"] = {"label": origin["label"], "resolved": True, "radius": origin["radius"],
                       "lat": origin["lat"], "lng": origin["lng"]}
    return _mark_partial(out, missing)


def strip_photos(out: dict) -> dict:
    """The same page without `photo_url` (site setting `deal_lot_photos` off, or
    signed-in only and the caller is anonymous). A copy: `out` may be shared."""
    key = "points" if "points" in out else "rows"     # a pins payload or a feed page
    rows = [{k: v for k, v in r.items() if k != "photo_url"} for r in out.get(key) or []]
    return {**out, key: rows}


def similar_rows(*, category=None, state=None, limit: int = 12) -> list[dict]:
    """Live public lots in one category (and state), soonest to end first — the
    lot page's "similar lots". ONE statement and no count (a lot page is the
    most-crawled URL shape; `fetch_page` pays a second whole-set count). The
    snapshot half comes from the memo only (`deals_sources.peek`), so this never
    starts the heavy snapshot read inside a request."""
    from . import deals_sources
    now = datetime.now(timezone.utc)
    fees = fee_model_from_env()
    where, args = build_public_where(category=category, state=state, status="active")
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT {PUBLIC_COLS} FROM deal_lots WHERE {where} "
            "ORDER BY end_utc ASC NULLS LAST LIMIT %s", (*args, limit)).fetchall()
    out = [enrich_public(_with_source(dict(r)), fees) for r in rows]
    memo = [r for r in (deals_sources.peek("active") or []) if r["end_utc"] and r["end_utc"] > now]
    snap = deals_sources.apply_filters(memo, category=category, state=state, now=now)
    out += [enrich_snapshot(dict(r), fees) for r in snap[:limit]]
    return _merge_sorted(out, "end_utc", "asc")[:limit]


# ── signed-in extras (liquidator platform) ───────────────────────────────────
# Applied AFTER fetch_page, to rows that already passed `exclusion_where()` /
# the snapshot filters, so tenants see exactly the public lot set. Nothing here
# is memoised: the result depends on the caller, so it must never enter _MEMO
# or readcache.

def lot_ref(row: dict) -> tuple[str, str] | None:
    """(source, lot_key) as stored in platform_saved_lots / platform_alert_sends
    (deal_lots.native_id = 'asset/account/auction'). Only deal_lots-backed rows
    get one (any site: govdeals, allsurplus, txauction...): the other recorder sources live solely in listing_snapshots, which
    /platform/saved does not read, so offering Save on them would save a lot the
    saved page could only render as "no longer listed"."""
    if None in (row.get("asset_id"), row.get("account_id"), row.get("auction_id")):
        # A snapshot-only source (GSA, Municibid, ...): its own lot id is the key. The saved
        # page reads these back from the deals_sources memo (platform_routes.platform_saved_page).
        if row.get("source") and row.get("source_lot_id"):
            return str(row["source"]), str(row["source_lot_id"])
        return None
    # The row's real site: the saved page joins deal_lots.site = source.
    return (row.get("source") or GOVDEALS), f"{row['asset_id']}/{row['account_id']}/{row['auction_id']}"


def _max_bid_50(flip) -> float | None:
    """The stored deals/flip.py card's 50%-margin max bid (computed by
    flip.max_bid_for_margin when the verdict was written; not recomputed here)."""
    if isinstance(flip, str):
        try:
            flip = json.loads(flip)
        except ValueError:
            return None
    mb = (flip or {}).get("max_bid") or {}
    v = mb.get("50")
    return float(v) if v is not None else None


def add_platform_extras(rows: list[dict], user_id: str) -> list[dict]:
    """Add source/lot_key/saved (+ flip_score/max_bid where a verdict exists)."""
    from deals import verdict_store
    keys = {}
    for r in rows:
        ref = lot_ref(r)
        if ref:
            r["source"], r["lot_key"] = ref
            if ref[0] == GOVDEALS:
                keys[(r["asset_id"], r["account_id"], r["auction_id"])] = r
    saved = {(x["source"], x["lot_key"]) for x in db.fetch_all(
        "SELECT source, lot_key FROM platform_saved_lots WHERE user_id = %s", (user_id,))}
    for r in rows:
        if "lot_key" in r:
            r["saved"] = (r["source"], r["lot_key"]) in saved
    if keys and verdict_store._has_flip_columns():
        ks = list(keys)
        verdicts = db.fetch_all(
            "SELECT DISTINCT ON (asset_id, account_id, auction_id) "
            "asset_id, account_id, auction_id, flip_score, flip FROM deal_verdicts "
            "WHERE (asset_id, account_id, auction_id) IN ("
            "SELECT * FROM unnest(%s::bigint[], %s::bigint[], %s::bigint[])) "
            "ORDER BY asset_id, account_id, auction_id, analyzed_at DESC",
            ([k[0] for k in ks], [k[1] for k in ks], [k[2] for k in ks]))
        for v in verdicts:
            r = keys.get((v["asset_id"], v["account_id"], v["auction_id"]))
            if r is None:
                continue
            if v.get("flip_score") is not None:
                r["flip_score"] = float(v["flip_score"])
            mb = _max_bid_50(v.get("flip"))
            if mb is not None:
                r["max_bid"] = mb
    return rows


def fetch_pins(*, q=None, category=None, state=None, max_bids=None,
               ending_within=None, status="active", min_price=None,
               max_price=None, site=None, origin=None) -> dict:
    params = dict(q=q, category=category, state=state, max_bids=max_bids,
                  ending_within=ending_within, status=status,
                  min_price=min_price, max_price=max_price, site=site)
    o = _origin_tuple(origin)
    key = "pins:" + json.dumps({**params, "origin": o}, sort_keys=True, default=str)
    if origin and not origin.get("resolved"):
        return {"points": [], "capped": False, "near": {"label": origin["label"], "resolved": False}}

    def load():
        from . import deals_sources
        now = datetime.now(timezone.utc)
        points: list[dict] = []
        if govdeals_half(site):
            where, args = build_public_where(**{k: v for k, v in params.items() if k != "site"}, origin=o)
            points = db.fetch_all(
                "SELECT asset_id, account_id, auction_id, title, current_bid, bid_count, "
                "end_utc, city, state, lat, lng, site, native_id, hero_image_url FROM deal_lots "
                f"WHERE {where} AND lat IS NOT NULL AND lng IS NOT NULL "
                "ORDER BY end_utc ASC LIMIT %s",
                (*args, PINS_CAP + 1),
            )
            for p in points:
                p["source"] = p.pop("site", None) or GOVDEALS
                p["govdeals_url"] = f"https://www.govdeals.com/en/asset/{p['asset_id']}/{p['account_id']}"
                p["url"] = p["govdeals_url"]
                p["viewer_url"] = deal_lot_urls.for_row(p)
                p.pop("native_id", None)
                # The SOURCE site's own photo link, like a feed row; the route strips it by site setting.
                p["photo_url"] = deals_sources.safe_photo_url(p.pop("hero_image_url", None))
        snap_rows, missing = _snapshot_rows(status=status, q=q, category=category, state=state,
                                            max_bids=max_bids, ending_within=ending_within,
                                            min_price=min_price, max_price=max_price, bbox=None,
                                            site=site, now=now, origin=origin)
        for r in snap_rows:
            if r["lat"] is None or r["lng"] is None:
                continue
            points.append({k: r.get(k) for k in (
                "asset_id", "account_id", "auction_id", "source_lot_id", "title", "current_bid", "bid_count",
                "end_utc", "city", "state", "lat", "lng", "source", "source_name", "url", "viewer_url",
                "photo_url")})
        points = _merge_sorted(points, "end_utc", "asc")
        capped = len(points) > PINS_CAP
        out = _mark_partial({"points": points[:PINS_CAP], "capped": capped}, missing)
        return swr.Short(out) if missing else out

    out, age = _cached_with_age(key, load)
    if age > PICKS_TTL:
        # An answer older than PICKS_TTL (the reload may be failing): drop every point the
        # operator has starred since, with picks read at most PICKS_TTL ago. Unreadable
        # picks raise — nothing stale is published unfiltered. Facets are counts only.
        picks = current_operator_picks()
        pts = [p for p in out["points"] if not is_operator_pick(
            picks, source_lot_id=p.get("source_lot_id") or f"{p.get('asset_id')}/{p.get('account_id')}",
            title=p.get("title"), url=p.get("url"))]
        out = {**out, "points": pts}
    return out


def fetch_facets() -> dict:
    def load():
        from . import deals_sources
        where, args = build_public_where(status="active")
        with db.connect() as conn:
            cats = conn.execute(
                "SELECT canonical_category AS value, count(*) AS count FROM deal_lots "
                f"WHERE {where} AND canonical_category IS NOT NULL GROUP BY 1 ORDER BY 2 DESC",
                tuple(args)).fetchall()
            states = conn.execute(
                "SELECT state AS value, count(*) AS count FROM deal_lots "
                f"WHERE {where} AND state IS NOT NULL GROUP BY 1 ORDER BY 2 DESC",
                tuple(args)).fetchall()
            gd_public = conn.execute(
                f"SELECT count(*) AS c FROM deal_lots WHERE {where}", tuple(args)).fetchone()["c"]
            stats = conn.execute(
                "SELECT count(*) AS tracked, "
                "count(*) FILTER (WHERE outcome_complete IS NOT TRUE AND end_utc > now()) AS active, "
                "count(*) FILTER (WHERE outcome_complete IS TRUE) AS closed, "
                "count(*) FILTER (WHERE outcome = 'no_bid') AS no_bid, "
                "count(DISTINCT state) FILTER (WHERE outcome_complete IS NOT TRUE AND end_utc > now()) AS states, "
                "min(first_seen_at) AS since FROM deal_lots").fetchone()
        cats = [dict(c) for c in cats]
        states = [dict(s) for s in states]
        stats = dict(stats)
        sites: dict[str, int] = {GOVDEALS: int(gd_public)}
        # The snapshot half: a failed read keeps the GovDeals facets rather than
        # failing the page — the lots endpoint reports its own error.
        missing: list[str] = []
        try:
            live = deals_sources.lots("active", wait=False)
        except Exception:
            live, missing = [], sorted(deals_sources.SOURCES)
        try:
            closed = deals_sources.lots("closed", wait=False)
        except Exception:
            closed, missing = [], sorted(deals_sources.SOURCES)
        _bump(cats, (r["canonical_category"] for r in live))
        _bump(states, (r["state"] for r in live))
        for r in live:
            sites[r["source"]] = sites.get(r["source"], 0) + 1
        stats["active"] = int(stats.get("active") or 0) + len(live)
        stats["tracked"] = int(stats.get("tracked") or 0) + len(live) + len(closed)
        stats["closed"] = int(stats.get("closed") or 0) + len(closed)
        stats["no_bid"] = int(stats.get("no_bid") or 0) + sum(1 for r in closed if r["outcome"] == "no_bid")
        stats["states"] = len({s["value"] for s in states})
        site_rows = [{"value": k, "name": deals_sources.SITES.get(k, k), "count": n}
                     for k, n in sites.items() if n]
        site_rows.sort(key=lambda s: (-s["count"], s["value"]))
        out = _mark_partial({"categories": cats, "states": states, "sites": site_rows,
                             "stats": stats, "cached_at": time.time()}, missing)
        return swr.Short(out) if missing else out

    return _cached("facets", load)


def _bump(facet: list[dict], values) -> None:
    """Add in-memory counts to a `[{value, count}]` facet list, in place."""
    index = {f["value"]: f for f in facet}
    for v in values:
        if not v:
            continue
        if v in index:
            index[v]["count"] = int(index[v]["count"]) + 1
        else:
            index[v] = {"value": v, "count": 1}
            facet.append(index[v])
    facet.sort(key=lambda f: (-int(f["count"]), str(f["value"])))


# ── operator picks, for public read models that are NOT `deal_lots` ──────────
# `exclusion_where()` joins on deal_lots' integer keys. A read model built on
# another table (the recorder's `listing_snapshots`, behind /platform/api/auctions)
# cannot use it, so the same rule lives here in a table-agnostic form: load the
# three pick tables once (they are tiny), then test each lot by maestro id pair,
# by native id, by URL and by title. Matching is deliberately greedy — hiding a
# lot the operator did not pick costs nothing, showing one he did is the leak.
PICKS_ROW_CAP = 5000
_MAESTRO_KEY_RE = re.compile(r"^(\d+)/(\d+)(?:/\d+)?$")
_ASSET_URL_RE = re.compile(r"/asset/(\d+)/(\d+)")


def _norm_title(s: Any) -> str:
    return re.sub(r"\W+", " ", str(s or "").lower()).strip()


def _norm_url(u: Any) -> str:
    s = str(u or "").strip().lower().split("#", 1)[0]
    s = re.sub(r"^https?://(www\.)?", "", s)
    return s.rstrip("/")


class OperatorPicks:
    """Everything the operator has starred / tracked / listed, as lookup sets."""
    __slots__ = ("pairs", "ids", "urls", "titles")

    def __init__(self, pairs=(), ids=(), urls=(), titles=()):
        self.pairs = frozenset(pairs)
        self.ids = frozenset(i for i in ids if i)
        self.urls = frozenset(u for u in urls if u)
        self.titles = frozenset(t for t in titles if t)


def load_operator_picks(conn) -> OperatorPicks:
    """Read tracked_lots + auction_favorites + deal_list_items on `conn`.
    Raises on failure — a caller that cannot load the picks must not publish."""
    pairs: set[tuple[int, int]] = set()
    ids: set[str] = set()
    urls: set[str] = set()
    titles: set[str] = set()

    def _link(link: Any) -> None:
        if not link:
            return
        urls.add(_norm_url(link))
        m = _ASSET_URL_RE.search(str(link))
        if m:
            pairs.add((int(m.group(1)), int(m.group(2))))

    for r in conn.execute("SELECT asset_id, account_id, title, url FROM tracked_lots LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        pairs.add((int(r["asset_id"]), int(r["account_id"])))
        titles.add(_norm_title(r.get("title")))
        _link(r.get("url"))
    for r in conn.execute("SELECT asset_id, link, title FROM auction_favorites LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        key = str(r.get("asset_id") or "").strip()
        ids.add(key)
        ids.add(key.split(":", 1)[-1])          # "bs:<uuid>" → "<uuid>"
        m = _MAESTRO_KEY_RE.match(key)
        if m:
            pairs.add((int(m.group(1)), int(m.group(2))))
        titles.add(_norm_title(r.get("title")))
        _link(r.get("link"))
    for r in conn.execute("SELECT asset_id, account_id FROM deal_list_items LIMIT %s",
                          (PICKS_ROW_CAP,)).fetchall():
        pairs.add((int(r["asset_id"]), int(r["account_id"])))
    return OperatorPicks(pairs, ids, urls, titles)


def is_operator_pick(picks: OperatorPicks, *, source_lot_id: Any,
                     title: Any = None, url: Any = None) -> bool:
    """True when a lot from ANY source is one the operator marked interest in."""
    key = str(source_lot_id or "").strip()
    if key and (key in picks.ids or key.split(":", 1)[-1] in picks.ids):
        return True
    m = _MAESTRO_KEY_RE.match(key)
    if m and (int(m.group(1)), int(m.group(2))) in picks.pairs:
        return True
    if url:
        if _norm_url(url) in picks.urls:
            return True
        m = _ASSET_URL_RE.search(str(url))
        if m and (int(m.group(1)), int(m.group(2))) in picks.pairs:
            return True
    t = _norm_title(title)
    return bool(t and t in picks.titles)
