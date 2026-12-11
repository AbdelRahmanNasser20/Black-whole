"""Auctions International (auctionsinternational.com) adapter.

US municipal surplus on the AuctionMethod platform. The public site is an
Angular shell; every logged-out page loads its data from the site's own JSON
routes, with no key and no cookie. This adapter calls the same routes:

  * ``POST /api/getitems`` (form ``filters[page]``, ``filters[perpage]``,
    ``filters[allitems_sort]``, optional ``filters[keyword]``) — the public
    "all items" page: every open lot, paged.
  * ``POST /api/ItemData`` (form ``item_id``, ``auction_id``,
    ``track_opened=0``) — one lot. Still served after the lot closes, so
    ``refetch`` reads the final bid from it. ``track_opened=0`` keeps our
    reads out of the lot's view counter.
  * ``POST /api/past_sales`` (form ``past_sales_month=YYYY-MM``, ``page``,
    ``perpage``) — the public "Past Prices" page: final bid and the seller's
    approval status.

robots.txt (2026-12-10): ``User-agent: *`` / ``Disallow:`` (empty) /
``Crawl-delay: 5``. Logged-out only, one request per ``DELAY_S`` seconds. A
401, 403, 429 or a non-JSON answer (a challenge page) stops the run. It is
never bypassed.

Facts only (User Agreement item 16, operator decision 2026-12-10): the adapter
keeps title, price, bid count, end time, location, category, the lot URL and
the source's own photo link. It never keeps description text, bidder names or
ids, and it never copies a photo (``fetch_gallery`` returns nothing).

End times. The site's epoch fields are NOT UTC. They run ``time_offset``
seconds (3600) ahead of real unix time; the site's own countdown is
``end_time - (current_time + time_offset)``. So the real end is
``end_time - time_offset``. The record's own display string (US Eastern,
``timezone = "America/New_York"`` on the lot record) must agree with that
instant, or the lot fails loud. Proof: tests/deals/fixtures/auctionsinternational/SOURCE.md.

Sales are "subject to seller approval": a closed lot is a sale only when Past
Prices says ``Approved``. A closed lot from ``ItemData`` is never ``is_sold``.

Ids: native_id = ``"<auction_id>/<item_id>"``; the legacy trio is
``models.synth_ids("auctionsinternational", native_id, ordinal=15)``.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
import time
from datetime import datetime, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

import requests

from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "auctionsinternational"
ORDINAL = 15                    # permanent — feeds synth_ids account_id = -15
BASE_URL = "https://www.auctionsinternational.com"
ITEMS_URL = f"{BASE_URL}/api/getitems"
ITEM_URL = f"{BASE_URL}/api/ItemData"
PAST_SALES_URL = f"{BASE_URL}/api/past_sales"
DELAY_S = 5.0                   # robots.txt Crawl-delay: 5 (User-agent: *)
PER_PAGE = 60                   # the site's own options are 24/36/48/60
SORT_ENDING_SOONEST = "gc.end_time ASC"
# Generic on purpose: it does not name the operator or the project.
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"
_HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9"}
SITE_TZ = ZoneInfo("America/New_York")
MAX_OFFSET_S = 14 * 3600        # a sane bound for time_offset
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
TITLE_MAX = 200
STOP_STATUSES = (401, 403, 429)

_TAG_RE = re.compile(r"<[^>]+>")
_LIST_DISPLAY_FMT = "%b %d, %Y %I:%M:%S %p"            # "Dec 21, 2026 07:25:00 PM"
_DETAIL_DISPLAY_RE = re.compile(                        # "Thu, Dec 17, 2026 at 08:10:00 pm  ET"
    r"^\w{3},\s+(\w{3} \d{1,2}, \d{4}) at (\d{1,2}:\d{2}:\d{2} [ap]m)\s+(\w+)$", re.I)


# ── URLs ─────────────────────────────────────────────────────────────────────

def split_native_id(native_id: str) -> tuple[str, str]:
    auction_id, _, item_id = str(native_id).partition("/")
    if not (auction_id.isdigit() and item_id.isdigit()):
        raise ValueError(f"auctionsinternational: bad native_id {native_id!r}")
    return auction_id, item_id


def lot_url(native_id: str) -> str:
    """native_id "<auction_id>/<item_id>" → the public lot page."""
    auction_id, item_id = split_native_id(native_id)
    return f"{BASE_URL}/auction/{auction_id}/item/{item_id}/"


# ── pure parsing ─────────────────────────────────────────────────────────────

def _lot_id(rec: dict) -> str:
    return str(rec.get("id") or rec.get("item_id") or "?")


def _clean(text) -> str:
    """Entity-decoded, tag-free, single-spaced text."""
    t = html_lib.unescape(_TAG_RE.sub(" ", str(text or ""))).replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


def _money(v, *, what: str, lot_id) -> float:
    if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
        raise ValueError(f"auctionsinternational {lot_id}: {what} missing")
    try:
        f = float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        raise ValueError(f"auctionsinternational {lot_id}: garbled {what} {v!r}") from None
    if f != f or f in (float("inf"), float("-inf")) or f < 0:
        raise ValueError(f"auctionsinternational {lot_id}: bad {what} {v!r}")
    return f


def _int(v, *, what: str, lot_id) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise ValueError(f"auctionsinternational {lot_id}: garbled {what} {v!r}") from None
    if n < 0:
        raise ValueError(f"auctionsinternational {lot_id}: negative {what} {v!r}")
    return n


def parse_price(rec: dict) -> float:
    """The live bid when the lot has bids, else the starting bid. Missing or
    garbled raises — never a silent 0 (deals/ HARD RULE)."""
    lot_id = _lot_id(rec)
    if _int(rec.get("bid_count"), what="bid_count", lot_id=lot_id) > 0:
        price = _money(rec.get("current_bid"), what="current_bid", lot_id=lot_id)
        if price <= 0:
            raise ValueError(f"auctionsinternational {lot_id}: lot has bids but current_bid is {price}")
        return price
    return _money(rec.get("starting_bid"), what="starting_bid", lot_id=lot_id)


def _display_wall(rec: dict) -> tuple[datetime, ZoneInfo]:
    """The record's own display end time as (naive wall time, its zone)."""
    lot_id = _lot_id(rec)
    disp = rec.get("end_time_display")
    if disp:                                            # lot record (ItemData)
        m = _DETAIL_DISPLAY_RE.match(str(disp).strip())
        if not m:
            raise ValueError(f"auctionsinternational {lot_id}: garbled end_time_display {disp!r}")
        tz_name = rec.get("timezone")
        if not isinstance(tz_name, str) or not tz_name.strip():
            raise ValueError(f"auctionsinternational {lot_id}: lot record has no timezone name")
        try:
            zone = ZoneInfo(tz_name.strip())
        except Exception:
            raise ValueError(f"auctionsinternational {lot_id}: unknown timezone {tz_name!r}") from None
        if zone.key == SITE_TZ.key and m.group(3).upper() != "ET":
            raise ValueError(f"auctionsinternational {lot_id}: zone label {m.group(3)!r} is not ET")
        wall = datetime.strptime(f"{m.group(1)} {m.group(2).upper()}", "%b %d, %Y %I:%M:%S %p")
        return wall, zone
    disp = rec.get("display_end_time")
    if disp:                                            # list card (getitems)
        try:
            return datetime.strptime(str(disp).strip(), _LIST_DISPLAY_FMT), SITE_TZ
        except ValueError:
            raise ValueError(f"auctionsinternational {lot_id}: garbled display_end_time {disp!r}") from None
    raise ValueError(f"auctionsinternational {lot_id}: no display end time to check the zone against")


