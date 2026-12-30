"""Obenauf Auction Service (`bid.obenaufauctionsonline.com`, Round Lake, IL) —
Maxanet tenant (Illinois village, park-district, school and library surplus
plus consignment auctions; 6,156 past "chairs" items at probe time).

Everything lives in `recorder/sources/maxanet.py`; this file binds the host,
the source name and ONE switch. Probed 2026-12-30: session cookies from
`/Public`, search partial + item detail answer 200 logged out, same card
markup and the same deterministic id tokens as Wisconsin Surplus.

**This tenant leaves the item Title field empty.** The search card has the
lot number ("122.014"), price, dates and photo, and an empty
`.auction-Itemlist-Title` — no alt text, no snippet. The detail page's title
is empty too; the item text is its description only (`hdn_Description`).
So `KEEP_UNTITLED_CARDS`: discover()/sold_sweep() keep an untitled card on
the site search's word (it was returned for a `FURNITURE_TERMS` query) with
NO extra request, and `poll()` — which reads the detail page anyway — fills
`raw.title` from the description. A discovered row has an empty title until
its first poll; a Past card that was never tracked stays untitled.

Timezone America/Chicago: the tenant's own `/bundles/publicscripts` does
`moment.tz(inputdate, "MM-DD-YYYY HH:mm:ss", "America/Chicago")`, and the
detail page's `data-nowdate` read 2:59 PM at 20:59 UTC.
robots.txt: the `bid.` host serves none (404). `obenaufauctionsonline.com`
(the marketing site) disallows everything for `GPTBot` and only WordPress
paths for `*`, no Crawl-delay. The 1 s per-host floor applies.
Auction titles hold no "City, ST", so `raw.city/state` stay None.
"""
from __future__ import annotations

from recorder.sources.maxanet import MaxanetSource

SOURCE = "obenauf"


class ObenaufSource(MaxanetSource):
    HOST = "https://bid.obenaufauctionsonline.com"
    SOURCE = SOURCE
    SITE_NAME = "Obenauf Auction Service"
    KEEP_UNTITLED_CARDS = True
