"""Competitors tab: the daily rival-listing snapshot, one row per day in `market_snapshots`.

The sweep runs on the operator's Mac and keeps its history in local JSON; the site cannot see that. Once a day
`scripts/push_competitors.py` turns those records into one snapshot here, and `GET /api/market/competitors`
(admin-walled) reads the newest one. This module never fetches a listing site and never writes `inventory`.

`build()` is pure. Our own prices are NOT in the snapshot: `our_lots()` reads them live, through an explicit
column list (never `*`, never the storage note).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

from automation import db

KEEP_DAYS = 14           # older snapshots are deleted on save: the payload is a cache, not an archive
GONE_DAYS = 7            # how long a listing that left ("gone" filter) and a price change (old price) stay visible
STALE_HOURS = 28         # the sweep is daily at 07:00; past this the page says so
DESC_CAP, PHOTO_CAP, EBAY_MIN_QTY = 2000, 12, 20

# (id, name, states it owns, sweep cities that feed it, one-state market?)
_M = [
    ("PHX", "Phoenix", ("AZ",), ("Phoenix, AZ",), True),
    ("ATL", "Atlanta", ("GA",), ("Atlanta, GA",), True),
    ("CA", "Southern California", ("CA",), ("Los Angeles, CA", "San Diego, CA"), True),
    ("OH", "Columbus / Ohio", ("OH",), ("Columbus, OH", "Cincinnati, OH"), True),
    ("BAL", "Baltimore, MD", ("MD", "PA"), ("Baltimore, MD",), False),
    ("DC", "Washington DC / MD", ("DC", "VA", "MD"), ("Washington, DC",), False),
    ("MIA", "Miami", ("FL",), ("Miami, FL",), False),
    ("ORL", "Orlando", ("FL",), ("Orlando, FL",), False),
    ("TPA", "Tampa", ("FL",), ("Tampa, FL",), False),
    ("HOU", "Houston", ("TX",), ("Houston, TX",), False),
    ("DAL", "Dallas", ("TX",), ("Dallas, TX",), False),
    ("SAT", "San Antonio", ("TX",), ("San Antonio, TX",), False),
    ("AUS", "Austin", ("TX",), ("Austin, TX",), False),
    ("CHI", "Chicago", ("IL",), ("Chicago, IL",), True),
    ("NYC", "New York", ("NY", "NJ", "CT"), ("New York, NY",), False),
]
MARKETS = [{"id": i, "name": n} for i, n, *_ in _M]
OTHER_MARKETS = [{"id": "EB", "name": "eBay, all US"}, {"id": "UP", "name": "UsedPews.org"}]
SOURCES = {"fb": "Facebook", "cl": "Craigslist", "eb": "eBay", "up": "UsedPews"}
_BY_STATE = {st: i for i, _n, states, _c, single in _M if single for st in states}
_BY_SWEEP = {c: (i, states) for i, _n, states, cities, _s in _M for c in cities}
_STATE_NAMES = {
    "arizona": "AZ", "georgia": "GA", "california": "CA", "ohio": "OH", "illinois": "IL", "florida": "FL",
    "texas": "TX", "maryland": "MD", "virginia": "VA", "new york": "NY", "new jersey": "NJ",
    "connecticut": "CT", "pennsylvania": "PA", "district of columbia": "DC",
}


# ── one record → one row (pure) ──────────────────────────────────────────────

def _state(*places: str | None) -> str | None:
    for p in places:
        if p and "," in p:
            tail = p.rsplit(",", 1)[1].strip()
            return _STATE_NAMES.get(tail.lower(), tail.upper())
    return None


def market_of(r: dict, ranks: dict[str, list[str]] | None = None) -> str | None:
    """The market a listing belongs to. `ranks[id]` = the sweep cities that showed it, best position first:
    one post is often shown to several cities of a state, and the best position is the nearest one."""
    if r.get("source") == "eb":
        return "EB"
    if r.get("source") == "up":
        return "UP"
    st = _state(r.get("place"), r.get("city"), r.get("search_city"))
    if st in _BY_STATE:
        return _BY_STATE[st]
    for label in [*(ranks or {}).get(r["listing_id"], []), r.get("search_city")]:
        market, states = _BY_SWEEP.get(label, (None, ()))
        if market and st in states:
            return market
    return None


def ranks_from_raw(raw: dict[str, list[dict]]) -> dict[str, list[str]]:
    seen: dict[str, list[tuple[int, str]]] = {}
    for label, items in raw.items():
        if label in _BY_SWEEP:
            for pos, it in enumerate(items):
                seen.setdefault(str(it.get("id")), []).append((pos, label))
    return {k: [label for _, label in sorted(v)] for k, v in seen.items()}


def is_ours(r: dict, own_sellers=(), own_ids=()) -> bool:
    """Facebook sometimes hides the seller name, so a post once known as ours stays ours by its id."""
    seller = (r.get("seller_hint") or "").strip().lower()
    return bool(r.get("is_ours") or r["listing_id"] in own_ids
                or (seller and seller in {s.strip().lower() for s in own_sellers}))


def _is_rival(r: dict) -> bool:
    if r.get("dup_of") or r.get("unverified") or r.get("is_sold"):
        return False
    if r.get("source") == "eb" and (r.get("quantity") or 0) < EBAY_MIN_QTY:
        return False                       # eBay singles are retail prices, not bulk lots
    rel = r.get("relevant")
    return rel if rel is not None else r.get("chair_type") != "other"


def _prices(r: dict, since: str = "") -> tuple[float | None, float | None]:
    """(price per chair now, the price before it when it changed on or after `since`). The per-chair price can be read from an old description:
    when it equals an EARLIER asking price, the seller has changed it since and the newest one is true."""
    hist = [h for h in r.get("price_history") or [] if h.get("p")]
    now = r.get("price_per_chair")
    if len(hist) < 2:
        return now, None
    if now in [h["p"] for h in hist[:-1]]:
        now = hist[-1]["p"]
    return now, hist[-2]["p"] if hist[-1]["p"] == now and hist[-1]["d"] >= since else None


def _https(u) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") else None


def to_row(r: dict, market: str, since: str = "") -> dict:
    price, was = _prices(r, since)
    photos = [u for u in map(_https, r.get("photos") or [r.get("photo")]) if u][:PHOTO_CAP]
    return {
        "id": r["listing_id"], "market": market, "source": SOURCES.get(r.get("source") or "fb", "Other"),
        "title": r.get("title") or "", "place": r.get("place") or r.get("city") or "",
        "seller": r.get("seller_hint") or "", "url": _https(r.get("url")),
        "qty": r.get("quantity") or None, "price": price, "was": was, "type": r.get("chair_type") or "other",
        "photos": photos, "desc": (r.get("detail_desc") or r.get("description") or "")[:DESC_CAP],
        "condition": r.get("condition") or "", "posted": (r.get("posted_at") or "")[:10] or None,
        "first_seen": (r.get("first_seen") or "")[:10] or None, "gone": (r.get("gone_at") or "")[:10] or None,
        "history": [h["p"] for h in r.get("price_history") or [] if h.get("p")],
        "wanted": bool(r.get("wanted")),
    }


def build(records, day: str, *, raw=None, own_sellers=(), own_ids=()) -> dict:
    """The day's snapshot: every rival chair listing in our markets. The page does the filtering."""
    records = list(records)
    ranks = ranks_from_raw(raw or {})
    cutoff = (date.fromisoformat(day) - timedelta(days=GONE_DAYS)).isoformat()
    rows = []
    for r in records:
        gone = (r.get("gone_at") or "")[:10]
        if (gone and gone < cutoff) or not _is_rival(r) or is_ours(r, own_sellers, own_ids):
            continue
        market = market_of(r, ranks)
        if market:
            rows.append(to_row(r, market, cutoff))
    swept = sorted({_BY_SWEEP[c][0] for c in {r.get("search_city") for r in records if not r.get("gone_at")}
                    if c in _BY_SWEEP})
    return {"day": day, "swept": swept, "rows": rows}


