# Mac.bid fixtures — source

- Fetched 2026-12-10 (about 18:50–19:00 UTC), logged-out, plain `requests`/curl, UA `Mozilla/5.0 (BLACKWHOLE deal tracker; contact: abdel@black-whole.com)`, 3 s between requests.
- Site: www.mac.bid (Mac Discount LLC) — Next.js. Listings are client-rendered from the public JSON API `api.macdiscount.com`.
- `auction_summary.json` — `https://api.macdiscount.com/auctionsummary?pg=20&ppg=10` (10 live auctions of 563: 4 pallet auctions in El Paso / Las Vegas, 6 regular auctions in PA / OH / SC). Untouched.
- `auction_lots.json` — `https://api.macdiscount.com/auctions/104776?pg=1&ppg=25` (Boardman OH, regular auction, 25 lots, 1 closed as an instant win).
- `auction_lots_pallets.json` — `https://api.macdiscount.com/auctions/104763?pg=1&ppg=25` (Monroeville PA, pallet auction, 9 lots, 2 closed at $34 and $50).
- `live_lot.json` — `https://api.macdiscount.com/map-bid/ddb/lot/69532760` with header `Authorization: anonymous` (lot 1799R: `current_bid` "305", 81 bids, `end_time` 19:33:06Z, status LIVE). Without that header the route answers 401 `{"message":"Unauthorized"}`.
- `lot_page.html` — `https://www.mac.bid/auction/104763/lot/1799R` (open lot; `winning_bid_amount` is null while open).
- `lot_page_closed.html` — `https://www.mac.bid/auction/104763/lot/2251V` (closed lot, final $50, 24 bids).
- `locations.json` — `https://api.macdiscount.com/locations` (92 pickup locations).
- `probe/` — raw artifacts from `scripts/onboard_probe.py` (robots.txt, sitemap.xml, sample.html = the home page, PROBE-REPORT.md).

## Trimmed / redacted

- Both lot pages keep only the `__NEXT_DATA__` script, re-serialised compact.
- `locations.json` keeps `id`, `name`, `city_state`, `zip_code`, `code`, `building_id` only.
- Customer ids are removed everywhere: `winning_customer_id` → 0, the `#<customer>` tail of `winning_bid_id` → `#REDACTED`, `live_lot.json` `unique_bidders` → zeros (same length), `winning_bidder_id` → `REDACTED`. The adapter never reads or stores them.

## Facts the adapter depends on

- **Time.** Every `…Z` stamp in the list and lot-page payloads is US Eastern wall-clock, not UTC: lot 1799R shows `expected_close_date` `14:33:06.000Z` and its live record shows `end_time` `19:33:06.000Z`. El Paso pallets "close" at `15:00:00.000Z` (13:00 Mountain).
- **Price.** `winning_bid_amount` is null (sometimes a stale 0) while a lot is open. The live bid is only in the live record.
- **robots.txt.** www.mac.bid: `User-agent: * / Allow: /`, no Crawl-delay. `https://api.macdiscount.com/robots.txt` answers 403 `{"message":"Missing Authentication Token"}` — AWS API Gateway's answer for a route that does not exist, so the API host publishes no robots rules.
- **Terms** (`https://www.mac.bid/terms-of-use`, "Updated 3/12/2026"): no clause on bots, scraping or automated access. Relevant sentences: "Users shall not use the Site for fraudulent purposes or in connection with any unlawful activity." and "Except as may be expressly stated, Users are not granted any rights to, or in, patents, copyright, database rights, trade secrets, trade names, trademarks (whether registered or unregistered), or any other rights or licenses in respect of the Site or the services."
- Not used on purpose: the Typesense search hosts (`search*.mac.bid`, need the site's embedded API key), `POST /auctionfeed`, the websocket.
