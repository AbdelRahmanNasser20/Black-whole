"""Read model for the SurplusLens search pages:

    /auctions, /auctions/{category or state}      live lots
    /sold-prices, /sold-prices/{item}             confirmed sold prices

**A request never reads the database.** One background thread builds one small
memo (counts, the best few lots per page, price statistics) at most every `TTL`
(the `deal_sitemap` pattern): a full count over the live lots can take a minute
on a cold database. Until the first build lands `data()` is None and the routes
answer 503 + Retry-After, never a 404 and never an empty page Google could index.

Policy, all from the modules that own it:
* operator picks are hidden (`public_deals.exclusion_where`, `deals_sources.lots`,
  `public_sold.base_where`);
* a price is a USD price; a sold price is a confirmed close (`public_sold.SOLD`);
* **seating lots are never listed or priced here.** They stay public on /deals,
  but a page that ranks for chair prices would advertise the operator's own
  trade. `_is_seating` is the one place to change that.

Thin pages hurt the whole site, so a page is indexed only with real data behind
it: `MIN_LIVE` live lots, or `MIN_SALES` confirmed sales (below that an item has
no page at all; a category or state page stays up as `noindex`).
"""
from __future__ import annotations

import re
import statistics
import threading
import time
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Iterable

from .. import db
from . import deal_lot_urls, deals_sources, public_deals, public_sold, sold_items
from .lot_pages import SOURCE_NAMES

TTL = 3 * 3600
RETRY = 300
MIN_LIVE = 10
MIN_SALES = 12
KEEP = 60             # lots kept per page; some end before the next build
SHOW = 24             # lots a page shows
RECENT = 20           # sales a price page shows
MIN_MONTH = 5         # sales a month needs before its median is shown

STATES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "Washington DC", "FL": "Florida",
    "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
STATE_SLUGS = {name.lower().replace(" ", "-"): code for code, name in STATES.items()}
STATE_SLUG_OF = {code: slug for slug, code in STATE_SLUGS.items()}

# slug -> (name, what is in it). The name reads in "Government surplus {name} auctions".
CATEGORIES: dict[str, tuple[str, str]] = {
    "vehicles": ("vehicle", "Retired fleet cars, police cruisers, pickups, vans, buses and trailers."),
    "heavy-equipment": ("heavy equipment", "Forklifts, loaders, skid steers, tractors, lifts and construction machines."),
    "computers-electronics": ("computer & electronics", "Office laptops, desktops, servers, monitors, tablets and phones."),
    "tools": ("tool & shop equipment", "Power tools, generators, compressors, welders and shop machines."),
    "industrial-equipment": ("industrial equipment", "Plant machines, material handling, HVAC, electrical and building supplies."),
    "lawn-garden": ("lawn & landscaping", "Mowers, parks and grounds machines, and nursery equipment."),
    "kitchen-restaurant": ("restaurant & kitchen equipment", "School and cafeteria ovens, fryers, refrigerators and serving lines."),
    "medical-equipment": ("medical equipment", "Hospital beds, exam equipment and clinic supplies."),
    "lab-equipment": ("lab & test equipment", "University and agency instruments, meters and lab furniture."),
    "office-equipment": ("office equipment", "Printers, copiers, scanners, file cabinets and supplies."),
    "fire-police-equipment": ("fire & police equipment", "Radios aside: light bars, hoses, protective gear and station equipment."),
    "radios-communications": ("two-way radio", "Two-way radios, dispatch consoles and antennas."),
    "audio-video": ("audio & video equipment", "Projectors, screens, sound gear and cameras."),
    "fitness-sports": ("fitness & sports equipment", "Gym machines, weights, bicycles and school sports gear."),
    "musical-instruments": ("musical instrument", "School band instruments, pianos and keyboards."),
    "jewelry-collectibles": ("jewelry & collectibles", "Seized and unclaimed jewelry, coins, knives, cards and art."),
    "clothing-shoes": ("clothing & shoes", "Unclaimed and surplus clothes, shoes, bags and uniforms."),
    "home-garden": ("home goods", "Appliances, lighting, furniture accessories and household goods."),
    "vehicle-parts": ("vehicle parts", "Tires, wheels, body parts, lights and shop stock."),
    "aviation": ("aviation equipment", "Ground support equipment and aircraft parts."),
    "boats": ("boat & marine", "Boats, outboard motors and marine supplies."),
    "real-estate": ("real estate", "Land, houses and commercial property sold by public agencies."),
    "general-merchandise": ("general merchandise", "Mixed pallets, storeroom clear-outs and everything with no better home."),
}
# The name above fits "{name} auctions"; a link on its own needs the plural.
_LABELS = {"vehicles": "Vehicles", "computers-electronics": "Computers & electronics", "tools": "Tools & shop equipment",
           "radios-communications": "Two-way radios", "musical-instruments": "Musical instruments", "boats": "Boats & marine"}


