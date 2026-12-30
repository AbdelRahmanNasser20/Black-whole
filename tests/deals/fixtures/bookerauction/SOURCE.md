# Booker Auction fixtures — source

- Summary: www.bookerauction.co (Booker Auction Company, Eltopia WA) is an Auctioneer Software site, the same platform as txauction.com and bid.rollerauction.com. Data = the inline `window.__APOLLO_STATE__ = {...}` script. The legal gate passed by an operator decision, with a "no copies" limit.
  - Fetched 2026-12-30, logged-out, User-Agent `Mozilla/5.0 (compatible; surplus-research/1.0)`, 3 s or more between requests.
  - 12 requests to www.bookerauction.co in this session (8 for the gate and fixtures, 4 in the live dry run). 11 answered 200. 1 answered 301: `/auctions/10194` → its slug URL (not followed at once; asked again 60 s later). No 403, 429 or challenge. An earlier session the same day made 4 more (robots.txt, terms, 2 pages).
  - Platform evidence: `Auction.<id>` / `AuctionLot.<id>` entities, images under `d3j17a2r8lnfte.cloudfront.net/bkr2/`, the same robots.txt as Roller.

## Legal gate

- `probe/robots.txt` — `https://www.bookerauction.co/robots.txt`. The `User-agent: *` block is the same, line for line, as Roller's and txauction's.
  - It disallows `/api`, `/asset`, `/admin` and every URL with a `search`, `filter`, `sort` or `pageSize` query.
  - It does not disallow `/auctions`, `/auctions/<id>`, `/auctions/<id>?page=N`, `/auctions/<id>/lot/<id>` or `/past-auctions`.
  - `Crawl-delay: 10` is for SemrushBot, SemrushBot-SA and PetalBot only. There is no Crawl-delay for `*`. The adapter waits 3 s.
- `terms.txt` — `https://www.bookerauction.co/terms` ("Web Site Agreement"), main text only, tags removed.
  - §1 Copyright, Licenses and Idea Submissions: "YOU MAY NOT MODIFY, COPY, REPRODUCE, REPUBLISH, UPLOAD, POST, TRANSMIT, OR DISTRIBUTE, IN ANY MANNER, THE MATERIAL ON THE SITE, INCLUDING TEXT, GRAPHICS, CODE AND/OR SOFTWARE. You may print and download portions of material from the different areas of the Site solely for your own non-commercial use provided that you agree not to change or delete any copyright or proprietary notices from the materials."
  - The Terms have no clause on robots, scraping, automated access or monitoring.
