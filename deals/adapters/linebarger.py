"""Linebarger Tax Sales (taxsales.lgbs.com) adapter: county tax-foreclosure sales.

Registered OFF. These are courthouse or county-run sales: the site shows the minimum
bid and the sale date, never a bid count or a result. The pipeline reads
``bid_count == 0`` at the close as "nobody bid" (deals/watcher_logic.py, the Last Call
page, the 0-bid digest), which would be a false statement here. Do not enable it before
those readers know a site without bid data. The server also omits its intermediate
certificate, so a live run fails today. Detail: tests/deals/fixtures/linebarger/SOURCE.md.

Access (2027-01-01): robots.txt has ``User-agent: *`` and no Disallow. The site's own
JSON list, logged-out, no key: ``GET /api/property_sales/?status=…&limit=100&offset=N``.
Only the two "Scheduled" statuses are read: the other rows have no sale date.

PRIVACY: never call ``/api/property_sales/<uid>/``. That answer holds ``case_style``, the
names of the owners being foreclosed. The list has no names, so ``refetch`` re-reads the
list. The cause number (it leads to the names) is not stored.

Price = ``minimum_bid`` (a lot without one is skipped). ``sale_date`` is the county's wall
time with no offset. Ids: native_id = ``uid``, the id in the public /detail/<uid> link.
"""
from __future__ import annotations

import re
import sys
import time
from datetime import datetime
from typing import Iterator
from zoneinfo import ZoneInfo

import requests

from deals.adapters.base import existing_wall_time, us_amount
from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "linebarger"
ORDINAL = 25                    # permanent: feeds synth_ids account_id = -25
BASE_URL = "https://taxsales.lgbs.com"
STATUSES = ("Scheduled for Auction", "Scheduled for Online Auction")
PAGE_SIZE = 100
MAX_PAGES = 5                   # per status; 273 + 112 rows on 2027-01-01
DELAY_S = 3.0
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
_ZONES = {"TX": "America/Chicago", "PA": "America/New_York"}
_MOUNTAIN_TX = frozenset({"EL PASO COUNTY", "HUDSPETH COUNTY"})
_UID_RE = re.compile(r"[0-9]+")
_ODD_RECORD = (AttributeError, TypeError, KeyError, OverflowError)


def lot_url(native_id: str) -> str:
    if not _UID_RE.fullmatch(str(native_id)):
        raise ValueError(f"{SITE}: bad native_id {native_id!r}")
    return f"{BASE_URL}/detail/{native_id}"


def sale_time(rec: dict) -> datetime:
    """The sale's start, aware. A state whose zone we have not checked raises."""
    zone = _ZONES.get(rec["state"])
    if not zone:
        raise ValueError(f"no time zone for state {rec['state']!r}")
    if rec["state"] == "TX" and rec["county"].upper() in _MOUNTAIN_TX:
        zone = "America/Denver"
    if not rec.get("sale_date"):
        raise ValueError("no sale date")
    when = datetime.fromisoformat(rec["sale_date"])
    return when if when.tzinfo else existing_wall_time(when, ZoneInfo(zone))


