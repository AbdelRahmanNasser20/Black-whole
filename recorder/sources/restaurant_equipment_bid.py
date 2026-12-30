"""RestaurantEquipment.Bid (`bid.restaurantequipment.bid`) — Maxanet tenant
(a TAGeX Brands marketplace: restaurant closings, per-city auctions such as
"REB2128 - Fort Worth, TX").

Everything lives in `recorder/sources/maxanet.py`; this file only binds the
host + source name. Probed 2026-12-30: `/Public` sets the session cookies,
the `GetGlobalSearchResults` partial and `AuctionItemDetail` answer 200
logged out, same card markup as Wisconsin Surplus (lot label is a bare code,
"BDTCDA045", not "Lot - N"). `filter=Past` returned "No Data Available" for
"chairs" — this tenant shows no closed items in search, so `sold_sweep()` is
a clean `[]` and finals come from `poll()` on tracked lots.

Timezone America/Chicago: the tenant's own `/bundles/publicscripts` does
`moment.tz(inputdate, "MM-DD-YYYY HH:mm:ss", "America/Chicago")`, and the
detail page's `data-nowdate` read 2:47 PM at 20:47 UTC.
robots.txt: `www.restaurantequipment.bid` allows everything and has no
Crawl-delay; the `bid.` host serves none (404). The 1 s per-host floor applies.
The site's WordPress JSON (`prod3.maxanet.auction/WordpressApi/...`) is NOT used.
"""
from __future__ import annotations

from recorder.sources.maxanet import MaxanetSource

SOURCE = "restaurant_equipment_bid"


class RestaurantEquipmentBidSource(MaxanetSource):
    HOST = "https://bid.restaurantequipment.bid"
    SOURCE = SOURCE
    SITE_NAME = "RestaurantEquipment.Bid"
