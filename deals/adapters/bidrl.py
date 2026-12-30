"""BidRL (bidrl.com) adapter.

Consumer returns and overstock from California warehouses, on the AuctionMethod
platform. The shared parsing and transport live in ``auctionmethod.py`` (same
``POST /api/getitems`` and ``POST /api/ItemData`` routes, same record keys as
Auctions International). This file is the tenant: its constants and the
things BidRL does differently.

robots.txt (2026-12-30): ``User-agent: *`` / ``Disallow:`` (empty) /
``Crawl-delay: 5``. Logged-out only, one request per ``DELAY_S`` seconds. A
401, 403, 429 or a non-JSON answer (a challenge page) stops the run. It is
never bypassed.

Terms of Use §7 (non-commercial use) and §16 "Access and Interference" (no
automatic device to monitor or copy pages): the operator read both and accepted
them (decision 2026-12-30). Quotes and the decision:
tests/deals/fixtures/bidrl/SOURCE.md. Facts only, like the sibling: no
description text, no bidder names or ids, no photo copies.

Differences from Auctions International:

1. No ``closed`` flag. A lot record (ItemData) says ``bidding_status``
   ("Open" / "Closed") and carries the server clock; the site script closes a
   lot when ``end_time <= current_time + time_offset``. Either one closes it. A
   list card has neither field: getitems lists open lots only, so a card is
   live, and ``refetch`` (ItemData) is what confirms a close.
2. No ``/api/past_sales`` route. The final bid of a closed lot comes from
   ItemData. ``is_sold`` stays False.
3. Zone. Real end = ``end_time - time_offset`` (the sibling's rule; here the
   offset is -7200). Only the lot record names a zone
   (``timezone = "America/Los_Angeles"``): there the display string must agree.
   A list card names none, so its end is the epoch rule alone — never a
   hardcoded zone.
4. A keyword search comes back in the site's own order, not by end time (seen
   on the 2026-12-30 dry run, with the sort field sent). So ``end_before``
   filters a keyword sweep but never ends it early.

``buyer_premium`` is per auction (13 % and 15 % seen): kept in ``raw``, never a
site constant in deals/fees.py.

Ids: native_id = ``"<auction_id>/<item_id>"``; the legacy trio is
``models.synth_ids("bidrl", native_id, ordinal=19)``.
"""
from __future__ import annotations

import requests  # noqa: F401  (the tests reach the transport through this name)

from deals.adapters.auctionmethod import (  # noqa: F401
    DELAY_S, RAW_MAX_BYTES, AuctionMethodAdapter, Tenant, lot_id_of)

SITE = "bidrl"
ORDINAL = 19                    # permanent — feeds synth_ids account_id = -19
BASE_URL = "https://www.bidrl.com"


class _BidrlTenant(Tenant):
    def status(self, rec: dict) -> str:
        """No ``closed`` flag here (difference 1 in the module docstring)."""
        lot_id = lot_id_of(rec)
        word, now = rec.get("bidding_status"), rec.get("current_time")
        if word is None and now is None:
            return "STA"                # list card: getitems lists open lots only
        word = str(word or "").strip().lower()
        if word not in ("open", "closed"):
            raise ValueError(f"bidrl {lot_id}: lot record has no open/closed bidding_status")
        if word == "closed":
            return "CLO"
        if now is None:
            return "STA"
        # the site script: closed when end_time <= current_time + time_offset
        clock = self.int_(now, what="current_time", lot_id=lot_id)
        return "CLO" if self.parse_end(rec).timestamp() <= clock else "STA"


TENANT = _BidrlTenant(site=SITE, ordinal=ORDINAL, base_url=BASE_URL)   # no site_tz: difference 3
ITEMS_URL = TENANT.items_url
ITEM_URL = TENANT.item_url

split_native_id = TENANT.split_native_id
lot_url = TENANT.lot_url
parse_price = TENANT.parse_price
parse_end = TENANT.parse_end
native_id_of = TENANT.native_id_of
record_to_lot = TENANT.record_to_lot
record_to_snapshot = TENANT.record_to_snapshot
parse_items_page = TENANT.parse_items_page
parse_item = TENANT.parse_item


class BidrlAdapter(AuctionMethodAdapter):
    site = SITE
    tenant = TENANT
    keyword_sorted = False      # difference 4
