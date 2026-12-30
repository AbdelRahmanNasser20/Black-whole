# Jeff Martin Auctioneers fixtures — source

- Summary: www.jeffmartinauctioneers.com (Jeff Martin Auctioneers, Brooklyn MS; heavy equipment, trucks, golf carts) is an Auctioneer Software site, the same platform as txauction.com. Data = the inline `window.__APOLLO_STATE__ = {...}` script. The legal gate passed.
  - Fetched 2026-12-30, logged-out, User-Agent `Mozilla/5.0 (compatible; surplus-research/1.0)`, 10 s or more between requests.
  - 8 requests in this session (5 for the gate and fixtures, 3 in the live dry run). 6 answered 200, 2 answered 301 (`/auctions/1352` → its slug URL, each followed 10 s later). No 403, 429 or challenge.
  - Platform evidence: `Auction.<id>` / `AuctionLot.<id>` entities, the same robots.txt as Roller. Images are in the company's own bucket, `jeffmartininc.s3.us-east-1.amazonaws.com/jmabt/`.

## The HTTP 429 of the earlier session — cause

- An earlier session (2026-12-30) got HTTP 429 on "its second request", 3 s after `/auctions`. That request was not the second one.
  - `/auctions/1352` answers **301** to `/auctions/1352-club-car-golf-cart-auction-…`. `requests` followed the redirect at once.
  - Every answer carries `ratelimit-limit: 1`, `ratelimit-remaining: 0` and a `ratelimit-reset` about 1 s later: one request a second. The follow-up request came inside that second.
- Fix, in the client: `AuctioneerSoftwareAdapter._get` follows a redirect itself, as one more paced request. Nothing is disguised: the same User-Agent as the other adapters, no cookies, no retry on a 429.
- This tenant also waits 10 s between requests (`Tenant.min_interval`). A 429 still stops the run.

## Legal gate

- `probe/robots.txt` — `https://www.jeffmartinauctioneers.com/robots.txt`, read 2026-12-30. The `User-agent: *` block is the same, line for line, as Roller's.
  - It disallows `/api`, `/asset`, `/admin` and every URL with a `search`, `filter`, `sort` or `pageSize` query.
  - It does not disallow `/auctions`, `/auctions/<id>`, `/auctions/<id>?page=N` or `/auctions/<id>/lot/<id>`.
  - `Crawl-delay: 10` is for SemrushBot, SemrushBot-SA and PetalBot only. The adapter waits 10 s all the same.
- Terms: read by the earlier session on 2026-12-30 (PR #257): bidding rules and the SMS program only. No clause on automated access or copying. The terms were NOT read again in this session (request limit of 8 for the host), so no `terms.txt` is saved here.
- No CAPTCHA, no bot wall, no login for listings.
- **Result: pass.** The site stays `enabled=False` until the operator flips it. No photo copies (`archive=False`).
- **Operator accepted, switched on 2026-12-30** (`enabled=True`).

## Files

- Trim: as for Roller (see `../rollerauction/SOURCE.md`). Every `winning_bidder.user_display` (a masked user name such as `N****a`) is `REDACTED`. The `companyInfo` excerpt in each header is cut after the time zone (the next field is the company's billing e-mail).
- `auctions_index.html` — `/auctions` (22 live or upcoming auctions). This index has another shape than Roller's:
  - the query is `_coreAuctions(…)`, the entities are `Auction.<website_key><id>` (`Auction.jmabt1352`, `Auction.jmff958`);
  - an auction has `website_key` and `front_url` (its host), no `public_url` and no `auction_location` (the address is under `ROOT_QUERY._auctionCustomField:<key>:<id>`, dropped from the fixture);
  - 10 auctions are Jeff Martin's (`jmabt`, `www.jeffmartinauctioneers.com`); 12 belong to an affiliate, `jmff` = `www.freijeauctioneers.com`.
- `catalog_live.html` — `/auctions/1352-club-car-golf-cart-auction-begins-closing-thursday-january-7th-3-00-pm-ct` (live, 40 lots, 24 per page). 6 lots are kept: lot numbers 1 to 6. Lot 5 has no bid; the others have 1 bid at $100.
- `lot_page.html` — `/auctions/1352/lot/359510-2023-club-car-tempo-…` (lot 1, live, 1 bid, $100, 14 images).
- `probe/robots.txt`.

## What the fixtures prove

- **Time zone = US Central.**
  - Every page sets `"companyInfo":{…,"timezone":"US/Central"}`. The tenant uses `America/Chicago`; the test checks that the two give the same offset in winter and in summer.
  - The auction title states the local hour: "CLUB CAR GOLF CART AUCTION - BEGINS CLOSING THURSDAY, JANUARY 7TH @ 3:00 PM CT". `end_time` = `2027-01-07T21:00:00Z` = Thursday 3:00 PM CST.
  - Lots close 20 s apart (lot 2: `21:00:20Z`).
  - Other titles name the zone of the sale site ("… JANUARY 21ST @ 9AM ET"). The wire time has a `Z`, so the tenant zone matters only for a time WITHOUT an offset. No such time was seen.
- **Location: the lot's own, unless it is the company default.**
  - Every lot of auction 1352 has `front_lot_location` = `{city: null, state: MS}`: the company's home state, no city. The lot page adds `line_1: "***LOCATED IN KAPA'A, HAWAII***"`. The auction's `auction_location` is 4-771 Kuhio Hwy, Kapaʻa, HI 96746.
  - Rule (`Tenant.home_state = "MS"`): a lot's own location is used when it names a state, except when it is MS with no city. Then the auction's address is used. These lots get Kapaʻa, HI 96746.
  - A lot with a real location of its own was not seen; the test edits a card to check that branch.
- **The affiliate's auctions are not opened.** The walk skips an auction whose host is not the tenant's, and `_get` refuses a redirect to another host.
- **A live lot with bids** gives `winning_bid_amount` as the current price.
- **Currency.** `companyInfo.address.country.code` = `US`. The tenant is USD.

## Live dry run, 2026-12-30

- `python -m deals.cli discover --site jeffmartin --limit 20 --dry-run` → 20 lots, nothing written. 3 requests, 10 s apart: `/auctions` 200, `/auctions/1352` 301, the slug URL 200.

## Not handled / not seen

- More than 24 auctions on the index (page 2 of `_coreAuctions`): the adapter reads page 1 only on this index shape.
- Two affiliates with the same auction id on one index.
- A closed lot (final price, no sale), a lot with a reserve, a seller name.
- Page 2 of a catalog (`/auctions/1352?page=2`, which should answer 301 to `<slug>?page=2`).
- "live" and "mixed" (simulcast) auctions: only an "online" one was opened. Their lots may close at the ring, not at `end_time`.
