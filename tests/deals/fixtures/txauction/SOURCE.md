# TXAuction fixtures — source

- Fetched 2026-10-10, logged-out, plain `requests`/curl, UA `Mozilla/5.0 (BLACKWHOLE deal tracker; contact: abdel@black-whole.com)`, 3 s between requests. Every page answered 200.
- Site: txauction.com (Gaston & Sheehan Auctioneers, Pflugerville TX) — React SSR on AuctioneerSoftware. Data = the inline `window.__APOLLO_STATE__ = {...}` script.
- **Trimmed**: each file keeps only that script, re-serialised compact. `ROOT_QUERY` keeps the `lots(` / `auctions(` / `auction(` / `lot(` keys only (site settings + menus dropped); `Auction.*` entities have their long HTML fields (`description`, `terms`, `removal_times`, `preview`, `_shipping_info*`, `highlights`, `documents`, `featured_attachments`) set to null; `AuctionLot.*` drop `nextLot`/`prevLot`/`full_auction`. Every field the adapter reads is untouched.
- `search_page.html` — `https://www.txauction.com/search?search=chair` (1 live hit: an artwork lot whose description mentions a chair — search is full-text).
- `search_page_seating.html` — `https://www.txauction.com/search?search=seating` (2 live hits, both artwork).
- `auctions_index.html` — `https://www.txauction.com/auctions` (20 live/upcoming auctions with `auction_location`; total 20, pageSize 50).
- `catalog_page.html` — `https://www.txauction.com/auctions/31431` (City of Austin Convention Center, closed 2026-08-14: 11 "(N) MTS Seating Omega Stacker event chairs" lots, 50–500 chairs, $350–$5,705).
- `lot_page.html` — `https://www.txauction.com/auctions/31431/lot/57702-lot-11` ("(500) MTS Seating …", 682 bids, $5,645, ended 2026-08-14T16:58Z, winner `f****r`, 2 images).
- `probe/` — raw artifacts from `scripts/onboard_probe.py` (robots.txt, sitemap.xml, sample.html = the lot page, PROBE-REPORT.md).
- robots.txt **on 2026-10-10** (`probe/robots.txt`): `User-agent: *` disallows `/admin/`, `/api/`, `/asset/` only. `Crawl-delay: 10` is declared for SemrushBot/SemrushBot-SA/PetalBot only — the probe's regex reads it as site-wide (`legal: crawl-delay=10`); the adapter paces 3 s for everyone and never touches the disallowed paths.
- Pagination grammar checked live: `/search?search=gold&page=2` → `pagination:{page:2,pageSize:25}`, different lots, same total.

## Legal record, 2026-12-30 — the site search is now disallowed

- Summary: robots.txt changed. The adapter stopped using `/search` the same day. It walks the catalogs.
  - `probe/robots_2026-12-30.txt` — `https://www.txauction.com/robots.txt`, read 2026-12-30T21:20Z, logged-out, generic User-Agent, HTTP 200.
  - `User-agent: *` now disallows `/api`, `/asset`, `/admin` and every URL with a `search`, `filter`, `sort` or `pageSize` query: `/*?search`, `/*&search`, `/*?filter`, `/*&filter`, `/*?sort`, `/*&sort`, `/*?pageSize`, `/*&pageSize`, `/*?*_search`, `/*?*_filter`, `/*?*_sort`, `/*?*_page_size`.
  - It does not disallow `/auctions`, `/auctions/<id>`, `/auctions/<id>?page=N` or `/auctions/<id>/lot/<id>`.
  - `Crawl-delay: 10` is still for SemrushBot, SemrushBot-SA and PetalBot only.
- What changed in the code: `TXAuctionAdapter.discover` is the bounded catalog walk of `deals/adapters/auctioneersoftware.py`. No code builds a `/search` URL. `tests/deals/test_txauction_adapter.py` fails on any request with a disallowed path or query.
- The User-Agent is the generic `Mozilla/5.0 (compatible; surplus-research/1.0)`. It names no person and no project.
- `search_page.html` and `search_page_seating.html` are the pages saved on 2026-10-10, when the search was allowed. They stay as parser fixtures (a live lot with no bids, a seller name). Do not fetch them again.
- **Live dry runs, 2026-12-30.**
  - 21:21Z, first try: `/auctions` 200, then **HTTP 429** on the catalog `/auctions/31671`. The run stopped. No retry then.
  - Cause: `/auctions/<id>` answers 301 to its slug URL and `requests` followed it at once. The server allows one request a second (`ratelimit-limit: 1`, reset about 1 s later). Fixed in `AuctioneerSoftwareAdapter._get` (a redirect is one more paced request) and by opening the index's own `public_url`.
  - 21:55Z, one more try with the fixed client, 34 minutes later: `/auctions` 200, `/auctions/31671-online-auction-for-city-of-austin` 200, 20 lots, nothing written. No URL with `search`, `filter`, `sort` or `pageSize`.
  - Requests to txauction.com that day: 5 (robots.txt, 2 × `/auctions`, the 429, 1 catalog).
  - The index listed 14 auctions (1 is "TEST AUCTION FOR BIDDERS", which ends in 2031 and sorts last). The walk opens the 3 that close soonest.

- **Zone (2026-12-30, adapter stress test).** `companyInfo.timezone` on the site is `US/Central` (`probe/sample.html`). The tenant's zone was `UTC` until this date: a close time WITHOUT an offset would have been read 5 or 6 hours early. It is `America/Chicago` now. Every time in the fixtures carries a `Z`, so no stored lot changes. Not checked against a live page that prints a naive time (none seen).
