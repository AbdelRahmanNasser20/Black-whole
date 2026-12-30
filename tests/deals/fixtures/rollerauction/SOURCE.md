# Roller Auctions fixtures — source

- Summary: bid.rollerauction.com (Roller & Associates, Inc., Denver CO) is an Auctioneer Software site, the same platform as txauction.com. Data = the inline `window.__APOLLO_STATE__ = {...}` script. The legal gate passed.
  - Fetched 2026-12-30, logged-out, generic browser User-Agent, 3 s or more between requests.
  - 12 requests to bid.rollerauction.com (10 for the gate and fixtures, 2 in the live dry run), all 200. 2 more to the marketing host rollerauction.com (robots.txt, home page), both 200. No 403, 429 or challenge.
  - Platform evidence: `window.__APOLLO_STATE__` with `Auction.<id>` / `AuctionLot.<id>` entities, images under `d3j17a2r8lnfte.cloudfront.net/rol/` and the S3 bucket `auctioneersoftware`, the same robots.txt as txauction.com.

## Legal gate

- `probe/robots.txt` — `https://bid.rollerauction.com/robots.txt`.
  - `User-agent: *` disallows `/api`, `/asset`, `/admin` and every URL with a `search`, `filter`, `sort` or `pageSize` query (`/*?search`, `/*&search`, `/*?filter`, `/*?sort`, `/*?pageSize`, `/*?*_search`, `/*?*_filter`, `/*?*_sort`, `/*?*_page_size`).
  - It does not disallow `/auctions`, `/auctions/<id>`, `/auctions/<id>?page=N`, `/auctions/<id>/lot/<id>` or `/past-auctions`.
  - `Crawl-delay: 10` is for SemrushBot, SemrushBot-SA and PetalBot only. There is no Crawl-delay for `*`. The adapter waits 3 s.
  - The adapter never searches: the site search is a disallowed URL. It walks the catalogs.
- rollerauction.com (HubSpot marketing site, not read by the adapter): robots.txt disallows only HubSpot preview paths.
- `terms.txt` — `https://bid.rollerauction.com/terms` ("Roller and Associates, Inc. Terms and Conditions"), main text only.
  - It covers registration, bidding, payment, removal and the buyer's premium: "The terms and conditions for registration and bidding apply to each and every auction conducted by Roller Auctions both for you as a Buyer and potentially a Seller."
  - "Our descriptions and photos are simply a guide to help you determine value."
  - It has no clause on robots, scraping, automated access, monitoring or copying of pages.
- `https://bid.rollerauction.com/privacy` — read. It covers personal data only. No clause on automated access.
- No CAPTCHA, no bot wall, no login for listings.
- **Result: pass.**
- **Operator accepted, switched on 2026-12-30** (`enabled=True`).

## Files

- Trim, all pages: the file keeps only the Apollo script, compact. `ROOT_QUERY` keeps the `lots(` / `auctions(` / `auction(` / `lot(` keys. `Auction.*` long fields (`description`, `description_plain`, `terms`, `removal_times`, `preview`, `highlights`, `documents`, `full_contacts`, `real_estate_info`, alerts) are null. `AuctionLot.*` drop `nextLot`, `prevLot`, `full_auction`, `bid_increment`, `asset_url(…)`; the nested `auction` has the same long fields null. Every `winning_bidder.user_display` (a bidder number) is `REDACTED`. Each file starts with a comment that names its fetch URL and a second comment with a verbatim excerpt of the page's `window.REDUX_DATA` (`companyInfo`, with the time zone).
- `auctions_index.html` — `/auctions` (10 live or upcoming auctions, `pageSize` 50, total 10). 7 of them have `front_visible_lot_count` 0: the office is closed until 2027-01-04 and those catalogs are not published.
- `catalog_closed_page6.html` — `/auctions/25098?page=6` ("December 1, 2026- Restaurant Equipment", closed, 519 lots, 50 per page). 7 lots are kept: lot numbers 260, 261, 288 to 292. Lot 288 = "(13) Metal Stacking Chairs", $100, 15 bids.
- `catalog_upcoming.html` — `/auctions/25105` ("January 13, 2027 - Construction & Contracting Equipment", upcoming, 660 lots). The first 5 lots are kept: no bids, starting bid $5, no lot number yet.
- `lot_page.html` — `/auctions/25098/lot/631346` (lot 288, ended 2026-12-01T21:16:00Z, 1 image).
- `probe/robots.txt`, `terms.txt` — the legal record above.

## What the fixtures prove

- **Time zone = US Mountain.**
  - Every page sets `"companyInfo":{…,"timezone":"US/Mountain"}`.
  - `end_time` is ISO 8601 with `Z`. Auction 25098: `2026-12-01T20:00:00Z` = 1:00 pm MST. The auction text states the inspection ends at that hour: "Inspection Times: Monday (11/30) from 8:15am - 4:45pm (MST) Tuesday (12/01) from 8:15am - 1:00pm (MST)".
  - The adapter reads a time WITHOUT an offset as `America/Denver`, never as UTC. No such time was seen.
- **Pagination.** `/auctions/25098?page=6` answers `pagination:{page:6,pageSize:50}` with other lots and the same total.
- **Closed prices are public.** A closed catalog and a closed lot page give the final price and the bid count.
- **Staggered close.** Lots of one auction end some seconds apart; a late bid moves `end_time`.
- **Location.** The catalog's `auction_location` gives city, state and ZIP (Denver, CO 80229). The adapter uses it for every lot of that catalog.
- **Currency.** `companyInfo.address.country.code` = `US`. The tenant is USD.

## Not seen (no fixture)

- A lot with a reserve, or a closed lot with no sale.
- A live lot with bids (every open catalog was upcoming on 2026-12-30).
- A seller name on a lot (`basic_consignor` is null; the seller is in the auction title only, for example "City of Aurora Impound Vehicles").