def parse_end(rec: dict) -> datetime:
    """Real end instant (UTC) = ``end_time - time_offset``.

    The epoch alone is never trusted: the record's own Eastern display string
    must name the same instant. A missing offset, a missing display string or a
    disagreement raises — a naive or shifted time is never read as UTC."""
    lot_id = _lot_id(rec)
    raw_end = rec.get("end_time") if rec.get("end_time") not in (None, "") else rec.get("end_time_unix")
    if raw_end in (None, ""):
        raise ValueError(f"auctionsinternational {lot_id}: no end_time — a lot without an end can't be tracked")
    end = _int(raw_end, what="end_time", lot_id=lot_id)
    off = rec.get("time_offset")
    if off is None or isinstance(off, bool) or str(off).strip() == "":
        raise ValueError(f"auctionsinternational {lot_id}: no time_offset — the epoch can't be read")
    try:
        offset = int(str(off).strip())
    except ValueError:
        raise ValueError(f"auctionsinternational {lot_id}: garbled time_offset {off!r}") from None
    if abs(offset) > MAX_OFFSET_S:
        raise ValueError(f"auctionsinternational {lot_id}: time_offset {offset} out of range")
    end_utc = datetime.fromtimestamp(end - offset, timezone.utc)
    wall, zone = _display_wall(rec)
    if end_utc.astimezone(zone).replace(tzinfo=None) != wall:
        raise ValueError(
            f"auctionsinternational {lot_id}: end_time {end} - offset {offset} = {end_utc.isoformat()} "
            f"does not match the site's display {wall} ({zone.key})")
    return end_utc


def _state(rec: dict) -> str:
    s = str(rec.get("state_abbreviation") or rec.get("state") or "").strip().upper()
    return s if len(s) == 2 and s.isalpha() else ""


