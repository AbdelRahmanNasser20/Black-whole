"""Auctions International (auctionsinternational.com) adapter.

US municipal surplus on the AuctionMethod platform (the shared parsing and
transport live in ``auctionmethod.py``; this file is the tenant: its constants,
its zone and Past Prices). The public site is an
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

import re
from zoneinfo import ZoneInfo

import requests  # noqa: F401  (the tests reach the transport through this name)

from deals.adapters.auctionmethod import (  # noqa: F401  (re-exported: the public names stay here)
    DELAY_S, MAX_OFFSET_S, PER_PAGE, RAW_MAX_BYTES, SORT_ENDING_SOONEST, STOP_STATUSES,
    TITLE_MAX, UA, AuctionMethodAdapter, Tenant, clean)

SITE = "auctionsinternational"
ORDINAL = 15                    # permanent — feeds synth_ids account_id = -15
BASE_URL = "https://www.auctionsinternational.com"
SITE_TZ = ZoneInfo("America/New_York")
TENANT = Tenant(site=SITE, ordinal=ORDINAL, base_url=BASE_URL, site_tz=SITE_TZ, zone_label="ET")
ITEMS_URL = TENANT.items_url
ITEM_URL = TENANT.item_url
PAST_SALES_URL = f"{BASE_URL}/api/past_sales"

split_native_id = TENANT.split_native_id
lot_url = TENANT.lot_url
parse_price = TENANT.parse_price
parse_end = TENANT.parse_end
native_id_of = TENANT.native_id_of
record_to_lot = TENANT.record_to_lot
record_to_snapshot = TENANT.record_to_snapshot
parse_items_page = TENANT.parse_items_page
parse_item = TENANT.parse_item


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
            "title": clean(r.get("item_title"))[:TITLE_MAX],
            "final_bid": TENANT.money(r.get("item_current_bid"), what="item_current_bid", lot_id=item_id),
            "sale_status": status,
            "is_sold": status == "Approved",
        })
    try:
        total = int(data.get("total"))
    except (TypeError, ValueError):
        raise ValueError("auctionsinternational: past_sales answer has no total") from None
    return total, rows


# ── adapter ──────────────────────────────────────────────────────────────────

class AuctionsInternationalAdapter(AuctionMethodAdapter):
    site = SITE
    tenant = TENANT

    def fetch_past_sales(self, month: str, page: int = 1, per_page: int = 25) -> tuple[int, list[dict]]:
        """Past Prices for one month ("YYYY-MM"). The site answers 500 without a month."""
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise ValueError(f"auctionsinternational: month must be YYYY-MM, got {month!r}")
        return parse_past_sales(self._post(PAST_SALES_URL, {
            "past_sales_month": month, "past_sales_search": "", "sort": "", "order": "",
            "page": str(page), "perpage": str(per_page)}))
