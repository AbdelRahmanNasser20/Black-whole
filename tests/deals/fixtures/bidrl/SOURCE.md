# BidRL — fixtures and gate evidence (2026-12-30)

Site: https://www.bidrl.com (AuctionMethod platform, consumer returns and overstock, California).

## How fetched
- `curl` and one adapter dry run. Logged-out, no cookies sent, no Authorization header, no key.
- Generic User-Agent (the adapter sends `Mozilla/5.0 (compatible; surplus-research/1.0)`).
- Two sessions on 2026-12-30 UTC. The first one (the probe) stopped at the Terms of Use. The
  second one made 5 requests after the operator decision below. One was not HTTP 200:
  `POST /api/ItemData` with a guessed item id answered **404** with the body `{}`.
- No 401, 403, 429, captcha or challenge page.

## Gate 1 — legal

**robots.txt** (`robots.txt`, GET /robots.txt): `User-agent: *` / `Disallow:` (empty = all
allowed) / `Crawl-delay: 5`. No AI-crawler rule. The adapter waits 5 s between requests.

**Terms of Use** (`terms.txt` = the text of GET /api/staticpage/terms, the body of the
"Terms of Use" page). Two clauses speak against this use.

§7 "Use of Content on the BidRL.com Website":

> Except as expressly stated otherwise, You are authorized to view, copy, print and distribute
> the content of this Website subject to the following conditions: (i) use must be for
> informational, non-commercial purposes only; (ii) any copy or portion thereof must include the
> BidRL.com' copyright notice "© 2012 BidRL.com, Inc. All Rights Reserved"; and (iii) no
> modifications shall be made to such content.

§16, "Access and Interference":

> You agree that You will not use any automatic device or manual process to monitor or copy
> BidRL.com web pages or the content contained herein. You agree that You will not use any
> device, software or routine to interfere or attempt to interfere with the proper working of
> the Website. You agree that You will not take any action that imposes an unreasonable or
> disproportionately large load on the infrastructure of the Website.

**Operator decision, 2026-12-30** (given to the build agent by the coordinator session):
"yes accept all of them and add them". The operator read §7 and §16 and accepted them.
Unlike the Auctions International clause (copyright wording), §16 names automated monitoring
in plain words: this is an accepted risk, not a reading that the clause does not apply.
Onboarding continues with the same limits as the sibling:
- The adapter stores facts only: title, price, bid count, end time, location, category, lot URL.
- It keeps the source's own photo link. It makes no photo copies (`fetch_gallery` returns `[]`).
- It stores no description text and no bidder name or id.
- Small load: one request per 5 s, at most 3 list requests a day (`chair` search) plus 30 lot
  re-reads per watch pass. The full list (6,231 open lots, 260 pages) is never swept.
- `enabled=False` in `deals/sites.py` until the integration branch.
- **Operator accepted, switched on 2026-12-30** (`enabled=True`; daily job, `chair` search only).

The first pass of this task stopped at §16. The build started only after that decision.

## Gate 2 — access
The public pages are an Angular shell (`js/app.rev173.js`). Logged-out pages load their data
from the same routes as Auctions International, with no key:

| Fixture | Request | Notes |
|---|---|---|
| `getitems_ending_soonest.json` | `POST /api/getitems`, form `filters[page]=1&filters[perpage]=24&filters[allitems_sort]=gc.end_time ASC` | 6,231 open lots; HTTP `Date: Wed, 30 Dec 2026 20:47:16 GMT` |
| `getitems_keyword_chair.json` | same + `filters[keyword]=chair`, `perpage=60` | 139 lots, 3 pages; `Date: 20:48:01 GMT` |
| `itemdata_open.json` | `POST /api/ItemData`, form `item_id=26193684&auction_id=193639&track_opened=0` | `Date: 20:48:08 GMT` |
| `itemdata_closed.json` | `POST /api/ItemData`, form `item_id=26187736&auction_id=193600&track_opened=0` | `Date: 21:21:36 GMT` |
| `timesync.json` | `GET /timesync.json` | `Date: 20:48:13 GMT` |