def _hero(rec: dict) -> str:
    """The source's own photo link (its CDN). Never a copy."""
    for img in rec.get("images") or []:
        u = (img or {}).get("image_url") or (img or {}).get("thumb_url")
        if isinstance(u, str) and u.startswith("https://"):
            return u
    u = rec.get("thumb_url")
    return u if isinstance(u, str) and u.startswith("https://") else ""


def _status(rec: dict) -> str:
    """'STA' = live (the token deals/tracking.py uses), 'CLO' = ended."""
    closed = rec.get("closed")
    if not isinstance(closed, bool):
        raise ValueError(f"auctionsinternational {_lot_id(rec)}: no closed flag")
    return "CLO" if closed else "STA"


def _raw(rec: dict, native_id: str) -> dict:
    """Small, facts only. No description, no bidder, no seller text."""
    keys = ("id", "auction_id", "lot_number", "quantity", "end_time", "ends", "time_offset",
            "bid_count", "current_bid", "starting_bid", "minimum_bid", "buyer_premium",
            "premium_discount", "reserve_option", "has_reserve", "reserve_met",
            "bidding_extended", "extended_bidding", "closed", "category_id")
    raw = {k: rec.get(k) for k in keys if rec.get(k) is not None}
    raw["lot_url"] = lot_url(native_id)
    if len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES:
        raw = {k: raw[k] for k in ("id", "auction_id", "end_time", "time_offset", "lot_url") if k in raw}
    return raw


def native_id_of(rec: dict) -> str:
    item_id, auction_id = str(rec.get("id") or "").strip(), str(rec.get("auction_id") or "").strip()
    if not (item_id.isdigit() and auction_id.isdigit()):
        raise ValueError(f"auctionsinternational: record without ids {auction_id!r}/{item_id!r}")
    return f"{auction_id}/{item_id}"


def record_to_lot(rec: dict) -> Lot:
    """One item record (getitems card or ItemData) → Lot. ValueError on a
    missing price, end time, zone proof or id."""
    native_id = native_id_of(rec)
    lot_id = _lot_id(rec)
    price = parse_price(rec)
    end_utc = parse_end(rec)
    bids = _int(rec.get("bid_count"), what="bid_count", lot_id=lot_id)
    title = _clean(rec.get("title"))[:TITLE_MAX]
    if not title:
        raise ValueError(f"auctionsinternational {lot_id}: empty title")
    has_reserve = bool(rec.get("has_reserve"))
    status = _status(rec)
    asset_id, account_id, auction_synth = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=title, description="",              # item 16: no description text
        native_category_id=str(rec.get("category_id") or "").strip(),
        native_category_name=_clean(rec.get("category_name")),
        canonical_category="other",               # → deals' own classify pass runs
        end_utc=end_utc, bid_count=bids,
        opening_bid=_money(rec.get("starting_bid"), what="starting_bid", lot_id=lot_id),
        current_bid=price, currency_code="USD",
        high_bidder=0,                            # bidder ids are not kept
        has_reserve=has_reserve,
        reserve_not_met=has_reserve and rec.get("reserve_met") is False,
        reserve_price=None, is_free=False,
        seller="",                                # not in the facts-only list
        city=_clean(rec.get("mapping_city")), state=_state(rec),
        zip=str(rec.get("mapping_zip") or "").strip()[:10],
        lat=None, lng=None,
        hero_image_url=_hero(rec), status=status,
        is_sold=False,                            # a sale needs the seller's approval (Past Prices)
        raw=_raw(rec, native_id), site=SITE, native_id=native_id,
    )


def record_to_snapshot(rec: dict, now: datetime | None = None) -> Snapshot:
    """An ItemData record → Snapshot (refetch). ValueError on missing price/end."""
    ids = synth_ids(SITE, native_id_of(rec), ordinal=ORDINAL)
    return Snapshot(*ids, now or datetime.now().astimezone(),
                    _int(rec.get("bid_count"), what="bid_count", lot_id=_lot_id(rec)),
                    parse_price(rec), parse_end(rec), _status(rec))


