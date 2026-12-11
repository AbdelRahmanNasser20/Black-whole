"""Mac.bid (Mac Discount LLC, www.mac.bid) adapter — consumer-returns auctions.

The site is a Next.js app. Listing pages are client-rendered: the browser reads
the public JSON API at ``api.macdiscount.com``. This adapter reads the same
JSON, logged-out, with plain ``requests``, one request per ``DELAY_S`` seconds.
A 401/403/429 stops the run (never bypassed). www.mac.bid/robots.txt allows
everything; the API host has no robots.txt.

Endpoints used (all GET):
  * ``/auctionsummary?pg=<n>&ppg=<n>`` — live auctions, soonest close first:
    ``{data:[{id, auction_number, location_id, location_name, auction_type_id,
    is_open, total_lots, …}], pagination:{pg, per_pg, total}}``.
  * ``/auctions/<auction_id>?pg=<n>&ppg=<n>`` — one auction with ``items[]``
    (the lots). No total: read pages until one comes back short.
  * ``/locations`` — ``location_id → "City, ST"`` + zip (read once per process).
  * ``/map-bid/ddb/lot/<lot_id>`` — the live bid record of ONE lot
    (``current_bid``, ``total_bids``, real-UTC ``end_time``, ``status``).
    The site's own logged-out web client sends ``Authorization: anonymous`` to
    this route; without that header it answers 401. We send the same literal
    string — it is not an account, a token or a key. OPERATOR: read this line
    before you set ``enabled=True``.
  * ``https://www.mac.bid/auction/<auction_id>/lot/<lot_number>`` — the public
    lot page (SSR ``__NEXT_DATA__`` → ``props.pageProps.activeLot``); used by
    ``refetch`` and ``fetch_gallery``.

Price (deals/ HARD RULE — never a silent 0):
  * open lot  → ``current_bid`` of the live record. The list payload's
    ``winning_bid_amount`` is null (sometimes a stale 0) while a lot is open,
    so it is NEVER read for an open lot.
  * closed lot → ``winning_bid_amount`` (the final). Null raises.
  Missing or garbled raises ``ValueError``; the lot is skipped.

Time: every ``…Z`` stamp of the list/lot payloads is US Eastern wall-clock
(a 13:00 El Paso close shows as ``15:00:00.000Z``), NOT UTC. Only the live
record's ``end_time`` is real UTC. ``eastern_to_utc`` converts the others.

Volume bound — the site has ~560 live auctions and tens of thousands of lots,
most worth a few dollars, and the live price costs one request per lot. So
``discover`` is bounded by keyword arguments (defaults in the constants):
  * ``max_pages``     summary pages read (capped at ``MAX_SUMMARY_PAGES``)
  * ``max_auctions``  auctions opened per run (default 40)
  * ``max_lots``      lots priced per run (default 300 = ~15 min at 3 s)
  * ``min_retail``    keep a lot when ``retail_price >= min_retail`` (default 150)
  * ``include_pallets`` pallet lots always pass the value filter (default True;
    their list ``retail_price`` is 0)
  * ``category_ids``  comma list of category NAMES ("Furniture,Office Products")
  * ``search_text``   every word must be in the title or description
Filters run BEFORE the live-price request, so a dropped lot costs nothing.

Ids: native_id = ``"<auction_id>/<lot_number>"`` (the pair in the public lot
URL); the legacy trio is ``models.synth_ids("macbid", native_id, ordinal=11)``
→ account_id = -11. The numeric lot id stays in ``raw['lot_id']``.

Never stored: the live record's bidder/customer ids.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

import requests

from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "macbid"
ORDINAL = 11                    # permanent — feeds synth_ids account_id = -11
BASE_URL = "https://www.mac.bid"
API_URL = "https://api.macdiscount.com"
# robots.txt (www): "User-agent: * / Allow: /", no Crawl-delay. We stay above
# the 2 s floor of deals/adapters/ONBOARDING.md.
DELAY_S = 3.0
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: names no operator and no project
_HEADERS = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9"}
# What the site's logged-out web client sends to the live-bid route. Not a credential.
ANON_AUTH = "anonymous"

SUMMARY_PAGE_SIZE = 50
LOTS_PAGE_SIZE = 50
MAX_SUMMARY_PAGES = 12          # 12 × 50 covers the ~560 live auctions
MAX_AUCTION_PAGES = 10          # 10 × 50 lots of one auction
MAX_AUCTIONS = 40
MAX_LOTS = 300
MIN_RETAIL = 150.0

EASTERN = ZoneInfo("America/New_York")
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
TITLE_MAX = 140

_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


# ── URLs ─────────────────────────────────────────────────────────────────────

def summary_url(page: int, per_page: int = SUMMARY_PAGE_SIZE) -> str:
    return f"{API_URL}/auctionsummary?pg={page}&ppg={per_page}"


def auction_url(auction_id, page: int = 1, per_page: int = LOTS_PAGE_SIZE) -> str:
    return f"{API_URL}/auctions/{int(auction_id)}?pg={page}&ppg={per_page}"


def locations_url() -> str:
    return f"{API_URL}/locations"


def live_url(lot_id) -> str:
    return f"{API_URL}/map-bid/ddb/lot/{int(lot_id)}"


def lot_url(native_id: str) -> str:
    """native_id "<auction_id>/<lot_number>" → the public lot page."""
    auction_id, _, lot_number = str(native_id).partition("/")
    if not (auction_id.isdigit() and lot_number):
        raise ValueError(f"macbid: bad native_id {native_id!r}")
    return f"{BASE_URL}/auction/{auction_id}/lot/{urllib.parse.quote(lot_number, safe='')}"


# ── pure parsing ─────────────────────────────────────────────────────────────

def _json(text: str, what: str):
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"macbid: {what} is not JSON: {e}") from None


def parse_summary(text: str) -> tuple[int, list[dict]]:
    """/auctionsummary → (total live auctions, auctions on this page)."""
    d = _json(text, "auction summary")
    if not isinstance(d, dict) or not isinstance(d.get("data"), list):
        raise ValueError("macbid: auction summary has no data[]")
    total = int((d.get("pagination") or {}).get("total") or 0)
    return total, [a for a in d["data"] if isinstance(a, dict) and a.get("id")]


def parse_auction(text: str) -> tuple[dict, list[dict]]:
    """/auctions/<id> → (auction without its items, the lots on this page)."""
    d = _json(text, "auction")
    if not isinstance(d, dict) or not d.get("id") or not isinstance(d.get("items"), list):
        raise ValueError("macbid: auction payload has no id/items[]")
    auction = {k: v for k, v in d.items() if k != "items"}
    return auction, [i for i in d["items"] if isinstance(i, dict) and i.get("id")]


def parse_locations(text: str) -> dict[int, dict]:
    """/locations → {location_id: {city, state, zip}}. 'Boardman, OH' → OH."""
    d = _json(text, "locations")
    if not isinstance(d, list):
        raise ValueError("macbid: locations payload is not a list")
    out: dict[int, dict] = {}
    for l in d:
        if not isinstance(l, dict) or l.get("id") is None:
            continue
        city, _, st = (l.get("city_state") or "").rpartition(",")
        st = st.strip().upper()
        out[int(l["id"])] = {"city": city.strip(),
                             "state": st if len(st) == 2 and st.isalpha() else "",
                             "zip": (l.get("zip_code") or "").strip()[:10]}
    return out


def parse_live(text: str) -> dict:
    """/map-bid/ddb/lot/<id> → the live record. No lot_id → ValueError."""
    d = _json(text, "live record")
    if not isinstance(d, dict) or not d.get("lot_id"):
        raise ValueError("macbid: live record has no lot_id")
    return d


def parse_lot_page(html: str) -> dict:
    """Public lot page → ``activeLot``. A page without it is a block page, a
    removed lot or a redesign — ValueError, never an empty result."""
    m = _NEXT_RE.search(html or "")
    if not m:
        raise ValueError("macbid: no __NEXT_DATA__ on lot page")
    d = _json(m.group(1), "__NEXT_DATA__")
    lot = (((d.get("props") or {}).get("pageProps") or {}).get("activeLot")
           if isinstance(d, dict) else None)
    if not isinstance(lot, dict) or not lot.get("id"):
        raise ValueError("macbid: lot page has no activeLot")
    return lot


def eastern_to_utc(stamp: str | None, *, what: str, lot_id) -> datetime:
    """'2026-12-10T14:33:06.000Z' is Eastern wall-clock on this site → UTC."""
    raw = (stamp or "").strip()
    if not raw:
        raise ValueError(f"macbid {lot_id}: no {what} — a lot without an end can't be tracked")
    try:
        naive = datetime.fromisoformat(raw.rstrip("Zz")).replace(tzinfo=None)
    except ValueError:
        raise ValueError(f"macbid {lot_id}: garbled {what} {raw!r}") from None
    return naive.replace(tzinfo=EASTERN).astimezone(timezone.utc)


def _utc(stamp: str | None, *, what: str, lot_id) -> datetime:
    raw = (stamp or "").strip()
    if not raw:
        raise ValueError(f"macbid {lot_id}: no {what}")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"macbid {lot_id}: garbled {what} {raw!r}") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _money(v, *, what: str, lot_id) -> float:
    if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
        raise ValueError(f"macbid {lot_id}: {what} missing")
    try:
        f = float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        raise ValueError(f"macbid {lot_id}: garbled {what} {v!r}") from None
    if f != f or f < 0:
        raise ValueError(f"macbid {lot_id}: bad {what} {v!r}")
    return f


def _count(v, *, what: str, lot_id) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise ValueError(f"macbid {lot_id}: garbled {what} {v!r}") from None
    if n < 0:
        raise ValueError(f"macbid {lot_id}: negative {what} {v!r}")
    return n


def _is_open(item: dict) -> bool:
    return bool(item.get("is_open"))


def live_is_open(live: dict) -> bool:
    return bool(live.get("is_open")) and str(live.get("status") or "").upper() == "LIVE"


def price_state(item: dict, live: dict | None) -> tuple[float, int, datetime, str]:
    """(price, bid_count, end_utc, status) of one lot. 'STA' = live, 'CLO' =
    ended. Missing or garbled price raises — never a silent 0."""
    lot_id = item.get("id")
    if _is_open(item):
        if not live:
            raise ValueError(f"macbid {lot_id}: open lot without a live record — no price")
        if int(live.get("lot_id") or 0) != int(lot_id):
            raise ValueError(f"macbid {lot_id}: live record is for lot {live.get('lot_id')!r}")
        price = _money(live.get("current_bid"), what="current_bid", lot_id=lot_id)
        bids = _count(live.get("total_bids"), what="total_bids", lot_id=lot_id)
        end = _utc(live.get("end_time"), what="end_time", lot_id=lot_id)
        return price, bids, end, ("STA" if live_is_open(live) else "CLO")
    bids = _count(item.get("total_bids") or 0, what="total_bids", lot_id=lot_id)
    price = _money(item.get("winning_bid_amount"), what="winning_bid_amount", lot_id=lot_id)
    if bids > 0 and price == 0:
        raise ValueError(f"macbid {lot_id}: closed with {bids} bids but winning_bid_amount is 0")
    end = eastern_to_utc(item.get("closed_date") or item.get("expected_close_date"),
                         what="closed_date", lot_id=lot_id)
    return price, bids, end, "CLO"


def wanted(item: dict, *, min_retail: float = MIN_RETAIL, include_pallets: bool = True,
           categories: set[str] | None = None, words: list[str] | None = None) -> bool:
    """The discover bound. Open lots only; pallet or retail >= min_retail;
    optional category-name and keyword filters. Runs before any price request."""
    if not _is_open(item):
        return False
    if categories and (_category(item) or "").strip().lower() not in categories:
        return False
    if words:
        hay = f"{item.get('title') or ''} {item.get('description') or ''}".lower()
        if not all(w in hay for w in words):
            return False
    if include_pallets and item.get("is_pallet"):
        return True
    try:
        retail = float(item.get("retail_price") or 0)
    except (TypeError, ValueError):
        retail = 0.0
    return retail >= float(min_retail)


def _category(item: dict) -> str:
    return (item.get("category") or item.get("category_name") or "").strip()


def _title(item: dict) -> str:
    t = re.sub(r"\s+", " ", (item.get("title") or item.get("product_name") or "")).strip()
    if len(t) > TITLE_MAX:
        t = t[:TITLE_MAX - 1].rstrip(" ,;:") + "…"
    return t or f"Mac.bid lot {item.get('lot_number') or item.get('id')}"


def _raw(item: dict, auction: dict, description: str) -> dict:
    raw = {
        "lot_id": item.get("id"), "auction_id": item.get("auction_id"),
        "auction_number": auction.get("auction_number"), "lot_number": item.get("lot_number"),
        "auction_type_id": auction.get("auction_type_id"), "location_name": auction.get("location_name"),
        "upc": item.get("upc"), "condition": item.get("condition_name"),
        "retail_price": item.get("retail_price"), "quantity": item.get("quantity"),
        "is_pallet": item.get("is_pallet"), "category": _category(item),
        "unique_bidders": item.get("unique_bidders") if isinstance(item.get("unique_bidders"), int) else None,
        "expected_close_date": item.get("expected_close_date"), "closed_date": item.get("closed_date"),
        "is_open": item.get("is_open"), "pickup_date": auction.get("pickup_date"),
        "description": description,
    }
    while len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES and raw["description"]:
        raw["description"] = raw["description"][: max(0, len(raw["description"]) - 200)]
    return raw


def item_to_lot(item: dict, auction: dict | None = None, locations: dict[int, dict] | None = None,
                live: dict | None = None) -> Lot:
    """One lot item (list payload or lot page) → Lot. ``live`` is required for
    an open lot. ValueError on a missing price or end time."""
    auction = auction or (item.get("auction") if isinstance(item.get("auction"), dict) else {}) or {}
    lot_number = str(item.get("lot_number") or "").strip()
    auction_id = item.get("auction_id") or auction.get("id")
    if not item.get("id") or not auction_id or not lot_number:
        raise ValueError(f"macbid: item without ids {item.get('id')!r}/{auction_id!r}/{lot_number!r}")
    native_id = f"{int(auction_id)}/{lot_number}"
    price, bids, end_utc, status = price_state(item, live)
    description = re.sub(r"[ \t]+", " ", (item.get("description") or "")).strip()
    loc = {}
    try:
        loc = (locations or {}).get(int(auction.get("location_id") or 0)) or {}
    except (TypeError, ValueError):
        pass
    asset_id, account_id, auction_synth = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=_title(item), description=description[:4000],
        native_category_id="", native_category_name=_category(item),
        canonical_category="other",           # → deals' own classify pass runs
        end_utc=end_utc, bid_count=bids,
        opening_bid=price,                    # the site does not publish a starting bid
        current_bid=price, currency_code="USD",
        high_bidder=0, has_reserve=False, reserve_not_met=False, reserve_price=None,
        is_free=False, seller="Mac.bid",
        city=loc.get("city", ""), state=loc.get("state", ""), zip=loc.get("zip", ""),
        lat=None, lng=None,
        hero_image_url=(item.get("image_url") or "").strip(),
        status=status, is_sold=(status == "CLO" and bids > 0 and price > 0),
        raw=_raw(item, auction, description), site=SITE, native_id=native_id,
    )


def item_to_snapshot(item: dict, live: dict | None = None, now: datetime | None = None) -> Snapshot:
    """A lot-page ``activeLot`` (+ its live record while open) → Snapshot."""
    native_id = f"{int(item['auction_id'])}/{str(item.get('lot_number') or '').strip()}"
    ids = synth_ids(SITE, native_id, ordinal=ORDINAL)
    price, bids, end_utc, status = price_state(item, live)
    return Snapshot(*ids, now or datetime.now().astimezone(), bids, price, end_utc, status)


def gallery(item: dict) -> list[str]:
    urls: list[str] = []
    for img in item.get("images") or []:
        u = ((img or {}).get("image_url") or "").strip()
        if u.startswith("http") and u not in urls:
            urls.append(u)
    hero = (item.get("image_url") or "").strip()
    if not urls and hero.startswith("http"):
        urls.append(hero)
    return urls


# ── adapter ──────────────────────────────────────────────────────────────────

class MacbidAdapter:
    site = SITE

    def __init__(self, *, delay_s: float = DELAY_S, session=None, min_retail: float = MIN_RETAIL,
                 include_pallets: bool = True, max_auctions: int = MAX_AUCTIONS,
                 max_lots: int = MAX_LOTS):
        self.delay_s = delay_s
        self.min_retail, self.include_pallets = min_retail, include_pallets
        self.max_auctions, self.max_lots = max_auctions, max_lots
        self._http = session or requests
        self._last_request = 0.0
        self._locations: dict[int, dict] | None = None
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str, *, anonymous: bool = False) -> str:
        self._pace()
        headers = dict(_HEADERS, Authorization=ANON_AUTH) if anonymous else _HEADERS
        r = self._http.get(url, headers=headers, timeout=30)
        if r.status_code in (401, 403, 429):
            raise RuntimeError(f"macbid: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        return r.text

    def locations(self) -> dict[int, dict]:
        if self._locations is None:
            self._locations = parse_locations(self._get(locations_url()))
        return self._locations

    def fetch_live(self, lot_id) -> dict:
        return parse_live(self._get(live_url(lot_id), anonymous=True))

    def fetch_lot(self, native_id: str) -> dict:
        return parse_lot_page(self._get(lot_url(native_id)))

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (ids are synthesized,
        so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", SITE) == SITE and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None,
                 min_retail: float | None = None, include_pallets: bool | None = None,
                 max_auctions: int | None = None, max_lots: int | None = None,
                 **kw) -> Iterator[Lot]:
        """Live lots, bounded — see the module docstring ("Volume bound")."""
        min_retail = self.min_retail if min_retail is None else min_retail
        include_pallets = self.include_pallets if include_pallets is None else include_pallets
        max_auctions = self.max_auctions if max_auctions is None else max_auctions
        max_lots = self.max_lots if max_lots is None else max_lots
        categories = {c.strip().lower() for c in (category_ids or "").split(",") if c.strip()}
        words = [w for w in (search_text or "").lower().split() if w]
        locations = self.locations()
        seen: set[int] = set()
        opened = priced = 0
        for page in range(1, min(max_pages, MAX_SUMMARY_PAGES) + 1):
            total, auctions = parse_summary(self._get(summary_url(page)))
            for summary in auctions:
                if not summary.get("is_open"):
                    continue
                if opened >= max_auctions:
                    return
                opened += 1
                for lots_page in range(1, MAX_AUCTION_PAGES + 1):
                    auction, items = parse_auction(self._get(auction_url(summary["id"], lots_page)))
                    for item in items:
                        lot_id = int(item["id"])
                        if lot_id in seen:
                            continue
                        seen.add(lot_id)
                        if not wanted(item, min_retail=min_retail, include_pallets=include_pallets,
                                      categories=categories, words=words):
                            continue
                        if end_before is not None:
                            try:
                                if eastern_to_utc(item.get("expected_close_date"), what="expected_close_date",
                                                  lot_id=lot_id) >= end_before:
                                    continue
                            except ValueError:
                                pass                    # the live record decides
                        if priced >= max_lots:
                            return
                        priced += 1
                        try:
                            lot = item_to_lot(item, auction, locations, self.fetch_live(lot_id))
                        except (ValueError, requests.HTTPError) as e:   # 404 = no live record
                            print(f"[discover] skipping bad macbid lot {lot_id}: {e}", file=sys.stderr)
                            continue
                        self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                        if lot.status != "STA" or (end_before is not None and lot.end_utc >= end_before):
                            continue
                        yield lot
                    if len(items) < LOTS_PAGE_SIZE:
                        break
            if not auctions or page * SUMMARY_PAGE_SIZE >= total:
                break

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        """Lot page first (served after close, carries the final); the live
        record only while the lot is still open."""
        found: dict[str, Snapshot] = {}
        for k in {lot_key(*k) for k in keys}:
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                item = self.fetch_lot(native_id)
                live = self.fetch_live(item["id"]) if _is_open(item) else None
                found[k] = item_to_snapshot(item, live)
            except ValueError as e:
                print(f"[refetch] skipping macbid {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = lot pulled; leave it to the watcher
                print(f"[refetch] macbid {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        native_id = self._native_by_key.get(lot_key(asset_id, account_id, 0))
        if not native_id:
            return []
        try:
            return gallery(self.fetch_lot(native_id))
        except RuntimeError:
            raise                                  # 401/403/429: stop the run, never bypass
        except Exception as e:
            print(f"[gallery] macbid fetch failed for {native_id}: {e}", file=sys.stderr)
            return []