def record_to_lot(rec: dict) -> Lot:
    """One list record → Lot. ValueError on a missing id, price, date or county."""
    try:
        uid = str(rec["uid"])
        if not _UID_RE.fullmatch(uid):
            raise ValueError(f"bad uid {uid!r:.40}")
        if rec["status"] not in STATUSES:
            raise ValueError(f"unexpected status {rec['status']!r:.60}")
        price = us_amount(rec["minimum_bid"])
        end = sale_time(rec)
        county = rec["county"].strip().title()
        if not county:
            raise ValueError("no county")
        city = (rec["prop_city"] or "").strip().title()
        street = re.sub(r"\s+", " ", rec["prop_address_one"] or "").strip().title()
        place = ", ".join(x for x in (street, city) if x) or "address not listed"
        ids = synth_ids(SITE, uid, ordinal=ORDINAL)
        return Lot(
            *ids, title=f"Tax sale property: {place} ({county}, {rec['state']})"[:300], description="",
            native_category_id="95A", native_category_name="Real Estate Tax Deed and Lien Sales",
            canonical_category="real_estate", end_utc=end,
            bid_count=0, opening_bid=price, current_bid=price, currency_code="USD", high_bidder=0,
            has_reserve=False, reserve_not_met=False, reserve_price=None, is_free=False,
            seller=county, city=city, state=rec["state"], zip=(rec["prop_zipcode"] or "")[:10],
            lat=None, lng=None, hero_image_url="", status="STA", is_sold=False,
            raw={k: rec.get(k) for k in ("uid", "sale_id", "county", "precinct", "sale_type", "status",
                                         "sale_date", "value", "minimum_bid", "county_sale_list")},
            site=SITE, native_id=uid)
    except _ODD_RECORD as e:
        raise ValueError(f"unreadable record ({type(e).__name__}: {e})") from None


class LinebargerAdapter:
    site = SITE

    def __init__(self, *, delay_s: float = DELAY_S, session=None):
        self.delay_s = delay_s
        self._http = session or requests
        self._last_request = 0.0

    def _page(self, status: str, offset: int) -> dict:
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        r = self._http.get(f"{BASE_URL}/api/property_sales/", headers={"User-Agent": UA}, timeout=30,
                           params={"status": status, "limit": PAGE_SIZE, "offset": offset,
                                   "ordering": "sale_date"}, allow_redirects=False)
        if r.status_code in (401, 403, 429) or 300 <= r.status_code < 400:
            raise RuntimeError(f"{SITE}: HTTP {r.status_code} — stopping, not bypassing")
        r.raise_for_status()
        try:
            data = r.json()
        except ValueError:
            raise ValueError(f"{SITE}: the list is not JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("results"), list) \
                or not isinstance(data.get("count"), int):
            raise ValueError(f"{SITE}: the list has a new shape")
        if data["count"] > offset and not data["results"]:
            raise ValueError(f"{SITE}: {data['count']} sales announced, none at offset {offset}")
        return data

    def discover(self, *, category_ids: str = "", search_text: str = "", max_pages: int = MAX_PAGES,
                 end_before: datetime | None = None, **kw) -> Iterator[Lot]:
        needle = (search_text or "").strip().lower()
        seen: set[str] = set()
        kept = skipped = 0
        for status in STATUSES:
            for page in range(max(1, min(max_pages, MAX_PAGES))):
                data = self._page(status, page * PAGE_SIZE)
                for rec in data["results"]:
                    try:
                        lot = record_to_lot(rec)
                    except ValueError as e:
                        skipped += 1
                        uid = rec.get("uid") if isinstance(rec, dict) else None
                        print(f"[discover] skipping bad {SITE} lot {uid}: {e}", file=sys.stderr)
                        continue
                    kept += 1
                    if lot.native_id in seen or needle not in lot.title.lower() \
                            or (end_before is not None and lot.end_utc >= end_before):
                        continue
                    seen.add(lot.native_id)
                    yield lot
                if (page + 1) * PAGE_SIZE >= data["count"]:
                    break
        if skipped and not kept:
            raise ValueError(f"{SITE}: every sale read was garbled ({skipped} skipped, 0 kept)")

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        """Re-reads the list, never the detail route (owner names)."""
        wanted = {lot_key(*k) for k in keys}
        if not wanted:
            return {}
        now = datetime.now().astimezone()
        found = {}
        for lot in self.discover():
            k = lot_key(lot.asset_id, lot.account_id, lot.auction_id)
            if k in wanted:
                found[k] = Snapshot(lot.asset_id, lot.account_id, lot.auction_id, now,
                                    lot.bid_count, lot.current_bid, lot.end_utc, lot.status)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        return []