def category_label(slug: str) -> str:
    return _LABELS.get(slug) or CATEGORIES[slug][0].capitalize()


_CANON = {
    "vehicles": "vehicles", "computers_electronics": "computers-electronics", "tools_shop": "tools",
    "real_estate": "real-estate", "lab_test_equipment": "lab-equipment", "medical_equipment": "medical-equipment",
    "kitchen_restaurant": "kitchen-restaurant", "comms_radios": "radios-communications",
    "fitness_equipment": "fitness-sports", "lawn_landscaping": "lawn-garden", "av_equipment": "audio-video",
    "musical_instruments": "musical-instruments", "collectibles_jewelry": "jewelry-collectibles",
    "general_merchandise": "general-merchandise",
}
# The "other" bucket is half the feed. The auction site's own category name places
# most of it; first match wins, no match = no category page (never a guess).
_NATIVE: tuple[tuple[str, str], ...] = tuple((slug, rx) for slug, rx in (
    ("vehicle-parts", r"vehicle (?:equipment|parts)|automotive equipment|tires|auto parts"),
    ("real-estate", r"real estate|land parcel"),
    ("heavy-equipment", r"forklift|heavy equipment|loader|skid steer|construction equipment|scissor|boom lift"
                        r"|excavat|backhoe|dozer|crane|tractor - farm|snow removal|farm equipment"),
    ("fire-police-equipment", r"fire & police|personal protection"),
    ("aviation", r"aviation|aircraft"),
    ("boats", r"boats|marine"),
    ("vehicles", r"\bbuses\b|\bsuvs\b|pickup|misc trucks|utility trailer|golf cart|utility vehicle|\bvans\b|\bcars\b|^vehicles"),
    ("lawn-garden", r"landscaping"),
    ("kitchen-restaurant", r"kitchen equipment"),
    ("fitness-sports", r"sporting|bicycle|sports equipment"),
    ("jewelry-collectibles", r"collectible|comic|fine art|knives|multi-tool|trading|currency|precious|toys|jerseys|cards"),
    ("clothing-shoes", r"clothing|shoes|handbag"),
    ("audio-video", r"audio|television|camera|projector"),
    ("computers-electronics", r"memory|computer|storage devices|keyboards|electronics"),
    ("office-equipment", r"office equipment|printers|scanners|toner|school equipment|educational|storage cabinets"),
    ("industrial-equipment", r"industrial|janitorial|construction material|hvac|electrical|builders|metalworking"
                             r"|surface mount|batteries|flooring"),
    ("home-garden", r"home and garden|lighting|home appliances|consumer kitchen|outdoor living|patio"),
    ("medical-equipment", r"medical"),
))
_NATIVE_RX = tuple((slug, re.compile(rx, re.I)) for slug, rx in _NATIVE)

_state: dict[str, Any] = {"at": 0.0, "data": None, "busy": False}
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _state.update(at=0.0, data=None, busy=False)