def parse_items_page(data: dict) -> tuple[int, int, list[dict]]:
    """getitems answer → (total lots, total pages, item records)."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("auctionsinternational: getitems answer has no items list")
    try:
        total, pages = int(data.get("total")), int(data.get("total_pages"))
    except (TypeError, ValueError):
        raise ValueError("auctionsinternational: getitems answer has no total/total_pages") from None
    return total, pages, [i for i in data["items"] if isinstance(i, dict)]


def parse_item(data: dict) -> dict:
    """ItemData answer → the lot record."""
    if not isinstance(data, dict) or not data.get("id") or "end_time" not in data:
        raise ValueError("auctionsinternational: ItemData answer is not a lot record")
    return data


def parse_past_sales(data: dict) -> tuple[int, list[dict]]:
    """Past Prices answer → (total, rows). Each row: native_id, title,
    final_bid (float), sale_status (the site's word, e.g. 'Pending',
    'Approved'), is_sold (True only for 'Approved'). Bidder fields are dropped.
    A row with a garbled price raises."""
    if not isinstance(data, dict) or data.get("result") != "success" or not isinstance(data.get("data"), list):
        raise ValueError("auctionsinternational: past_sales answer is not a success list")
    rows = []
    for r in data["data"]:
        item_id, auction_id = str(r.get("item_id") or ""), str(r.get("auc_id") or "")
        if not (item_id.isdigit() and auction_id.isdigit()):
            raise ValueError(f"auctionsinternational: past sale without ids {auction_id!r}/{item_id!r}")
        status = str(r.get("item_status") or "").strip()
        rows.append({
            "native_id": f"{auction_id}/{item_id}",
            "title": _clean(r.get("item_title"))[:TITLE_MAX],
            "final_bid": _money(r.get("item_current_bid"), what="item_current_bid", lot_id=item_id),
            "sale_status": status,
            "is_sold": status == "Approved",
        })
    try:
        total = int(data.get("total"))
    except (TypeError, ValueError):
        raise ValueError("auctionsinternational: past_sales answer has no total") from None
    return total, rows


# ── adapter ──────────────────────────────────────────────────────────────────

class AuctionsInternationalAdapter:
    site = SITE

    def __init__(self, *, delay_s: float = DELAY_S, per_page: int = PER_PAGE, session=None):
        self.delay_s = max(float(delay_s), DELAY_S) if session is None else float(delay_s)
        self.per_page = per_page
        self._http = session or requests
        self._last_request = 0.0
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _post(self, url: str, form: dict) -> dict:
        """One logged-out form POST. No cookie, no Authorization header."""
        self._pace()
        r = self._http.post(url, data=form, headers=_HEADERS, timeout=30)
        if r.status_code in STOP_STATUSES:
            raise RuntimeError(f"auctionsinternational: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        try:
            data = json.loads(r.text)
        except (TypeError, ValueError):
            raise RuntimeError(f"auctionsinternational: non-JSON answer at {url} "
                               "(block or challenge page?) — stopping, not bypassing") from None
        if not isinstance(data, dict):
            raise RuntimeError(f"auctionsinternational: unexpected JSON at {url} — stopping")
        return data

    def fetch_items_page(self, page: int, keyword: str = "") -> dict:
        form = {"filters[page]": str(page), "filters[perpage]": str(self.per_page),
                "filters[allitems_sort]": SORT_ENDING_SOONEST}
        if keyword:
            form["filters[keyword]"] = keyword
        return self._post(ITEMS_URL, form)

    def fetch_lot(self, native_id: str) -> dict:
        auction_id, item_id = split_native_id(native_id)
        return parse_item(self._post(ITEM_URL, {"item_id": item_id, "auction_id": auction_id,
                                               "track_opened": "0"}))

    def fetch_past_sales(self, month: str, page: int = 1, per_page: int = 25) -> tuple[int, list[dict]]:
        """Past Prices for one month ("YYYY-MM"). The site answers 500 without a month."""
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise ValueError(f"auctionsinternational: month must be YYYY-MM, got {month!r}")
        return parse_past_sales(self._post(PAST_SALES_URL, {
            "past_sales_month": month, "past_sales_search": "", "sort": "", "order": "",
            "page": str(page), "perpage": str(per_page)}))

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (ids are synthesized,
        so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", SITE) == SITE and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None, **kw) -> Iterator[Lot]:
        """Open lots, ending soonest first. ``search_text`` narrows by keyword;
        without it the sweep reads every open lot (about 27 pages of 60)."""
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            _total, pages, records = parse_items_page(self.fetch_items_page(page, search_text))
            past_cutoff = False
            for rec in records:
                try:
                    native_id = native_id_of(rec)
                    if native_id in seen:
                        continue
                    seen.add(native_id)
                    lot = record_to_lot(rec)
                except ValueError as e:
                    print(f"[discover] skipping bad auctionsinternational lot {_lot_id(rec)}: {e}",
                          file=sys.stderr)
                    continue
                self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                if end_before is not None and lot.end_utc >= end_before:
                    past_cutoff = True          # sorted by end: the rest is later still
                    continue
                yield lot
            if past_cutoff or not records or page >= pages:
                break

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        found: dict[str, Snapshot] = {}
        for k in sorted({lot_key(*k) for k in keys}):
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = record_to_snapshot(self.fetch_lot(native_id))
            except ValueError as e:
                print(f"[refetch] skipping auctionsinternational {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404/500 = lot pulled; leave it to the watcher
                print(f"[refetch] auctionsinternational {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        """Always empty: photos of this source are never copied (item 16).
        The lot keeps the source's own link in ``hero_image_url``."""
        return []
