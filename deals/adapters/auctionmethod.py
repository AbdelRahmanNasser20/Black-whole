"""AuctionMethod platform: what every site on it shares.

One site ("tenant") = one ``Tenant`` (the parsing rules: site key, ordinal,
base URL, zone proof) and one ``AuctionMethodAdapter`` subclass (the
transport). Tenants: ``auctionsinternational.py``, ``bidrl.py``.

The public pages are an Angular shell; a logged-out page loads its data from
the site's own JSON routes, with no key and no cookie:

  * ``POST /api/getitems`` (form ``filters[page]``, ``filters[perpage]``,
    ``filters[allitems_sort]``, optional ``filters[keyword]``) — every open
    lot, paged.
  * ``POST /api/ItemData`` (form ``item_id``, ``auction_id``,
    ``track_opened=0``) — one lot, still served after it closes.
    ``track_opened=0`` keeps our reads out of the lot's view counter.

End times. The epoch fields are NOT UTC. They run ``time_offset`` seconds away
from real unix time; the site's own countdown is
``end_time - (current_time + time_offset)``. So the real end is
``end_time - time_offset``. When the record names a zone, its display string
must agree with that instant, or the lot fails loud.

Facts only: title, price, bid count, end time, location, category, the lot URL
and the source's own photo link. Never description text, bidder names or ids,
and never a photo copy.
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

DELAY_S = 5.0                   # robots.txt Crawl-delay: 5 (User-agent: *) on both tenants
PER_PAGE = 60                   # the site's own options are 24/36/48/60
SORT_ENDING_SOONEST = "gc.end_time ASC"
# Generic on purpose: it does not name the operator or the project.
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"
HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*",
           "Accept-Language": "en-US,en;q=0.9"}
MAX_OFFSET_S = 14 * 3600        # a sane bound for time_offset
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
TITLE_MAX = 200
STOP_STATUSES = (401, 403, 429)

_TAG_RE = re.compile(r"<[^>]+>")
_LIST_DISPLAY_FMT = "%b %d, %Y %I:%M:%S %p"            # "Dec 21, 2026 07:25:00 PM"
_DETAIL_DISPLAY_RE = re.compile(                        # "Thu, Dec 17, 2026 at 08:10:00 pm  ET"
    r"^\w{3},\s+(\w{3} \d{1,2}, \d{4}) at (\d{1,2}:\d{2}:\d{2} [ap]m)\s+(\w+)$", re.I)


def lot_id_of(rec: dict) -> str:
    return str(rec.get("id") or rec.get("item_id") or "?")


def clean(text) -> str:
    """Entity-decoded, tag-free, single-spaced text."""
    t = html_lib.unescape(_TAG_RE.sub(" ", str(text or ""))).replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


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


class Tenant:
    """The parsing rules of one AuctionMethod site.

    ``site_tz`` + ``zone_label``: the one zone a site runs in. A list card
    names no zone, so its display string is checked against ``site_tz``.
    ``site_tz=None`` = the site names a zone only on the lot record: a card's
    end is ``end_time - time_offset`` alone, never a hardcoded zone."""

    def __init__(self, *, site: str, ordinal: int, base_url: str,
                 site_tz: ZoneInfo | None = None, zone_label: str = ""):
        self.site, self.ordinal, self.base_url = site, ordinal, base_url
        self.site_tz, self.zone_label = site_tz, zone_label
        self.items_url = f"{base_url}/api/getitems"
        self.item_url = f"{base_url}/api/ItemData"

    # -- URLs -----------------------------------------------------------------
    def split_native_id(self, native_id: str) -> tuple[str, str]:
        auction_id, _, item_id = str(native_id).partition("/")
        if not (auction_id.isdigit() and item_id.isdigit()):
            raise ValueError(f"{self.site}: bad native_id {native_id!r}")
        return auction_id, item_id

    def lot_url(self, native_id: str) -> str:
        """native_id "<auction_id>/<item_id>" → the public lot page."""
        auction_id, item_id = self.split_native_id(native_id)
        return f"{self.base_url}/auction/{auction_id}/item/{item_id}/"

    # -- pure parsing ---------------------------------------------------------
    def money(self, v, *, what: str, lot_id) -> float:
        if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
            raise ValueError(f"{self.site} {lot_id}: {what} missing")
        try:
            f = float(str(v).replace("$", "").replace(",", "").strip())
        except ValueError:
            raise ValueError(f"{self.site} {lot_id}: garbled {what} {v!r}") from None
        if f != f or f in (float("inf"), float("-inf")) or f < 0:
            raise ValueError(f"{self.site} {lot_id}: bad {what} {v!r}")
        return f

    def int_(self, v, *, what: str, lot_id) -> int:
        try:
            n = int(str(v).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{self.site} {lot_id}: garbled {what} {v!r}") from None
        if n < 0:
            raise ValueError(f"{self.site} {lot_id}: negative {what} {v!r}")
        return n

    def parse_price(self, rec: dict) -> float:
        """The live bid when the lot has bids, else the starting bid. Missing or
        garbled raises — never a silent 0 (deals/ HARD RULE)."""
        lot_id = lot_id_of(rec)
        if self.int_(rec.get("bid_count"), what="bid_count", lot_id=lot_id) > 0:
            price = self.money(rec.get("current_bid"), what="current_bid", lot_id=lot_id)
            if price <= 0:
                raise ValueError(f"{self.site} {lot_id}: lot has bids but current_bid is {price}")
            return price
        return self.money(rec.get("starting_bid"), what="starting_bid", lot_id=lot_id)

    def _display_wall(self, rec: dict) -> tuple[datetime, ZoneInfo] | None:
        """The record's own display end time as (naive wall time, its zone).
        None = a list card of a tenant without ``site_tz``: no zone to check."""
        lot_id = lot_id_of(rec)
        disp = rec.get("end_time_display")
        if disp:                                            # lot record (ItemData)
            m = _DETAIL_DISPLAY_RE.match(str(disp).strip())
            if not m:
                raise ValueError(f"{self.site} {lot_id}: garbled end_time_display {disp!r}")
            tz_name = rec.get("timezone")
            if not isinstance(tz_name, str) or not tz_name.strip():
                raise ValueError(f"{self.site} {lot_id}: lot record has no timezone name")
            try:
                zone = ZoneInfo(tz_name.strip())
            except Exception:
                raise ValueError(f"{self.site} {lot_id}: unknown timezone {tz_name!r}") from None
            if self.site_tz is not None and zone.key == self.site_tz.key \
                    and m.group(3).upper() != self.zone_label:
                raise ValueError(f"{self.site} {lot_id}: zone label {m.group(3)!r} is not {self.zone_label}")
            wall = datetime.strptime(f"{m.group(1)} {m.group(2).upper()}", "%b %d, %Y %I:%M:%S %p")
            return wall, zone
        if self.site_tz is None:
            return None
        disp = rec.get("display_end_time")
        if disp:                                            # list card (getitems)
            try:
                return datetime.strptime(str(disp).strip(), _LIST_DISPLAY_FMT), self.site_tz
            except ValueError:
                raise ValueError(f"{self.site} {lot_id}: garbled display_end_time {disp!r}") from None
        raise ValueError(f"{self.site} {lot_id}: no display end time to check the zone against")

    def parse_end(self, rec: dict) -> datetime:
        """Real end instant (UTC) = ``end_time - time_offset``.

        The record's own display string, when it has a zone, must name the same
        instant. A missing offset or a disagreement raises — a naive or shifted
        time is never read as UTC."""
        lot_id = lot_id_of(rec)
        raw_end = rec.get("end_time") if rec.get("end_time") not in (None, "") else rec.get("end_time_unix")
        if raw_end in (None, ""):
            raise ValueError(f"{self.site} {lot_id}: no end_time — a lot without an end can't be tracked")
        end = self.int_(raw_end, what="end_time", lot_id=lot_id)
        off = rec.get("time_offset")
        if off is None or isinstance(off, bool) or str(off).strip() == "":
            raise ValueError(f"{self.site} {lot_id}: no time_offset — the epoch can't be read")
        try:
            offset = int(str(off).strip())
        except ValueError:
            raise ValueError(f"{self.site} {lot_id}: garbled time_offset {off!r}") from None
        if abs(offset) > MAX_OFFSET_S:
            raise ValueError(f"{self.site} {lot_id}: time_offset {offset} out of range")
        end_utc = datetime.fromtimestamp(end - offset, timezone.utc)
        proof = self._display_wall(rec)
        if proof is not None:
            wall, zone = proof
            if end_utc.astimezone(zone).replace(tzinfo=None) != wall:
                raise ValueError(
                    f"{self.site} {lot_id}: end_time {end} - offset {offset} = {end_utc.isoformat()} "
                    f"does not match the site's display {wall} ({zone.key})")
        return end_utc

    def status(self, rec: dict) -> str:
        """'STA' = live (the token deals/tracking.py uses), 'CLO' = ended."""
        closed = rec.get("closed")
        if not isinstance(closed, bool):
            raise ValueError(f"{self.site} {lot_id_of(rec)}: no closed flag")
        return "CLO" if closed else "STA"

    def _raw(self, rec: dict, native_id: str) -> dict:
        """Small, facts only. No description, no bidder, no seller text."""
        keys = ("id", "auction_id", "lot_number", "quantity", "end_time", "ends", "time_offset",
                "bid_count", "current_bid", "starting_bid", "minimum_bid", "buyer_premium",
                "premium_discount", "reserve_option", "has_reserve", "reserve_met",
                "bidding_extended", "extended_bidding", "closed", "category_id")
        raw = {k: rec.get(k) for k in keys if rec.get(k) is not None}
        raw["lot_url"] = self.lot_url(native_id)
        if len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES:
            raw = {k: raw[k] for k in ("id", "auction_id", "end_time", "time_offset", "lot_url") if k in raw}
        return raw

    def native_id_of(self, rec: dict) -> str:
        item_id, auction_id = str(rec.get("id") or "").strip(), str(rec.get("auction_id") or "").strip()
        if not (item_id.isdigit() and auction_id.isdigit()):
            raise ValueError(f"{self.site}: record without ids {auction_id!r}/{item_id!r}")
        return f"{auction_id}/{item_id}"

    def record_to_lot(self, rec: dict) -> Lot:
        """One item record (getitems card or ItemData) → Lot. ValueError on a
        missing price, end time, zone proof or id."""
        native_id = self.native_id_of(rec)
        lot_id = lot_id_of(rec)
        price = self.parse_price(rec)
        end_utc = self.parse_end(rec)
        bids = self.int_(rec.get("bid_count"), what="bid_count", lot_id=lot_id)
        title = clean(rec.get("title"))[:TITLE_MAX]
        if not title:
            raise ValueError(f"{self.site} {lot_id}: empty title")
        has_reserve = bool(rec.get("has_reserve"))
        status = self.status(rec)
        asset_id, account_id, auction_synth = synth_ids(self.site, native_id, ordinal=self.ordinal)
        return Lot(
            asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
            title=title, description="",              # facts only: no description text
            native_category_id=str(rec.get("category_id") or "").strip(),
            native_category_name=clean(rec.get("category_name")),
            canonical_category="other",               # → deals' own classify pass runs
            end_utc=end_utc, bid_count=bids,
            opening_bid=self.money(rec.get("starting_bid"), what="starting_bid", lot_id=lot_id),
            current_bid=price, currency_code="USD",
            high_bidder=0,                            # bidder ids are not kept
            has_reserve=has_reserve,
            reserve_not_met=has_reserve and rec.get("reserve_met") is False,
            reserve_price=None, is_free=False,
            seller="",                                # not in the facts-only list
            city=clean(rec.get("mapping_city")), state=_state(rec),
            zip=str(rec.get("mapping_zip") or "").strip()[:10],
            lat=None, lng=None,
            hero_image_url=_hero(rec), status=status,
            is_sold=False,                            # a closed lot alone is not a confirmed sale
            raw=self._raw(rec, native_id), site=self.site, native_id=native_id,
        )

    def record_to_snapshot(self, rec: dict, now: datetime | None = None) -> Snapshot:
        """An ItemData record → Snapshot (refetch). ValueError on missing price/end."""
        ids = synth_ids(self.site, self.native_id_of(rec), ordinal=self.ordinal)
        return Snapshot(*ids, now or datetime.now().astimezone(),
                        self.int_(rec.get("bid_count"), what="bid_count", lot_id=lot_id_of(rec)),
                        self.parse_price(rec), self.parse_end(rec), self.status(rec))

    def parse_items_page(self, data: dict) -> tuple[int, int, list[dict]]:
        """getitems answer → (total lots, total pages, item records)."""
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError(f"{self.site}: getitems answer has no items list")
        try:
            total, pages = int(data.get("total")), int(data.get("total_pages"))
        except (TypeError, ValueError):
            raise ValueError(f"{self.site}: getitems answer has no total/total_pages") from None
        return total, pages, [i for i in data["items"] if isinstance(i, dict)]

    def parse_item(self, data: dict) -> dict:
        """ItemData answer → the lot record."""
        if not isinstance(data, dict) or not data.get("id") or "end_time" not in data:
            raise ValueError(f"{self.site}: ItemData answer is not a lot record")
        return data


class AuctionMethodAdapter:
    """Transport + the adapter contract. A subclass sets ``tenant`` and ``site``."""
    tenant: Tenant
    keyword_sorted = True       # False = the site's keyword search ignores the end-time sort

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
        site = self.tenant.site
        self._pace()
        r = self._http.post(url, data=form, headers=HEADERS, timeout=30)
        if r.status_code in STOP_STATUSES:
            raise RuntimeError(f"{site}: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        try:
            data = json.loads(r.text)
        except (TypeError, ValueError):
            raise RuntimeError(f"{site}: non-JSON answer at {url} "
                               "(block or challenge page?) — stopping, not bypassing") from None
        if not isinstance(data, dict):
            raise RuntimeError(f"{site}: unexpected JSON at {url} — stopping")
        return data

    def fetch_items_page(self, page: int, keyword: str = "") -> dict:
        form = {"filters[page]": str(page), "filters[perpage]": str(self.per_page),
                "filters[allitems_sort]": SORT_ENDING_SOONEST}
        if keyword:
            form["filters[keyword]"] = keyword
        return self._post(self.tenant.items_url, form)

    def fetch_lot(self, native_id: str) -> dict:
        auction_id, item_id = self.tenant.split_native_id(native_id)
        return self.tenant.parse_item(self._post(self.tenant.item_url, {
            "item_id": item_id, "auction_id": auction_id, "track_opened": "0"}))

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (ids are synthesized,
        so they can't be reversed)."""
        site = self.tenant.site
        for l in lots:
            if getattr(l, "site", site) == site and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None, **kw) -> Iterator[Lot]:
        """Open lots, ending soonest first. ``search_text`` narrows by keyword;
        without it the sweep reads every open lot."""
        t = self.tenant
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            _total, pages, records = t.parse_items_page(self.fetch_items_page(page, search_text))
            past_cutoff = False
            for rec in records:
                try:
                    native_id = t.native_id_of(rec)
                    if native_id in seen:
                        continue
                    seen.add(native_id)
                    lot = t.record_to_lot(rec)
                except ValueError as e:
                    print(f"[discover] skipping bad {t.site} lot {lot_id_of(rec)}: {e}",
                          file=sys.stderr)
                    continue
                self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                if end_before is not None and lot.end_utc >= end_before:
                    past_cutoff = True          # sorted by end: the rest is later still
                    continue
                yield lot
            if search_text and not self.keyword_sorted:
                past_cutoff = False         # unsorted: a later page can hold an earlier lot
            if past_cutoff or not records or page >= pages:
                break

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        t = self.tenant
        found: dict[str, Snapshot] = {}
        for k in sorted({lot_key(*k) for k in keys}):
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = t.record_to_snapshot(self.fetch_lot(native_id))
            except ValueError as e:
                print(f"[refetch] skipping {t.site} {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404/500 = lot pulled; leave it to the watcher
                print(f"[refetch] {t.site} {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        """Always empty: photos of these sources are never copied.
        The lot keeps the source's own link in ``hero_image_url``."""
        return []