# ── store ────────────────────────────────────────────────────────────────────

def save(snapshot: dict) -> None:
    """Upsert the day and drop snapshots past KEEP_DAYS."""
    db.execute(
        "INSERT INTO market_snapshots (day, pushed_at, payload) VALUES (%s, now(), %s::jsonb) "
        "ON CONFLICT (day) DO UPDATE SET pushed_at = now(), payload = EXCLUDED.payload",
        (snapshot["day"], json.dumps(snapshot)))
    db.execute("DELETE FROM market_snapshots WHERE day < %s::date - %s::int", (snapshot["day"], KEEP_DAYS))


def table_ready() -> bool:
    row = db.fetch_one("SELECT to_regclass('public.market_snapshots') IS NOT NULL AS ok")
    return bool(row and row["ok"])


def latest() -> dict | None:
    if not table_ready():
        return None
    return db.fetch_one("SELECT day, pushed_at, payload FROM market_snapshots ORDER BY day DESC LIMIT 1")


_NOT_A_NAME = re.compile(r"\s+[—–(|].*$|,.*$")


def our_lots() -> dict[str, list[dict]]:
    """Our sellable lots per market, biggest first: {market: [{name, qty, price}]}."""
    from automation.inventory import CATALOG_FEED_STATUSES
    out: dict[str, list[dict]] = {}
    for r in db.fetch_all(
            "SELECT title, city, state, quantity_remaining, price_per_chair FROM inventory "
            "WHERE status = ANY(%s) AND quantity_remaining > 0 ORDER BY quantity_remaining DESC",
            (list(CATALOG_FEED_STATUSES),)):
        place = f"{r['city'] or ''}, {r['state'] or ''}"
        market = _BY_STATE.get(_state(place)) or next(
            (m for c, (m, _s) in _BY_SWEEP.items() if c.split(",")[0] == (r["city"] or "")), None)
        if market:
            price = r["price_per_chair"]
            out.setdefault(market, []).append({
                "name": _NOT_A_NAME.sub("", r["title"] or "").strip(), "qty": r["quantity_remaining"],
                "price": float(price) if price is not None else None})
    return out


def page_data(now: datetime | None = None) -> dict:
    """What the tab reads. `ready` is false until the first snapshot is in."""
    snap = latest()
    if snap is None:
        return {"ready": False, "markets": [], "other": [], "rows": []}
    payload, ours, now = snap["payload"], our_lots(), now or datetime.now(timezone.utc)
    swept = set(payload.get("swept") or [])
    return {
        "ready": True, "day": str(snap["day"]), "pushed_at": snap["pushed_at"].isoformat(),
        "stale": now - snap["pushed_at"] > timedelta(hours=STALE_HOURS),
        "markets": [{**m, "swept": m["id"] in swept, "mine": ours.get(m["id"], [])} for m in MARKETS],
        "other": OTHER_MARKETS, "rows": payload.get("rows") or [],
    }
