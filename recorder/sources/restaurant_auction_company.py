"""Restaurant Auction Company (`bid.restaurantauctioncompany.com`,
Harrisburg, PA) — Maxanet tenant (monthly restaurant-equipment consignment
auctions).

Everything lives in `recorder/sources/maxanet.py`; this file only binds the
host + source name. Probed 2026-12-30: session cookies from `/Public`, search
partial + item detail answer 200 logged out. 0 current "chairs" items that
day (between monthly auctions — a clean `[]`), 1,121 past ones with
"Final Bid" + Sold label, so `sold_sweep()` carries the prices here. Auction
titles hold no "City, ST", so `raw.city/state` stay None.

Timezone America/Chicago although the seller is in Pennsylvania: same
platform bundle as every tenant (`moment.tz(..., "America/Chicago")`), and
the detail page's `data-nowdate` read 2:52 PM at 20:52 UTC. See maxanet.py.
robots.txt: `restaurantauctioncompany.com` disallows only WordPress admin
paths for `*` (and everything for `GPTBot`), no Crawl-delay; the `bid.` host
serves none (404). The 1 s per-host floor applies.
"""
from __future__ import annotations

from recorder.sources.maxanet import MaxanetSource

SOURCE = "restaurant_auction_company"


class RestaurantAuctionCompanySource(MaxanetSource):
    HOST = "https://bid.restaurantauctioncompany.com"
    SOURCE = SOURCE
    SITE_NAME = "Restaurant Auction Company"
