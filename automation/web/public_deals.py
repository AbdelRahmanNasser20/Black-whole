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

from .. import db, search_terms
from . import deal_lot_urls, deals_query
from deals import auction_comps, real_estate
from deals import sites as deal_sites
from deals.fees import SITE_BUYER_PREMIUM, fee_model_from_env
from deals.quantity import lot_quantity, seating_count, unit_price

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
    "first_seen_at, lat, lng, site, native_id, hero_image_url, native_category_id"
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
# "Biggest lots first". Not a SQL column: the quantity is parsed from the title at read
# time (deals/quantity.py), so this sort reads the matching deal_lots rows up to a fixed
# cap, ranks them in Python with the snapshot half, then pages. Past the cap the response
# says `truncated`; with nothing to narrow the feed it is refused (see `resolve_sort`).
QTY = "qty"
QTY_SORT_ROW_CAP = 1000
PER_PAGE_CHOICES = (25, 50, 100)
MAX_PAGE = 400
PINS_CAP = 5000
CACHE_TTL = 300
CACHE_MAX = 256                   # memo entries; each pins entry is up to PINS_CAP points
GOVDEALS = "govdeals"

_CACHE: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    _CACHE.clear()


def _cached(key: str, loader):
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    value = loader()
    _CACHE.pop(key, None)                     # a reload goes to the back of the line
    while len(_CACHE) >= CACHE_MAX:           # every distinct pins query is a key: drop the oldest
        _CACHE.pop(next(iter(_CACHE)), None)
    _CACHE[key] = (now, value)
    return value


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
# The map itself lives in deals/sites.py (`STAR_PREFIX`), next to the rule for which
# sites key on the whole native id (`STAR_FULL_ID`: their lot numbers repeat per auction).
FAVORITE_PREFIX: dict[str, str] = dict(deal_sites.STAR_PREFIX)


def favorite_keys(*, site: Any = None, native_id: Any = None,
                  asset_id: Any = None, account_id: Any = None) -> list[str]:
    """Every `auction_favorites.asset_id` value that can mean this lot."""
    keys: list[str] = []
    if asset_id is not None and account_id is not None:
        keys.append(f"{asset_id}/{account_id}")
    star = deal_sites.star_key(site, native_id)
    if star:
        keys.append(star)
    return keys


