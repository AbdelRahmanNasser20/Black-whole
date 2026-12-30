"""Read model for /deals/last-call: every tracked lot that ended cheap.

Two kinds, and a lot is in a kind only when the record says so:

* **no_bid**: the auction closed with zero bids. `deal_lots` rows with
  `outcome = 'no_bid'` and a final bid count of exactly 0, minus any lot whose
  site close record (`lot_archive`) shows a bid; plus zero-bid closes that only
  `lot_archive` holds; plus the other sources' zero-bid closes from the
  `deals_sources` memo. The price shown is the opening bid, never a "sold" price.
* **sold_cheap**: a CONFIRMED sale (`lot_archive`, `outcome = 'sold'`, USD) at or
  under `SHARE` of the comp value from `deals/auction_comps.py`. No comp under
  that module's rules (plus the strong-evidence rules `flip_top` uses) = not in
  this kind. A `deal_lots` final bid alone is never a confirmed price.

Rules, in one place:

* **Public policy first.** `deal_lots` goes through `public_deals.exclusion_where()`,
  `lot_archive` through `public_sold.base_where()` (operator picks hidden, USD),
  the snapshot half is `deals_sources.lots` (already filtered).
* **Allow-list out.** Only the keys `_row` builds leave the server: no verdict,
  no seller or bidder field, no archived photo. `photo_url` is the SOURCE site's
  own link and the route strips it by the `deal_lot_photos` setting.
* **The heavy part never runs in a request.** Scoring every confirmed sale
  against the closed sales takes tens of seconds, so `snapshot()` answers from a
  memo and refreshes it in a daemon thread (same stance as `flip_top`). The memo
  also holds the fixed preview and the true totals, so the free view reads no DB.
* **The paid view pages `deal_lots` in SQL** (the 100k+ no-bid rows do not fit in
  memory) and merges the memo rows. Fast only with the partial index in
  `scripts/sql/041_deal_lots_no_bid_closed_index.sql`; without it each page is a
  table scan (seconds), bounded by `PAGE_TIMEOUT`.
* **Money is per currency.** A non-USD lot keeps its own currency code and never
  joins a price filter or a price sort.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from deals import auction_comps

from .. import db, search_terms
from . import deal_lot_urls, deals_sources, flip_top, lot_pages, public_deals, public_sold

log = logging.getLogger(__name__)

SHARE = 0.5                       # sold at or under half the comp value
PREVIEW = 10                      # rows a visitor with no paid plan sees
PER_PAGE_CHOICES = (25, 50, 100)
MAX_ROWS = 10_000                 # how deep one filter set can be paged
KINDS = ("no_bid", "sold_cheap")
SORTS = ("newest", "cheapest", "discount")
USD = "USD"
TTL = int(os.getenv("LAST_CALL_INTERVAL_SEC", "21600"))   # 6 h: the list moves slowly and the read is heavy
FAIL_BACKOFF = 300
READ_TIMEOUT = "180s"             # the background read
PAGE_TIMEOUT = "20s"              # one paid page

_COLS = ("site, native_id, title, canonical_category, city, state, lat, lng, closed_at, "
         "opening_bid, currency_code, hero_image_url")
# `deal_lots.outcome` comes from the last reading before the lot left the feed. The
# site's own close record wins when it shows a bid (a bid in the last seconds).
NO_BID_SQL = (
    "outcome_complete IS TRUE AND outcome = 'no_bid' "
    "AND COALESCE(final_bid_count, bid_count) = 0 "
    "AND NOT EXISTS (SELECT 1 FROM lot_archive la WHERE la.source = deal_lots.site "
    "  AND la.lot_key = deal_lots.native_id AND la.bid_count > 0)"
)
_ARCHIVE_COLS = ("a.source, a.lot_key, a.title, a.canonical_category, a.city, a.state, "
                 "a.closed_at, a.final_price, d.opening_bid, d.lat, d.lng, d.hero_image_url")
_ARCHIVE_SQL = (
    f"SELECT {_ARCHIVE_COLS} FROM (SELECT source, lot_key, title, canonical_category, city, state, "
    "closed_at, final_price FROM lot_archive WHERE {policy} AND {pick}) a "
    "LEFT JOIN deal_lots d ON d.site = a.source AND d.native_id = a.lot_key {tail}"
)
_SOLD_PICK = "outcome = 'sold' AND final_price > 0 AND closed_at > now() - make_interval(days => %s)"
_QUIET_PICK = "bid_count = 0 AND outcome IN ('no_bid', 'reserve_not_met')"
# deal_lots already lists this close as a no-bid lot: the SQL half serves it.
_QUIET_TAIL = "WHERE (d.outcome_complete IS TRUE AND d.outcome = 'no_bid') IS NOT TRUE"
_COMP_SALES_SQL = (
    "SELECT site, native_id, title, canonical_category, final_bid, "
    "extract(epoch FROM now() - closed_at) / 86400.0 AS age_days "
    "FROM deal_lots WHERE final_bid > 0 AND outcome IN ('sold', 'low_bid') "
    "AND currency_code = 'USD' AND closed_at > now() - make_interval(days => %s) "
    "AND title IS NOT NULL AND canonical_category = ANY(%s)"
)


def enabled() -> bool:
    return os.getenv("LAST_CALL_ENABLED", "1").strip() != "0"


# ── rows ─────────────────────────────────────────────────────────────────────

def _aware(v: Any) -> datetime | None:
    if not isinstance(v, datetime):
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def _num(v: Any) -> float | None:
    return float(v) if v is not None else None


def _row(kind: str, *, source: str, key: str, title: Any, category: Any, city: Any, state: Any,
         lat: Any, lng: Any, closed: Any, opening: Any = None, final: Any = None,
         currency: Any = USD, comp=None, photo: Any = None,
         url: str | None = None, viewer_url: str | None = None) -> dict:
    """The one shape that leaves the server. `final_price` is set for a confirmed
    sale only; `currency` is None when the source did not state one."""
    row = {
        "kind": kind, "source": source, "source_name": lot_pages.SOURCE_NAMES.get(source, source),
        "lot_key": key, "title": str(title or "")[:200], "canonical_category": category,
        "city": city, "state": state, "lat": _num(lat), "lng": _num(lng),
        "closed_at": _aware(closed), "opening_bid": _num(opening),
        "final_price": _num(final) if kind == "sold_cheap" else None,
        "currency": currency or None, "bid_count": 0 if kind == "no_bid" else None,
        "comp_value": None, "comp_count": None, "pct_of_comp": None,
        "viewer_url": viewer_url or deal_lot_urls.build(source, key, title=title, state=state),
        "url": url or lot_pages._source_url(source, key),
        "photo_url": deals_sources.deal_photo_url(source, photo),
    }
    if comp is not None and kind == "sold_cheap":
        row["comp_value"] = comp.comp_value
        row["comp_count"] = comp.comp_count
        row["pct_of_comp"] = round(100.0 * float(final) / comp.comp_value)
    return row


def _from_deal_lot(r: dict) -> dict:
    return _row("no_bid", source=r.get("site") or public_deals.GOVDEALS, key=str(r.get("native_id") or ""),
                title=r.get("title"), category=r.get("canonical_category"), city=r.get("city"),
                state=r.get("state"), lat=r.get("lat"), lng=r.get("lng"), closed=r.get("closed_at"),
                opening=r.get("opening_bid"), currency=r.get("currency_code"), photo=r.get("hero_image_url"))


def _from_archive(kind: str, r: dict, comp=None) -> dict:
    return _row(kind, source=r["source"], key=str(r["lot_key"]), title=r.get("title"),
                category=r.get("canonical_category"), city=r.get("city"), state=r.get("state"),
                lat=r.get("lat"), lng=r.get("lng"), closed=r.get("closed_at"),
                opening=r.get("opening_bid"), final=r.get("final_price"), comp=comp,
                photo=r.get("hero_image_url"))


def _from_snapshot(r: dict) -> dict | None:
    """A zero-bid close from another source (`deals_sources` row, USD by its own rule)."""
    if r.get("outcome") != "no_bid" or r.get("bid_count") != 0:
        return None
    return _row("no_bid", source=r["source"], key=str(r["source_lot_id"]), title=r.get("title"),
                category=r.get("canonical_category"), city=r.get("city"), state=r.get("state"),
                lat=r.get("lat"), lng=r.get("lng"), closed=r.get("end_utc"),
                opening=r.get("current_bid"), photo=r.get("photo_url"),
                url=r.get("url"), viewer_url=r.get("viewer_url"))


def price_of(row: dict) -> float | None:
    """What the lot could be had for: the confirmed price, or the opening bid."""
    return row["final_price"] if row["kind"] == "sold_cheap" else row["opening_bid"]


def is_cheap(final: float, comp) -> bool:
    """Strong, agreeing comps on a named, working item, and the price at or under SHARE of them."""
    return (comp is not None and comp.comp_value > 0 and not comp.damaged
            and comp.comp_count >= auction_comps.STRONG_COMPS
            and comp.p25 > 0 and comp.p75 / comp.p25 <= flip_top.MAX_SPREAD
            and float(final) <= SHARE * comp.comp_value)


def score_sold(conn, sold: list[dict]) -> dict:
    """{row index: CompResult} for confirmed sales, from one streamed pass over
    the closed sales in the same categories. A lot never matches itself."""
    matcher = auction_comps.Matcher()
    for i, r in enumerate(sold):
        words, year = auction_comps.tokens(r["title"])
        if len(words) + (1 if year else 0) < flip_top.MIN_WORDS:
            continue                                    # "Dell Laptops" names no item
        matcher.add_lot((r["source"], str(r["lot_key"])), title=r["title"],
                        category=r["canonical_category"], bid=float(r["final_price"]))
    cats = sorted({r["canonical_category"] for r in sold if r["canonical_category"]})
    if not cats:
        return {}
    with conn.cursor() as cur:
        for sale in cur.stream(_COMP_SALES_SQL, (auction_comps.WINDOW_DAYS, cats)):
            matcher.add_sale(title=sale["title"], category=sale["canonical_category"],
                             price=float(sale["final_bid"]), age_days=float(sale["age_days"]),
                             key=(sale["site"], str(sale["native_id"])))
    by_key = matcher.results()
    return {i: by_key[k] for i, r in enumerate(sold)
            if (k := (r["source"], str(r["lot_key"]))) in by_key}


# ── the background read ──────────────────────────────────────────────────────

def _order(sort: str) -> str:
    if sort == "cheapest":
        return "ORDER BY opening_bid ASC NULLS LAST, closed_at DESC NULLS LAST, native_id"
    return "ORDER BY closed_at DESC NULLS LAST, native_id"


def compute() -> dict:
    """One full read. Slow: call it from the background thread or a script,
    never from a request."""
    a_policy, a_args = public_sold.base_where()
    d_policy, d_args = public_deals.exclusion_where()
    with db.connect() as conn:
        conn.execute(f"SET LOCAL statement_timeout = '{READ_TIMEOUT}'")
        sold = conn.execute(
            _ARCHIVE_SQL.format(policy=a_policy, pick=_SOLD_PICK, tail=""),
            [*a_args, auction_comps.WINDOW_DAYS]).fetchall()
        comps = score_sold(conn, sold) if sold else {}
        quiet = conn.execute(
            _ARCHIVE_SQL.format(policy=a_policy, pick=_QUIET_PICK, tail=_QUIET_TAIL), a_args).fetchall()
        where = f"{NO_BID_SQL} AND {d_policy}"
        head = conn.execute(
            f"SELECT count(*) AS n, min(closed_at) AS since FROM deal_lots WHERE {where}", d_args).fetchone()
        newest = conn.execute(
            f"SELECT {_COLS} FROM deal_lots WHERE {where} {_order('newest')} LIMIT %s",
            [*d_args, PREVIEW]).fetchall()
    rows = [_from_archive("sold_cheap", r, comps[i]) for i, r in enumerate(sold)
            if i in comps and is_cheap(r["final_price"], comps[i])]
    n_cheap = len(rows)
    rows += [_from_archive("no_bid", r) for r in quiet]
    try:
        snap = deals_sources.lots("closed")
    except Exception:  # noqa: BLE001 - the other sources are a bonus, GovDeals still answers
        log.warning("last call: snapshot sources not read", exc_info=True)
        snap = []
    seen = {(r["source"], r["lot_key"]) for r in rows}
    for s in snap:
        r = _from_snapshot(s)
        if r and (r["source"], r["lot_key"]) not in seen:
            seen.add((r["source"], r["lot_key"]))
            rows.append(r)
    sql_total = int(head["n"] or 0)
    preview = _sorted([_from_deal_lot(dict(r)) for r in newest] + rows, "newest")[:PREVIEW]
    since = min([d for d in [_aware(head["since"])] + [r["closed_at"] for r in rows] if d], default=None)
    return {
        "rows": rows, "preview": preview, "sql_total": sql_total,
        "counts": {"no_bid": sql_total + len(rows) - n_cheap, "sold_cheap": n_cheap,
                   "total": sql_total + len(rows),
                   "confirmed_sales": len(sold), "compared": len(comps),
                   "since": since.date().isoformat() if since else None},
        "as_of": datetime.now(timezone.utc).isoformat(),
    }


_lock = threading.Lock()
_memo: dict[str, Any] = {"at": 0.0, "data": None, "refreshing": False, "fail_until": 0.0}


def clear_cache() -> None:
    with _lock:
        _memo.update(at=0.0, data=None, refreshing=False, fail_until=0.0)


def _refresh() -> None:
    try:
        with flip_top.HEAVY_READ:               # never beside the top-deals read
            data = compute()
    except Exception:
        log.warning("last call read failed", exc_info=True)
        data = None
    with _lock:
        _memo["refreshing"] = False
        if data is not None:
            _memo["data"], _memo["at"] = data, time.monotonic()
        else:
            _memo["fail_until"] = time.monotonic() + FAIL_BACKOFF


def snapshot() -> dict | None:
    """The memo, or None before the first read lands. Never blocks, never raises.
    A stale memo still answers while one background read replaces it: a closed
    lot stays closed, so an old list is short, not wrong."""
    with _lock:
        now = time.monotonic()
        data = _memo["data"]
        stale = data is None or now - _memo["at"] >= TTL
        if not enabled() or not stale or _memo["refreshing"] or now < _memo["fail_until"]:
            return data
        _memo["refreshing"] = True
    try:
        threading.Thread(target=_refresh, name="last-call", daemon=True).start()
    except Exception:
        log.warning("last call thread did not start", exc_info=True)
        with _lock:
            _memo["refreshing"] = False
            _memo["fail_until"] = time.monotonic() + FAIL_BACKOFF
    return data


# ── filters, sort, page ──────────────────────────────────────────────────────

def clean_filters(*, kind=None, q=None, category=None, state=None, site=None, min_price=None,
                  max_price=None, closed_from: date | None = None, closed_to: date | None = None,
                  sort=None) -> dict:
    """Request values -> the filter dict every reader takes. Unknown kind/sort = the default."""
    sort = sort if sort in SORTS else "newest"
    kind = kind if kind in KINDS else None
    if sort == "discount":
        kind = "sold_cheap"                 # only a sold lot has a comp to be under
    return {"kind": kind, "q": (q or "").strip() or None, "category": (category or "").strip() or None,
            "state": (state or "").strip().upper() or None, "site": (site or "").strip().lower() or None,
            "min_price": min_price, "max_price": max_price,
            "closed_from": closed_from, "closed_to": closed_to, "sort": sort}


def _priced(f: dict) -> bool:
    return f["min_price"] is not None or f["max_price"] is not None or f["sort"] == "cheapest"


def filter_rows(rows: list[dict], f: dict, origin=None) -> list[dict]:
    """The memo half, filtered in memory (mirror of `build_where`)."""
    out = rows
    if f["kind"]:
        out = [r for r in out if r["kind"] == f["kind"]]
    match = search_terms.matcher(f["q"])                # the live feed's rule (search_terms.py)
    if match:
        out = [r for r in out if match(r["title"])]
    if f["category"]:
        out = [r for r in out if r["canonical_category"] == f["category"]]
    if f["state"]:
        out = [r for r in out if r["state"] == f["state"]]
    if f["site"]:
        out = [r for r in out if r["source"] == f["site"]]
    if _priced(f):                          # one currency, and a price on file
        out = [r for r in out if r["currency"] == USD and price_of(r) is not None]
    if f["min_price"] is not None:
        out = [r for r in out if price_of(r) >= float(f["min_price"])]
    if f["max_price"] is not None:
        out = [r for r in out if price_of(r) <= float(f["max_price"])]
    if f["closed_from"]:
        out = [r for r in out if r["closed_at"] and r["closed_at"].date() >= f["closed_from"]]
    if f["closed_to"]:
        out = [r for r in out if r["closed_at"] and r["closed_at"].date() <= f["closed_to"]]
    if origin is not None:                  # (lat, lng, radius_mi); an unmapped lot drops out
        from automation.alerts import geo
        olat, olng, radius = origin
        ok_states = set(public_deals.plausible_states(olat, olng, radius))
        out = [r for r in out if r["lat"] is not None and r["lng"] is not None
               and (not r["state"] or r["state"] in ok_states)
               and geo.haversine_miles(olat, olng, r["lat"], r["lng"]) <= radius]
    return out


def build_where(f: dict, origin=None) -> tuple[str, list]:
    """The `deal_lots` half: no-bid closes under the public policy, plus the filters."""
    policy, args = public_deals.exclusion_where()
    where = f"{NO_BID_SQL} AND {policy}"
    kw_where, kw_args = search_terms.title_where(f["q"])
    where, args = where + kw_where, [*args, *kw_args]
    if f["category"]:
        where += " AND canonical_category = %s"
        args.append(f["category"])
    if f["state"]:
        where += " AND state = %s"
        args.append(f["state"])
    if f["site"]:
        where += " AND site = %s"
        args.append(f["site"])
    if _priced(f):
        where += " AND currency_code = %s AND opening_bid IS NOT NULL"
        args.append(USD)
    if f["min_price"] is not None:
        where += " AND opening_bid >= %s"
        args.append(f["min_price"])
    if f["max_price"] is not None:
        where += " AND opening_bid <= %s"
        args.append(f["max_price"])
    if f["closed_from"]:
        where += " AND closed_at >= %s"
        args.append(f["closed_from"])
    if f["closed_to"]:
        where += " AND closed_at < %s"
        args.append(f["closed_to"] + timedelta(days=1))
    if origin is not None:
        lat, lng, radius = origin
        where += (f" AND lat IS NOT NULL AND lng IS NOT NULL AND {public_deals._ORIGIN_SQL} "
                  "AND state = ANY(%s)")
        args += [lat, lat, lng, radius, public_deals.plausible_states(lat, lng, radius)]
    return where, args


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _sorted(rows: list[dict], sort: str) -> list[dict]:
    newest = lambda r: -((r["closed_at"] or _EPOCH) - _EPOCH).total_seconds()  # noqa: E731
    if sort == "cheapest":
        return sorted(rows, key=lambda r: (price_of(r) is None, price_of(r) or 0.0, newest(r)))
    if sort == "discount":
        return sorted(rows, key=lambda r: (r["pct_of_comp"] is None, r["pct_of_comp"] or 0, newest(r)))
    return sorted(rows, key=newest)


def clamp_page(page: Any, per_page: Any) -> tuple[int, int]:
    per_page = per_page if per_page in PER_PAGE_CHOICES else PER_PAGE_CHOICES[0]
    try:
        page = int(page or 1)
    except (TypeError, ValueError):
        page = 1
    return max(1, min(page, MAX_ROWS // per_page)), per_page


def _unfiltered(f: dict, origin) -> bool:
    return (origin is None and f["sort"] != "cheapest"
            and not any(f[k] is not None for k in f if k not in ("kind", "sort")))


def fetch_page(f: dict, *, origin: dict | None = None, page=1, per_page=25) -> dict:
    """One page of the full history, for a viewer the route already let in.
    Reads `deal_lots` (bounded by PAGE_TIMEOUT) and merges the memo rows."""
    page, per_page = clamp_page(page, per_page)
    memo = snapshot()
    out = {"access": "full", "rows": [], "total": 0, "total_capped": False, "page": page,
           "per_page": per_page, "pages": 1, "sort": f["sort"], "kind": f["kind"],
           "counts": (memo or {}).get("counts"), "as_of": (memo or {}).get("as_of"),
           "sold_cheap_ready": memo is not None}
    if origin:
        out["near"] = {"label": origin["label"], "resolved": bool(origin.get("resolved")),
                       "radius": origin["radius"]}
        if not origin.get("resolved"):
            return out                      # a place we cannot place: nothing, never everything
    o = public_deals._origin_tuple(origin)
    mem = filter_rows((memo or {}).get("rows") or [], f, o)
    sql_rows: list[dict] = []
    sql_total, capped = 0, False
    if f["kind"] != "sold_cheap":
        where, args = build_where(f, o)
        with db.connect() as conn:
            conn.execute(f"SET LOCAL statement_timeout = '{PAGE_TIMEOUT}'")
            # Top-N (N = page x per_page) is enough: anything in the true top N of
            # the union is in deal_lots' top N or in the memo set.
            sql_rows = conn.execute(
                f"SELECT {_COLS} FROM deal_lots WHERE {where} {_order(f['sort'])} LIMIT %s",
                [*args, page * per_page]).fetchall()
            if memo is not None and _unfiltered(f, o):
                sql_total = memo["sql_total"]           # the exact total, read in the background
            else:
                sql_total = conn.execute(
                    f"SELECT count(*) AS n FROM (SELECT 1 FROM deal_lots WHERE {where} LIMIT %s) s",
                    [*args, MAX_ROWS + 1]).fetchone()["n"]
                capped = sql_total > MAX_ROWS
    rows = [_from_deal_lot(dict(r)) for r in sql_rows]
    have = {(r["source"], r["lot_key"]) for r in rows}
    rows += [r for r in mem if (r["source"], r["lot_key"]) not in have]
    merged = _sorted(rows, f["sort"])
    # Past the cap the count stops: the page says "10,000+" and a narrower filter reaches the rest.
    total = MAX_ROWS if capped else int(sql_total) + len(mem)
    start = (page - 1) * per_page
    out.update(rows=merged[start:start + per_page], total=total, total_capped=capped,
               pages=max(1, min(MAX_ROWS // per_page, -(-total // per_page))))
    return out


def preview() -> dict:
    """The fixed free view: the newest PREVIEW rows and the true totals, from the
    memo only. It takes no filter and no page, so it cannot be walked."""
    memo = snapshot()
    return {"access": "preview", "rows": list((memo or {}).get("preview") or []),
            "total": ((memo or {}).get("counts") or {}).get("total"),
            "counts": (memo or {}).get("counts"), "as_of": (memo or {}).get("as_of"),
            "page": 1, "pages": 1, "per_page": PREVIEW, "warming": memo is None}


def strip_photos(out: dict) -> dict:
    """The same answer without `photo_url`. A copy: the preview rows are the memo's own."""
    return {**out, "rows": [{k: v for k, v in r.items() if k != "photo_url"} for r in out["rows"]]}