- No CAPTCHA, no bot wall, no login for listings.
- **First result: STOP** (the gate lists "copying"). An earlier session stopped here and built nothing.
- **Operator decision, 2026-12-30, relayed by the coordinating agent:** "yes accept all of them and add them". He read §1 and accepted it, as he did for the same class of clause on MachineryMax (§7 and §13, 2026-12-10). Gate passed on that basis.
  - Limit kept from the MachineryMax decision: **no photo copies**. `deals/sites.py` sets `archive=False` (the source's own photo LINK only) and `classify=False`.
  - Not the same as MachineryMax: the platform adapter stores the lot's description text (`Lot.description`, and a cut copy in `raw`). The MachineryMax adapter stores none. The decision for this site did not state a "facts only" limit. If the operator wants one, it is a change in `auctioneersoftware.py`.
- The site stays `enabled=False` until the operator flips it.
- **Operator accepted, switched on 2026-12-30** (`enabled=True`, `links_only=True`: no photo and no description text on a public page).

## Files

- Trim, all pages: the file keeps only the Apollo script, compact. `ROOT_QUERY` keeps the `lots(` / `auctions(` / `auction(` / `lot(` keys. `Auction.*` long fields (`description`, `description_plain`, `terms`, `removal_times`, `preview`, `highlights`, `documents`, `full_contacts`, `real_estate_info`, alerts) are null. `AuctionLot.*` drop `nextLot`, `prevLot`, `full_auction`, `bid_increment`, `asset_url(…)`; the nested `auction` has the same long fields null. Every `winning_bidder.user_display` (a bidder number) is `REDACTED`. Each file starts with a comment that names its fetch URL and a second comment with a verbatim excerpt of the page's `window.REDUX_DATA` (`companyInfo`, with the time zone).
- `auctions_index.html` — `/auctions` (7 upcoming auctions, `pageSize` 20, total 7). Each has `public_url` (its slug URL) and `public_domain`. This site's index has no `front_visible_lot_count`.
- `catalog_closed.html` — `/auctions/10189-lewiston-ziggys-home-improvement-inventory-surplus-auction` (closed 2026-12-09, 330 lots, 25 per page). 7 lots are kept: lot numbers 110 and 118 to 123. Lots 121 and 122 closed with no bid.
- `catalog_not_published.html` — `/auctions/10194-pasco-crumbl-cookies-bakery-liquidation-auction` (upcoming, bidding opens 2027-01-08; `lots()` total 0).
- `lot_page.html` — `/auctions/10189/lot/78538-bathroom-fixtures` (lot 110, 87 bids, $98, ended 2026-12-09T20:22:09Z, 5 images).
- `probe/robots.txt`, `terms.txt` — the legal record above.

## What the fixtures prove

- **Time zone = US Pacific.**
  - Every page sets `"companyInfo":{…,"timezone":"US/Pacific"}`. The tenant uses `America/Los_Angeles`; the test checks that the two give the same offset in winter and in summer.
  - `end_time` is ISO 8601 with `Z`. Auction 10189: `2026-12-09T20:00:00Z` = 12:00 noon PST. Lot 110 ended 22 minutes later (late bids).
  - The UTC hour moves with daylight time, so the local hour is the fixed one. `/past-auctions` (read, not saved): "Annual September Farm and Machinery Auction" ended `2026-09-23T17:00:00Z` and "Annual December Farm & Machinery Auction" ended `2026-12-16T18:00:00Z`. Both are 10:00 am Pacific.
  - No page states a closing hour in words. The adapter reads a time WITHOUT an offset as `America/Los_Angeles`, never as UTC. No such time was seen.
- **The auction's address, not the company's.** The company is in Eltopia, WA. Auction 10189 was in Lewiston, Idaho: `auction_location` gives Lewiston, ID 83501, and the lots get that.
- **A closed lot with no bid** has `bid_count` 0 and `is_no_sale`: status `RNM`, price = the starting bid, `is_sold` false.
- **Closed prices are public.** A closed catalog and a closed lot page give the final price and the bid count.
- **Redirect.** `/auctions/<id>` answers 301 to the slug URL. The index gives the slug URL (`public_url`), so the walk asks for that one. Every answer carries `ratelimit-limit: 1` with a reset about 1 s later.
- **Currency.** `companyInfo.address.country.code` = `US`. The tenant is USD.

## Data notes

- Some auctions cover several states and say so in the city field: auction 10180 has city "Washington, Oregon" with state ID, and 10190 has city "Idaho, Oregon" with state WA. The adapter stores what the site gives.
- The site sells farm machinery and land more than furniture. A land auction is one lot with a high price.

## Live dry run, 2026-12-30

- `python -m deals.cli discover --site bookerauction --limit 20 --dry-run` → **0 lots**, nothing written. 4 requests (the index and the 3 catalogs that close soonest), 3 s apart, all 200.
- All 7 listed auctions are upcoming and none has published its lots yet (the first opens 2027-01-08).

## Not seen (no fixture)

- A live lot (open for bids), with or without bids.
- A lot with a reserve.
- A seller name on a lot.
- Page 2 of a catalog through the slug URL (`<slug>?page=2`). On Roller the same page was read through `/auctions/<id>?page=6`.