# SQL twin of `favorite_keys` for a `deal_lots` row. Constants only (the map
# above is code, never input); a site with no prefix yields NULL, which IN ignores.
_FAVORITE_KEYS_SQL = (
    "deal_lots.asset_id::text || '/' || deal_lots.account_id::text, "
    "CASE deal_lots.site "
    + "".join(
        f"WHEN '{site}' THEN '{prefix}:' || "
        + ("deal_lots.native_id " if site in deal_sites.STAR_FULL_ID
           else "regexp_replace(deal_lots.native_id, '^.*/', '') ")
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


# ── sources that live in deal_lots ───────────────────────────────────────────
# `deal_lots.site` is the source. One virtual source on top: GovDeals Canada. Its
# lots come in with the GovDeals sweep (site 'govdeals', currency_code 'CAD'), so
# the label, the link and the site filter are derived at read time; nothing is
# stored twice and no migration is needed.
USD = "USD"
GOVDEALS_CA = "govdeals_ca"
_CA_CURRENCY = "CAD"
# Price columns that a public row may only carry for a USD lot: every public
# surface prints them with a "$".
PRICE_KEYS = ("current_bid", "final_bid", "unit_bid", "landed_cost", "unit_landed")
# The same rule in SQL, for a reader that selects the bid straight from deal_lots.
USD_BID_SQL = "CASE WHEN deal_lots.currency_code = 'USD' THEN deal_lots.current_bid END"


def deal_lot_sites() -> tuple[str, ...]:
    """Sources whose public rows come from `deal_lots` (deals/sites.py, switched on)."""
    return tuple(deal_sites.enabled_sites()) + (GOVDEALS_CA,)


def is_canada(site: Any, currency: Any) -> bool:
    return (site or GOVDEALS) == GOVDEALS and str(currency or "").upper() == _CA_CURRENCY


def source_label(site: Any, currency: Any = None) -> str:
    """The name shown for a deal_lots row's source."""
    if is_canada(site, currency):
        return deal_sites.SITES[GOVDEALS_CA].name
    spec = deal_sites.SITES.get(str(site or GOVDEALS))
    return spec.name if spec else str(site or "")


def source_url(row: dict) -> str | None:
    """The auction site's own page for a deal_lots row (`site` or `source` + ids)."""
    site = row.get("site") or row.get("source") or GOVDEALS
    if is_canada(site, row.get("currency_code")):
        site = GOVDEALS_CA
    try:
        return deal_sites.lot_url({**row, "site": site})
    except Exception:  # noqa: BLE001 - a row we cannot link still renders
        return None


def usd_only(row: dict) -> dict:
    """Blank every price of a row that is not in USD and flag it. In place."""
    if row.get("currency_code") != USD:
        for k in PRICE_KEYS:
            if k in row:
                row[k] = None
        row["price_on_source"] = True
    return row


def site_where(site: str | None) -> tuple[str, list]:
    """SQL for the `site` filter on deal_lots ('' when there is none)."""
    if not site:
        return "", []
    if site == GOVDEALS_CA:
        return " AND deal_lots.site = %s AND deal_lots.currency_code = %s", [GOVDEALS, _CA_CURRENCY]
    if site == GOVDEALS:
        return (" AND deal_lots.site = %s AND deal_lots.currency_code IS DISTINCT FROM %s",
                [GOVDEALS, _CA_CURRENCY])
    return " AND deal_lots.site = %s", [site]


# ── query building ───────────────────────────────────────────────────────────

def clean_subcategory(category, subcategory) -> str | None:
    """The sub-category filter, or None. It exists only inside real estate and
    only for a value on the closed list; anything else is no filter."""
    sub = str(subcategory or "").strip().lower()
    return sub if category == real_estate.CATEGORY and sub in real_estate.SUBCATEGORIES else None


def build_public_where(*, q=None, category=None, state=None, max_bids=None,
                       ending_within=None, status="active", min_price=None,
                       max_price=None, bbox=None, origin=None, site=None,
                       subcategory=None) -> tuple[str, list]:
    where, args = deals_query.build_where(
        q=q, category=category, state=state, max_bids=max_bids,
        ending_within=ending_within, status=status, min_price=min_price,
        max_price=max_price, bbox=bbox, search_fields=("title",),
    )
    sub = clean_subcategory(category, subcategory)
    if sub:                           # derived, not stored: the same rules as real_estate.subcategory
        expr, sub_args = real_estate.subcategory_sql()
        where, args = f"{where} AND ({expr}) = %s", [*args, *sub_args, sub]
    ex_where, ex_args = exclusion_where()
    where, args = f"{where} AND {ex_where}", [*args, *ex_args]
    s_where, s_args = site_where(site)
    where, args = where + s_where, args + s_args
    if min_price is not None or max_price is not None:
        # A price bound is a dollar amount: a CAD bid is not comparable to it.
        where += " AND deal_lots.currency_code = %s"
        args.append(USD)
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
    """ORDER BY for the deal_lots half. `bid` ranks USD bids only: a bid in another
    currency (GCSurplus, GovDeals Canada = CAD) is not a dollar amount, so it sorts with
    the lots that have none, exactly where `_merge_sorted` puts its blanked row."""
    col, direction = public_sort(sort, direction)
    expr = USD_BID_SQL if col == "current_bid" else col
    return f"ORDER BY {expr} {direction.upper()} NULLS LAST"


def resolve_sort(sort: str | None, *, q=None, narrowed: bool = False) -> str:
    """The sort a request gets. No sort asked: biggest lots first for a keyword, else
    closing time. `qty` with no keyword and no narrowing filter would rank the whole
    feed, so it falls back to `ends` (the response's `sort` says which one ran)."""
    keyword = bool(search_terms.terms(q))
    if not sort:
        return QTY if keyword else "ends"
    if sort == QTY:
        return QTY if keyword or narrowed else "ends"
    return sort if sort in PUBLIC_SORTS else "ends"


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
    # ...and its real name and link (a K-BID lot must not say "GovDeals" or link there).
    row["source_name"] = source_label(site, row.get("currency_code"))
    row["url"] = row["govdeals_url"] = source_url(row) or row["govdeals_url"]
    if site not in SITE_BUYER_PREMIUM:   # no fixed premium on file: never a guessed landed cost
        row["landed_cost"] = row["unit_landed"] = None
    usd_only(row)                        # a "$" is a USD amount, or nothing
    from . import deals_sources
    row["photo_url"] = deals_sources.deal_photo_url(site, hero)
    row["subcategory"] = (real_estate.subcategory(row.get("title"), row.pop("native_category_id", None))
                          if row.get("canonical_category") == real_estate.CATEGORY else None)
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
    """Does the `deal_lots` half take part under this `site` filter? True for no
    filter and for every source stored there (GovDeals, TXAuction, K-BID, ...);
    the caller narrows the SQL with `site_where` / `build_public_where(site=)`."""
    return not site or site in deal_lot_sites()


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


def _qty_sorted(rows: list[dict], direction: str) -> list[dict]:
    """Biggest lot first (smallest for `asc`), ties by closing time. A lot whose title
    states no count comes after every lot that states one. The count is the row's
    `quantity` when the title states it outright, else `seating_count` (rank-only)."""
    last = datetime.max.replace(tzinfo=timezone.utc)
    sign = 1 if direction == "asc" else -1

    def key(r):
        n = r.get("quantity") if r.get("quantity_source") != "default" else seating_count(r.get("title"))
        end = r.get("end_utc") or last
        return (not n, sign * (n or 0), end if end.tzinfo else end.replace(tzinfo=timezone.utc))
    return sorted(rows, key=key)


def _snapshot_rows(*, status, q, category, state, max_bids, ending_within,
                   min_price, max_price, bbox, site, now, origin=None, subcategory=None) -> list[dict]:
    from . import deals_sources
    if site and site == GOVDEALS:
        return []
    return deals_sources.apply_filters(
        deals_sources.lots(status, now=now), q=q, category=category, state=state,
        max_bids=max_bids, ending_within=ending_within, min_price=min_price,
        max_price=max_price, bbox=bbox, site=site, now=now, origin=_origin_tuple(origin),
        subcategory=clean_subcategory(category, subcategory))


# ── reads ────────────────────────────────────────────────────────────────────

def fetch_page(*, q=None, category=None, state=None, max_bids=None,
               ending_within=None, status="active", min_price=None,
               max_price=None, bbox=None, site=None, sort=None, dir=None,
               page=1, per_page=25, origin=None, subcategory=None) -> dict:
    page, per_page = clamp_page(page, per_page)
    sort = resolve_sort(sort, q=q, narrowed=any(
        v not in (None, "") for v in (category, state, site, ending_within, bbox, origin)))
    by_qty = sort == QTY
    col, direction = public_sort(sort, dir)
    truncated = False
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
            max_price=max_price, bbox=bbox, origin=origin, site=site, subcategory=subcategory)
        order = public_order(sort, direction)
        # Top-N (N = page × per_page) from SQL is enough: anything in the true
        # top N of the union is either in deal_lots' top N or in the snapshot set.
        # `qty` has no SQL column: read the matching set (soonest to close first) up to the cap.
        limit = page * per_page
        if by_qty:
            order, limit = "ORDER BY end_utc ASC NULLS LAST", QTY_SORT_ROW_CAP + 1
        with db.connect() as conn:
            rows = conn.execute(
                f"SELECT {PUBLIC_COLS} FROM deal_lots WHERE {where} {order} LIMIT %s",
                (*args, limit),
            ).fetchall()
            truncated = by_qty and len(rows) > QTY_SORT_ROW_CAP
            if by_qty and not truncated:
                gd_total = len(rows)                      # the whole set is in hand: no count query
            else:
                gd_total = conn.execute(
                    f"SELECT count(*) AS c FROM deal_lots WHERE {where}", tuple(args)
                ).fetchone()["c"]
        gd_rows = [enrich_public(_with_source(dict(r)), fees) for r in (rows[:QTY_SORT_ROW_CAP] if by_qty else rows)]
    snap = [enrich_snapshot(r, fees) for r in _snapshot_rows(
        status=status, q=q, category=category, state=state, max_bids=max_bids,
        ending_within=ending_within, min_price=min_price, max_price=max_price,
        bbox=bbox, site=site, now=now, origin=origin, subcategory=subcategory)]
    if by_qty:
        merged = _qty_sorted(gd_rows + snap, dir if dir in ("asc", "desc") else "desc")
    else:
        merged = _merge_sorted(gd_rows + snap, col, direction)
    total = gd_total + len(snap)
    start = (page - 1) * per_page
    out = {
        "rows": merged[start:start + per_page],
        "total": total, "page": page, "per_page": per_page,
        "pages": max(1, -(-total // per_page)),
        "sort": sort,                         # the sort that ran (a refused `qty` reads "ends")
    }
    if truncated:                             # `qty` ranked the first QTY_SORT_ROW_CAP deal_lots rows only
        out["truncated"] = True
    if origin:
        out["near"] = {"label": origin["label"], "resolved": True, "radius": origin["radius"],
                       "lat": origin["lat"], "lng": origin["lng"]}
    return out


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
# is memoised: the result depends on the caller, so it must never enter _CACHE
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
            if r is None or r.get("canonical_category") in auction_comps.NO_SCORE_CATEGORIES:
                continue              # real estate: no score, no max bid (27 old verdicts exist)
            if v.get("flip_score") is not None:
                r["flip_score"] = float(v["flip_score"])
            mb = _max_bid_50(v.get("flip"))
            if mb is not None:
                r["max_bid"] = mb
    return rows


def fetch_pins(*, q=None, category=None, state=None, max_bids=None,
               ending_within=None, status="active", min_price=None,
               max_price=None, site=None, origin=None, subcategory=None) -> dict:
    params = dict(q=q, category=category, state=state, max_bids=max_bids,
                  ending_within=ending_within, status=status,
                  min_price=min_price, max_price=max_price, site=site,
                  subcategory=clean_subcategory(category, subcategory))
    o = _origin_tuple(origin)
    key = "pins:" + json.dumps({**params, "origin": o}, sort_keys=True, default=str)
    if origin and not origin.get("resolved"):
        return {"points": [], "capped": False, "near": {"label": origin["label"], "resolved": False}}

    def load():
        from . import deals_sources
        now = datetime.now(timezone.utc)
        points: list[dict] = []
        if govdeals_half(site):
            where, args = build_public_where(**params, origin=o)
            points = db.fetch_all(
                "SELECT asset_id, account_id, auction_id, title, current_bid, bid_count, "
                "end_utc, city, state, lat, lng, site, native_id, hero_image_url, currency_code FROM deal_lots "
                f"WHERE {where} AND lat IS NOT NULL AND lng IS NOT NULL "
                "ORDER BY end_utc ASC LIMIT %s",
                (*args, PINS_CAP + 1),
            )
            for p in points:
                p["source"] = p.pop("site", None) or GOVDEALS
                p["source_name"] = source_label(p["source"], p.get("currency_code"))
                p["govdeals_url"] = p["url"] = source_url(p) or (
                    f"https://www.govdeals.com/en/asset/{p['asset_id']}/{p['account_id']}")
                p["viewer_url"] = deal_lot_urls.for_row(p)
                p.pop("native_id", None)
                usd_only(p)
                p.pop("currency_code", None)
                # The SOURCE site's own photo link, like a feed row; the route strips it by site setting.
                p["photo_url"] = deals_sources.deal_photo_url(p["source"], p.pop("hero_image_url", None))
        for r in _snapshot_rows(status=status, q=q, category=category, state=state,
                                max_bids=max_bids, ending_within=ending_within,
                                min_price=min_price, max_price=max_price, bbox=None,
                                site=site, now=now, origin=origin, subcategory=subcategory):
            if r["lat"] is None or r["lng"] is None:
                continue
            points.append({k: r.get(k) for k in (
                "asset_id", "account_id", "auction_id", "source_lot_id", "title", "current_bid", "bid_count",
                "end_utc", "city", "state", "lat", "lng", "source", "source_name", "url", "viewer_url",
                "photo_url")})
        points = _merge_sorted(points, "end_utc", "asc")
        capped = len(points) > PINS_CAP
        return {"points": points[:PINS_CAP], "capped": capped}

    return _cached(key, load)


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
            by_site = conn.execute(
                "SELECT site AS value, (currency_code = 'CAD') AS cad, count(*) AS count "
                f"FROM deal_lots WHERE {where} GROUP BY 1, 2", tuple(args)).fetchall()
            sub_expr, sub_args = real_estate.subcategory_sql()
            subs = conn.execute(
                f"SELECT ({sub_expr}) AS value, count(*) AS count FROM deal_lots "
                f"WHERE {where} AND canonical_category = %s GROUP BY 1 ORDER BY 2 DESC",
                (*sub_args, *args, real_estate.CATEGORY)).fetchall()
            stats = conn.execute(
                "SELECT count(*) AS tracked, "
                "count(*) FILTER (WHERE outcome_complete IS NOT TRUE AND end_utc > now()) AS active, "
                "count(*) FILTER (WHERE outcome_complete IS TRUE) AS closed, "
                "count(*) FILTER (WHERE outcome = 'no_bid') AS no_bid, "
                "count(DISTINCT state) FILTER (WHERE outcome_complete IS NOT TRUE AND end_utc > now()) AS states, "
                "min(first_seen_at) AS since FROM deal_lots").fetchone()
        cats = [dict(c) for c in cats]
        states = [dict(s) for s in states]
        subs = [dict(s) for s in subs]
        stats = dict(stats)
        sites: dict[str, int] = {}
        names: dict[str, str] = dict(deals_sources.SITES)
        for r in by_site:                # one row per source in deal_lots; Canada split off GovDeals
            key = GOVDEALS_CA if is_canada(r["value"], "CAD" if r.get("cad") else None) else (r["value"] or GOVDEALS)
            sites[key] = sites.get(key, 0) + int(r["count"] or 0)
            names[key] = source_label(r["value"], "CAD" if r.get("cad") else None)
        # The snapshot half: a failed read keeps the GovDeals facets rather than
        # failing the page — the lots endpoint reports its own error.
        try:
            live = deals_sources.lots("active")
            closed = deals_sources.lots("closed")
        except Exception:
            live, closed = [], []
        _bump(cats, (r["canonical_category"] for r in live))
        _bump(states, (r["state"] for r in live))
        _bump(subs, (r.get("subcategory") for r in live))
        for r in live:
            sites[r["source"]] = sites.get(r["source"], 0) + 1
        stats["active"] = int(stats.get("active") or 0) + len(live)
        stats["tracked"] = int(stats.get("tracked") or 0) + len(live) + len(closed)
        stats["closed"] = int(stats.get("closed") or 0) + len(closed)
        stats["no_bid"] = int(stats.get("no_bid") or 0) + sum(1 for r in closed if r["outcome"] == "no_bid")
        stats["states"] = len({s["value"] for s in states})
        site_rows = [{"value": k, "name": names.get(k, k), "count": n}
                     for k, n in sites.items() if n]
        site_rows.sort(key=lambda s: (-s["count"], s["value"]))
        # Sub-categories exist for real estate only; the feed shows them once that chip is on.
        return {"categories": cats, "states": states, "sites": site_rows,
                "subcategories": {real_estate.CATEGORY: subs},
                "stats": stats, "cached_at": time.time()}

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