def category_of(canonical: str | None, native: str | None) -> str | None:
    slug = _CANON.get(canonical or "")
    if slug:
        return slug
    if canonical in public_deals.EXCLUDED_CATEGORIES:
        return None
    return next((s for s, rx in _NATIVE_RX if rx.search(native or "")), None)


def _is_seating(row: dict) -> bool:
    return public_deals.is_seating(row)


def _utc(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return None


# ── live lots ────────────────────────────────────────────────────────────────

class Live:
    """One live page: how many lots, where they are, and the best few to show."""

    def __init__(self) -> None:
        self.count = self.no_bid = 0
        self.lots: list[dict] = []
        self.cats: Counter = Counter()
        self.states: Counter = Counter()
        self.sites: Counter = Counter()
        self.cities: Counter = Counter()
        self.items: Counter = Counter()

    def add(self, lot: dict) -> None:
        self.count += 1
        self.no_bid += lot["bids"] == 0
        for counter, value in ((self.cats, lot["cat"]), (self.states, lot["state"]),
                               (self.sites, lot["source"]), (self.cities, lot["city"])):
            if value:
                counter[value] += 1
        self.items.update(lot["items"])
        self.lots.append(lot)

    def trim(self) -> None:
        """Most bids first: the lots buyers already want. The end time breaks a tie."""
        self.lots = sorted(self.lots, key=lambda x: (-(x["bids"] or 0), x["end"]))[:KEEP]


def live_now(page: Live, now: datetime | None = None, limit: int = SHOW) -> list[dict]:
    """The page's lots that are still open at `now` (the memo can be hours old)."""
    now = now or datetime.now(timezone.utc)
    return [x for x in page.lots if x["end"] > now][:limit]


def _live_rows() -> Iterable[dict]:
    """Both halves of the public feed in one shape. Either half failing fails the build:
    a page that silently lost its GovDeals lots would look thin to a crawler."""
    where, args = public_deals.exclusion_where()
    for r in db.fetch_all(
            "SELECT site, native_id, title, canonical_category, native_category_name, city, state, "
            "bid_count, current_bid, currency_code, end_utc FROM deal_lots "
            f"WHERE outcome_complete IS NOT TRUE AND end_utc > now() AND {where}", tuple(args)):
        yield {**r, "source": r["site"],
               "current_bid": r["current_bid"] if r["currency_code"] == public_sold.CURRENCY else None,
               "url": deal_lot_urls.build(r["site"], r["native_id"], title=r["title"], state=r["state"])}
    for r in deals_sources.lots("active"):
        yield {**r, "url": r.get("viewer_url")}


def _collect_live(rows: Iterable[dict]) -> dict:
    total, cats, states, items = Live(), {}, {}, {}
    for r in rows:
        title, end = (r.get("title") or "").strip(), _utc(r.get("end_utc"))
        if not title or not end or not r.get("url") or _is_seating(r):
            continue
        state = r.get("state") if r.get("state") in STATES else None
        city = (r.get("city") or "").strip().title() or None
        lot = {"title": title, "url": r["url"], "source": r["source"], "city": city, "state": state,
               "bids": r.get("bid_count"), "end": end,
               "bid": float(r["current_bid"]) if r.get("current_bid") is not None else None,
               "cat": category_of(r.get("canonical_category"), r.get("native_category_name")),
               "items": [i.slug for i in sold_items.classify(title, r.get("canonical_category"))]}
        total.add(lot)
        if lot["cat"]:
            cats.setdefault(lot["cat"], Live()).add(lot)
        if state:
            states.setdefault(state, Live()).add(lot)
        for slug in lot["items"]:
            items.setdefault(slug, Live()).add(lot)
    for page in (total, *cats.values(), *states.values(), *items.values()):
        page.trim()
    return {"live": total, "live_cats": cats, "live_states": states, "live_items": items}


# ── sold prices ──────────────────────────────────────────────────────────────

def price_stats(sales: list[dict]) -> dict:
    """Median, middle half, months and the newest sales. `sales` is never empty."""
    prices = [s["price"] for s in sales]
    q1, med, q3 = (statistics.quantiles(prices, n=4, method="inclusive") if len(prices) > 1
                   else (prices[0],) * 3)
    months: dict[str, list[float]] = {}
    for s in sales:
        months.setdefault(s["closed"].strftime("%Y-%m"), []).append(s["price"])
    recent = sorted(sales, key=lambda s: s["closed"], reverse=True)
    return {"n": len(prices), "median": med, "p25": q1, "p75": q3, "low": min(prices), "high": max(prices),
            "since": recent[-1]["closed"].date(), "until": recent[0]["closed"].date(),
            "months": [{"month": date(int(m[:4]), int(m[5:]), 1), "n": len(v), "median": statistics.median(v)}
                       for m, v in sorted(months.items()) if len(v) >= MIN_MONTH],
            "recent": recent[:RECENT],
            "top": sorted(sales, key=lambda s: s["price"], reverse=True)[:5]}


def _sold_rows() -> list[dict]:
    where, args = public_sold.base_where()
    return db.fetch_all(
        "SELECT source, lot_key, title, canonical_category, category_name, city, state, closed_at, "
        f"final_price, bid_count FROM lot_archive WHERE {where} AND {public_sold.SOLD} "
        "AND closed_at IS NOT NULL", tuple(args))


def _collect_sold(rows: Iterable[dict]) -> dict:
    cats: dict[str, list] = {}
    states: dict[str, list] = {}
    items: dict[str, list] = {}
    item_states: dict[str, dict[str, list[float]]] = {}
    state_items: dict[str, dict[str, list[float]]] = {}
    everything = []
    for r in rows:
        title, closed = (r.get("title") or "").strip(), _utc(r.get("closed_at"))
        if not title or not closed or _is_seating(r):
            continue
        state = r.get("state") if r.get("state") in STATES else None
        sale = {"title": title, "price": float(r["final_price"]), "closed": closed, "state": state,
                "city": (r.get("city") or "").strip().title() or None, "bids": r.get("bid_count"),
                "source": r["source"],
                "url": public_sold.viewer_url(r["source"], r["lot_key"], title=title, state=r.get("state"))}
        everything.append(sale)
        cat = category_of(r.get("canonical_category"), r.get("category_name"))
        if cat:
            cats.setdefault(cat, []).append(sale)
        if state:
            states.setdefault(state, []).append(sale)
        for i in sold_items.classify(title, r.get("canonical_category")):
            items.setdefault(i.slug, []).append(sale)
            if state:
                item_states.setdefault(i.slug, {}).setdefault(state, []).append(sale["price"])
                state_items.setdefault(state, {}).setdefault(i.slug, []).append(sale["price"])

    def medians(groups: dict[str, list[float]], least: int) -> list[dict]:
        out = [{"key": k, "n": len(v), "median": statistics.median(v)} for k, v in groups.items() if len(v) >= least]
        return sorted(out, key=lambda x: -x["n"])

    sold_items_ = {k: price_stats(v) for k, v in items.items() if len(v) >= MIN_SALES}
    return {"sold": price_stats(everything) if everything else None,
            "sold_cats": {k: price_stats(v) for k, v in cats.items() if len(v) >= MIN_SALES},
            "sold_states": {k: price_stats(v) for k, v in states.items() if len(v) >= MIN_SALES},
            "sold_items": sold_items_,
            "item_states": {k: medians(v, 3) for k, v in item_states.items() if k in sold_items_},
            "state_items": {k: [x for x in medians(v, 3) if x["key"] in sold_items_][:10]
                            for k, v in state_items.items()}}


# ── the memo ─────────────────────────────────────────────────────────────────

def build() -> dict:
    """Reads the DB. Runs off the request path only."""
    return {"built_at": datetime.now(timezone.utc), **_collect_live(_live_rows()), **_collect_sold(_sold_rows())}


def _facets() -> dict | None:
    """The /sources numbers. A cold read takes most of a minute, so it runs here; a failed one keeps the last."""
    try:
        return public_deals.fetch_facets()
    except Exception as e:  # noqa: BLE001
        print(f"[market-pages] facets failed: {e!r}")
        return (_state["data"] or {}).get("facets")


def _refresh() -> None:
    from .flip_top import HEAVY_READ        # never two heavy deal_lots reads at once
    try:
        with HEAVY_READ:
            new = build()
            new["facets"] = _facets()
    except Exception as e:  # noqa: BLE001 - keep the last good pages
        print(f"[market-pages] build failed: {e!r}")
        new = None
    with _lock:
        _state["busy"] = False
        if new is not None:
            _state["data"], _state["at"] = new, time.monotonic()
        else:
            _state["at"] = time.monotonic() - TTL + RETRY


def _spawn() -> None:
    threading.Thread(target=_refresh, name="market-pages", daemon=True).start()


def data() -> dict | None:
    """The memo, or None before the first build. Never blocks; a stale memo starts one rebuild."""
    with _lock:
        fresh = _state["at"] and time.monotonic() - _state["at"] < TTL
        if fresh or _state["busy"]:
            return _state["data"]
        _state["busy"] = True
    _spawn()
    return _state["data"]


def warm() -> None:
    """Start the first build (called once at web startup). Returns at once."""
    data()


# ── which pages exist, and which are worth indexing ──────────────────────────

def category_path(slug: str) -> str:
    return f"/auctions/{slug}"


def state_path(code: str) -> str:
    return f"/auctions/{STATE_SLUG_OF[code]}"


def item_path(slug: str) -> str:
    return f"/sold-prices/{slug}"


def live_page(d: dict, slug: str) -> tuple[str, str, Live] | None:
    """("category" | "state", key, page) for a known slug, else None (= 404). A known
    page with no lots today is an empty Live, not a 404: the URL must not flap."""
    if slug in CATEGORIES:
        return "category", slug, d["live_cats"].get(slug) or Live()
    code = STATE_SLUGS.get(slug)
    if code:
        return "state", code, d["live_states"].get(code) or Live()
    return None


def indexable(page: Live) -> bool:
    return page.count >= MIN_LIVE


def sitemap_paths(d: dict | None) -> list[str]:
    """Every indexable page of this module. The two hubs are listed even when cold."""
    paths = ["/auctions", "/sold-prices"]
    if d:
        paths += [category_path(s) for s in CATEGORIES if s in d["live_cats"] and indexable(d["live_cats"][s])]
        paths += [state_path(c) for c in STATES if c in d["live_states"] and indexable(d["live_states"][c])]
        paths += [item_path(i.slug) for i in sold_items.ITEMS if i.slug in d["sold_items"]]
    return paths


def source_name(key: str) -> str:
    return SOURCE_NAMES.get(key, key)


def lot_links(*, title: str | None, canonical: str | None, native: str | None, state: str | None) -> dict:
    """The pages a lot page links up to. Pure except for the memo read: an item is
    linked only when its price page exists."""
    d = data()
    cat = category_of(canonical, native)
    item = next((i for i in sold_items.classify(title, canonical) if d and i.slug in d["sold_items"]), None)
    return {
        "category": {"name": CATEGORIES[cat][0], "label": category_label(cat), "path": category_path(cat)} if cat else None,
        "state": {"name": STATES[state], "path": state_path(state)} if state in STATES else None,
        "item": {"name": item.name, "plural": item.plural, "path": item_path(item.slug),
                 "median": d["sold_items"][item.slug]["median"], "n": d["sold_items"][item.slug]["n"]} if item else None,
    }