Also read, not saved: `/` (the shell), `GET /auction/193639/item/26193684/` (the short lot URL
the registry builds: HTTP 200, the shell), and `POST /api/getitems` with
`auction_id=193600&show_closed=closed` (2 closed cards; how the closed lot id was found).

**The fixtures are trimmed (facts only).** Removed from the real answers: description text
(`description`, `item_description`, `auction_description`, `disclaimers`, `payment_happens`,
`removal_happens`, `bid_note`, `extra_info`, `mobile_extra_info`), bidder ids and names
(`winner`, `high_bidder`, `highbidder_username`, `buyer_number`, `proxy_bid`), the
`bid_history` rows, increment tables, `items_offers`. List cards keep their first image only.
All other keys and values are as the site sent them. The untrimmed captures are not in git.

## Differences from Auctions International

1. **No `closed` flag**, on list cards or on `ItemData` (also not on the 2 closed cards).
   `ItemData` has `bidding_status`: `"Open"` (`itemdata_open.json`), `"Closed"`
   (`itemdata_closed.json`), and the server clock `current_time`. The site script closes a lot
   when `end_time <= current_time + time_offset`. Rule in the adapter: a lot record is closed
   when `bidding_status` is "Closed" or the clock is past the end; any other word raises. A
   list card has neither field and is live (getitems lists open lots). `live` is "1" on closed
   lots too: it is not a status.
2. **No `/api/past_sales` route.** A closed lot's final bid stays public on `ItemData`
   (79 bids, $20.25 in the fixture). `is_sold` is never set.
3. **Zone.** See Gate 3.
4. **A keyword search is not sorted by end time**, with the sort field sent (dry run
   2026-12-30: a lot ending 02:38:24 UTC came before one ending 02:37:48; in the fixture the
   first card ends Jan 1 and later cards end Dec 31). The unfiltered list is sorted.
   `end_before` filters a keyword sweep and never ends it early.

## Gate 3 — time zone proof (the epoch fields are NOT UTC)
1. `timesync.json` = `1798663693.584`. The HTTP `Date` of that answer is 20:48:13 GMT =
   1798663693. So the site clock (`current_time`) is real unix time.
2. `itemdata_open.json`: `end_time: 1798676190`, `time_offset: -7200`,
   `timezone: "America/Los_Angeles"`, `end_time_display: "Wed, Dec 30, 2026 at 06:16:30 pm  PT"`.
   `1798676190 - (-7200)` = 2026-12-31 02:16:30 UTC = 6:16:30 pm PST. It matches the display.
   Read as plain unix, the epoch would be 4:16:30 pm PST: two hours early.
3. `itemdata_closed.json`: `1798131746 + 7200` = 2026-12-24 19:02:26 UTC = 11:02:26 am PST =
   its display string.
4. List cards: `time_offset: -7200` on all 84; `timezone` is the same number, not a zone name.
   Card 193639/26193554: `end_time` 1798675200, display "Dec 30, 2026 06:00:00 PM" = 02:00 UTC.

Rule in the adapter: real end = `end_time - time_offset`. A lot record's own zone name and
display string must name the same instant, or the lot raises. A list card has no zone name, so
no zone is assumed for it: the offset alone is used, and a missing or garbled offset raises.

Every lot seen is in California (Anderson, Galt, Sacramento, Elk Grove, Modesto), and the
site's affiliate menu lists 12 locations, all in California. A lot in another zone was not
seen, so "another zone carries another offset" is not verified.

## Price and location
- Price = `current_bid` when `bid_count > 0`, else `starting_bid` (a no-bid card sends
  `current_bid: "0.00"`, `starting_bid: "1.00"`). Missing or garbled raises.
- `state` and `state_abbreviation` arrive as `"CA "` (trailing space); the adapter trims.
- `quantity` is "1" on every lot.
- Buyer's premium is per auction (`buyer_premium`: 13.000 and 15.000 seen), kept in `raw`.
  No entry in `deals/fees.SITE_BUYER_PREMIUM`.
