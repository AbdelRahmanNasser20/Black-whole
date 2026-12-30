# recorder — closing-price recorder (BLACKWHOLE-28 Phase 0)

## What it is, and why it exists

`recorder/` sweeps active furniture/seating listings from government- and
municipal-surplus auction sites — GovDeals, Public Surplus, Purple Wave,
Municibid, MiBid (Michigan), GSA Auctions, Illinois iBid, Wisconsin Surplus,
USGovBid, RestaurantEquipment.Bid, Restaurant Auction Company, Minnesota MNBid, PropertyRoom, HiBid, Utah State Surplus, and NC State Surplus — and appends every observation
as an immutable row in Supabase's `listing_snapshots` table. It then polls
each tracked lot on an adaptive cadence that tightens as the lot's close
approaches, because catching the exact closing price (the final bid, or the
last-known state before the listing vanishes) is the entire point.

**Every day without a recorder is a day of comps lost forever.** A closed
auction cannot be re-scraped after the fact — GovDeals, Public Surplus, and
GSA all simply drop a closed lot from their active feeds with no historical
API. Once a close is missed, that data point is gone, permanently, and every
future pricing/margin model built on top of `sold_comps` is that much
blinder. This is why Phase 0 is scoped as "crude, ugly, correct, ship this
week" rather than a polished multi-source pipeline: recording the comp beats
not recording it, every time.

## Schema

`listing_snapshots` (`scripts/sql/004_listing_snapshots.sql`) is
**append-only** — recorder code only ever `INSERT`s into it. No `UPDATE`, no
`DELETE`, anywhere in this package. Each row is one observation of one lot at
one point in time: `source`, `source_lot_id`, `observed_at`, `status`
(`active` | `closed` | `gone`), `current_bid`, `bid_count`, `end_date`, and
`raw` — the untouched source payload as JSONB.

`raw` is sacred: it is never reshaped, filtered, or normalized before being
stored. For a poll that finds a lot has vanished, `raw` is the probe evidence
itself: `{"recorder_probe": {"result": "not_found", "http_status": <int>,
"url": <str>}}`.

`sold_comps` is a **derived VIEW**, not a table — it is recomputed from
`listing_snapshots` on every query, never written to directly. If the
closing-price derivation logic turns out to be wrong, the fix is to `CREATE
OR REPLACE VIEW`, not to re-scrape the past (which, per the paragraph above,
is usually impossible anyway). Its `capture_method` column is `api_final`
when the latest snapshot is `status='closed'` with a non-null `current_bid`
(a real reported winning bid), else `last_snapshot` (the last state we
observed before the lot disappeared — a lower-confidence estimate of the
close). See the schema file for the exact SQL. Migration `014_sold_comps_bidbox_final.sql`
(**PENDING — not applied to prod**) adds `bidbox_final` for GovDeals finals
and drops non-sales (reserve not met, cancelled, no bid) — see "GovDeals
finals" below.

## CLI usage

```bash
# one-shot sweep of active + recently-closed lots, every source
python -m recorder.cli discover

# same, but just one source (useful for smoke-testing / rate-limit debugging)
python -m recorder.cli discover --source mibid

# re-check every tracked lot that's due for a poll right now
python -m recorder.cli poll-once

# Phase-0 done-metric: closed lots vs. how many got a post-close observation
python -m recorder.cli coverage --days 7

# the single cron entrypoint: poll-once always, the GovDeals 7-day SOA
# re-check, plus discover for any source whose newest observation is older
# than --discover-stale-hours (default 6) or nonexistent
python -m recorder.cli run --discover-stale-hours 6

# GovDeals lots that ended in the last N days and never got a bidbox final:
# read the bidbox, print a summary. Writes only with --apply.
python -m recorder.cli finals-backfill --source govdeals --since-days 8 [--limit N] [--apply]

# permanent private archive of closed GovDeals lots (detail, photos, bidbox,
# our timeline) into R2. Dry-run (no request) unless --apply.
python -m recorder.cli archive-backfill --source govdeals|allsurplus --since-days 30 [--limit N] [--lot a/b/c ...] [--apply] [--force]

# LLM analysis of archived lots, cached per lot (runs once; --force re-runs)
python -m recorder.cli archive-analyze [--limit 30] [--lot a/b/c] [--force] [--source allsurplus]

# per-source circuit breaker table; exit 1 if any source is open > 24 h
python -m recorder.cli health
```

`python -m recorder` is an equivalent shorthand for `python -m recorder.cli`
(see `recorder/__main__.py`).

**Startup guard.** Every real command checks that `listing_snapshots` exists
before touching anything else (`SELECT to_regclass('listing_snapshots')`) and
exits `3` with a clear message if the schema hasn't been applied yet, instead
of a raw stack trace. `--help` never triggers this check — argparse exits on
`-h`/`--help` before the guard runs, so `--help` never needs network or DB
access.

**Exit codes.** `0` = clean run. `1` = at least one source failed (discover
or poll) — the other sources still ran; check stderr for `RECORDER ERROR
source=<name> ...` lines. `2` = argparse usage error. `3` = schema not
applied.

## Adaptive polling cadence

Defined in `recorder/schedule.py` (pure functions, no I/O):

| Time to `end_date`                    | Poll interval |
|----------------------------------------|---------------|
| unknown, or > 24h away                 | 6 hours       |
| ≤ 24h away                             | 1 hour        |
| ≤ 1h away                              | 5 minutes     |
| already passed, no post-close observation yet | due immediately (the "confirming" poll) |

Anti-snipe: `end_date` is re-read from the source on every poll. A poll that
finds a lot still active with a *later* `end_date` than previously recorded
just appends a fresh `active` observation and keeps polling on the tightened
schedule — nothing here treats "past end_date" as terminal until a fresh
snapshot actually confirms `closed` or `gone`. A lot leaves the poll set
(`store.tracked_active()`) the moment its latest snapshot is `closed` or
`gone`.

## Per-source access notes

| Source          | Access method                                                                 | Sold-price capture |
|-----------------|--------------------------------------------------------------------------------|---------------------|
| `purple_wave`   | Official JSON search API (`www.purplewave.com/v1/search/search`), category-id filtered. `sold_sweep()` re-queries with `dateType=past`, `filters=...;sold:Yes`, and a computed `dateRanges=<year>,<year-1>` window (see CRITICAL 1 note in `purple_wave.py`'s docstring — `dateType=past` alone sweeps the oldest slice of an 18-year archive, 0 usable comps). **Pending operator sign-off:** `www.purplewave.com/robots.txt` disallows `/v1/` for crawlers — it's the site's own public frontend API (no auth, no anti-bot challenge encountered), but that disallow line hasn't been explicitly cleared with the operator; flag before scaling volume on this source. | `api_final` — sold sweep returns real winning bids |
| `municibid`     | **Redesigned site (Next.js), adapter rewritten 2026-10-09; fixtures captured 2026-10-09.** Category browse pages `GET /browse?category=<id>[&status=completed][&page=N]` (24 cards/page, `page` 0-indexed), lot data read from the RSC flight payload (`self.__next_f.push` chunks), no HTML scraping. Sweeps Furniture › Chairs + School Supplies › Desks and Chairs (kept whole) plus Furniture and Office Supplies filtered by `FURNITURE_TERMS` on the title. Detail page `/listing/{id}/{slug}` for `poll()` (bidbox `initial.status`: `Active` / `Successful` / `Unsuccessful`; not-found = HTTP 200 + `NEXT_HTTP_ERROR_FALLBACK;404` digest). **The old `/Search/Results` full-text search is gone and `robots.txt` now disallows `/search`** — the adapter never uses it. `sold_sweep()` reads the completed tab (newest close first) back to `SOLD_SWEEP_LOOKBACK_DAYS` (7) for the two seating subcategories. | `api_final` — completed cards carry the final `currentPrice`, `bidCount` and a `sold` true/false flag |
| `mibid`         | Michigan's own Knockout.js homepage embeds the entire 2,000+ auction catalog as a literal JS array; per-lot bid data confirmed via `GET /AuctionBid/GetBasicInfo?guid=`. **403s the Egypt IP** → routed through `RECORDER_PROXY_HOSTS` (see "Per-host proxy"). Furniture matches are legitimately 0 most days — a clean 0-match discover is a breaker **success**. | `api_final` — `sold_sweep()` filters the embed to `status=4` (closed) and enriches each match with `GetBasicInfo` for a trustworthy final bid + bid count |
| `gsa`           | Official `api.data.gov` GSA Auctions JSON API (`GSA_API_KEY`, falls back to the shared `DEMO_KEY`). No closed/sold feed exists — a lot simply drops off the active list. **`bid_count` is really `biddersCount`** (GSA doesn't publish a bid-count field) — it's the number of distinct bidders, not the number of bids; don't read it as a bid-count in comps analysis. | `last_snapshot` — the last observation before a lot vanishes from the active feed is the de-facto close |
| `govdeals`      | Thin import-only wrapper over `deals.adapters.govdeals.GovDealsAdapter` (the maestro JSON search API already built for the `deals/` closing-price tracker). After close, the per-lot bidbox (`fetch_bid_state`). | `bidbox_final` — see "GovDeals finals"; `last_snapshot` only when the bidbox is purged (204) |
| `allsurplus`    | Same maestro API as `govdeals` with `businessId` `GI` (`recorder/sources/allsurplus.py`, a `GovDealsSource` subclass): whole GI catalog (~1,470 live, 13 pages, ≤ `RECORDER_ALLSURPLUS_MAX_PAGES` 40) every discover. Any GI asset — even one the GovDeals sweep returns — is recorded here, never under `govdeals`; `AD` lots stay `govdeals`. **Multi-currency** (USD/EUR/GBP/ZAR/CNY/AUD/BRL): `raw.currencyCode` is the lot's currency; never aggregate finals across currencies (`sold_comps.currency`, migration `019_allsurplus_source.sql`, APPLIED to prod 2026-10-02). | `bidbox_final` — same bidbox, same rules |
| `public_surplus`| Independent plain-HTTP scrape of the server-rendered `publicsurplus.com` search + detail pages (legacy JSP, no JSON API). **Refuses/times out the Egypt IP** → routed through `RECORDER_PROXY_HOSTS` (see "Per-host proxy"). | `last_snapshot` — **closed/removed lots return HTTP 401** (a login wall), not 404 and not a distinguishable "closed" page, so `poll()` reads a 401 as `status='gone'`. Documented in detail in `recorder/sources/public_surplus.py`'s module docstring. |
| `ibid_il`       | Illinois iBid (`ibid.illinois.gov`, AssetWorks PHP, robots allows `browse.php`/`item.php`). `browse.php?id=0` (all) + `id=521` (Furniture) with cookie `ibid_il_paging_pref=200` (whole site in one page), then `item.php?id=N` per candidate. Every Furniture-category lot is kept; other lots need a `FURNITURE_TERMS` title/description match. Times are US/Central (absolute close from the detail counter). An unknown id answers **502**, which stays a fetch failure — only a 404 past `end_date` is `gone`. | `api_final` — a closed lot keeps its final bid + bid count on `item.php`; `sold_sweep()` takes browse rows reading `closed` |
| `wisconsin_surplus` / `usgovbid` / `restaurant_equipment_bid` / `restaurant_auction_company` / `obenauf` | Maxanet tenants (`bid.wisconsinsurplus.com`, `bid.usgovbid.com`, and since 2026-12-30 `bid.restaurantequipment.bid` + `bid.restaurantauctioncompany.com` + `bid.obenaufauctionsonline.com`), shared base `recorder/sources/maxanet.py`. Session cookie from `GET /Public` first (partials 302 to `/Error/NotFound` without it). Discover = site-wide item search `GetGlobalSearchResults?filter=Current&search=<term>` per `FURNITURE_TERMS` (the auction list `GetAuctions` is ~1.3 MB/page and slow, so it is not walked). `source_lot_id` = `"<AuctionId token>\|<AuctionItemId token>"` (deterministic encrypted ids the detail URL needs). All dates America/Chicago — the platform JS converts from Chicago on both tenants, USGovBid included. **USGovBid: `Crawl-delay: 30`** (`www.usgovbid.com/robots.txt`) enforced for every request to `bid.usgovbid.com` via `register_host_interval` — a discover takes ~3-4 min. **The two restaurant tenants:** no Crawl-delay (1 s floor); `restaurant_equipment_bid` shows no closed items in search (`sold_sweep()` is a clean `[]`, finals come from `poll()`); `restaurant_auction_company` runs monthly auctions, so a 0-match discover between them is clean. **Obenauf (Illinois village / park-district / school / library surplus):** no Crawl-delay (1 s floor); it leaves the item Title field empty on the card AND on the detail page (the text is the detail's description only), so the binding sets `KEEP_UNTITLED_CARDS`: an untitled card is kept on the site search's word (it came back for a `FURNITURE_TERMS` query) with no extra request (a discover = 1 landing + 1 search per term per page, same as every tenant), and `poll()` fills `raw.title` from the description. A discovered row has an empty title until its first poll; a `sold_sweep()` card that was never tracked stays untitled. A card that has a title is title-filtered on every tenant. A new tenant = one ~15-line binding file + its own search-partial fixture. **Checks since 2026-12-30 (every tenant):** a result page is held against its own count line — one card per entry of "Showing A - B of N entries"; a different card count (cut-off page, renamed card markup), no count line and no "No Data Available", cards that all fail to parse, or "N > B" with the pager input gone while more pages are wanted raises `SourceFetchFailed` (never a short or empty result). Verified on the one untrimmed capture (Obenauf, 3 of 3) and the trim notes of the December captures; **not yet seen against a full live Wisconsin page**. A 401/403/407/429 or a 200 page that is not a search partial (challenge, login) ends the sweep at once; `poll()` stops its batch on the same answers and reports `last_poll_stats` (aborted) to the breaker. Scope = `base.is_furniture_text` (singular "chair" is in; a golf cart, boat, UTV, "acres"/"real estate" lot is out; "seating"/"banquet" with no chair word is out when the text names a vehicle, a building or land). Price = the card's price element only, one strict amount; a price line that is not an amount refuses the card (logged count). A wall time that does not exist in America/Chicago reads None. | `api_final` — `poll()` reads `AuctionItemDetail` (`TotalBids`, price, close); `sold_sweep()` = `filter=Past` cards ("Final Bid", Sold label, no dates) |
| `propertyroom`  | PropertyRoom (`propertyroom.com`, police/government seized goods) — server-rendered ASP.NET pages only. **robots.txt disallows `/api/`**, so the adapter never touches the frontend's JSON endpoints; search `GET /s/<term>?page=N` (40 cards/page, fuzzy — cards re-filtered by `FURNITURE_TERMS` on the title, 0 matches is common and clean) + detail `GET /l/i/{id}` (slug segment is decorative, 302s to canonical). Cards and detail both carry UTC `Z` timestamps (`data-end`, `window.listingEndDate`) — no tz conversion. **Geo-blocks non-US IPs (HTTP 403 "Not available in your country")** → routed through `RECORDER_PROXY_HOSTS` (see "Per-host proxy"); Render's US IP stays direct. Unknown/purged id = clean 404 → `gone` past `end_date`. | `api_final`-grade via `poll()` — a closed lot keeps its final price (`.price-value`) and bid count (`Total Bid(s)`) on the detail page indefinitely (verified 2 months post-close). No public completed-listings search → `sold_sweep()` returns `[]`; a no-bid close keeps the start price with 0 bids (dropped by `sold_comps`'s `bid_count > 0` gate). |
| `hibid`         | HiBid (`hibid.com`), the largest US auction aggregator. The PWA's own public GraphQL endpoint (`POST hibid.com/graphql`, no auth, no cookies; query shapes copied from the frontend bundle). Cloudflare 403s introspection and bare `Mozilla/5.0` UAs — the full desktop-Chrome UA `polite_post` always sends passes. Discover = one `lotSearch` per `FURNITURE_TERMS` term (`status: OPEN`, `countryName: "United States"`, `TIME_LEFT` ASC = soonest close first), capped at `RECORDER_HIBID_MAX_PAGES_PER_TERM` (1) × 100 rows — HiBid is huge (1,000+ live matches per term), so each sweep tracks the soonest closes and picks up the rest as they approach. **Per-lot close = `now + lotState.timeLeftSeconds` (minute-rounded); every datetime field HiBid serves (`bidCloseDateTime` …) is naive auctioneer-local with an unknown tz and lot closes are staggered — never parse those.** `poll()` = `lot(id)` (`GetLotDetails`); an unknown id answers HTTP 200 + `accessability: EVENTITEM_NOT_FOUND` → `gone` past `end_date`. | `api_final` for polled closes — the detail keeps the real final (`priceRealized`) **and** bid count after close. `sold_sweep()` (`isArchive: true`, newest first) also carries `priceRealized`, but the archive hides bid counts (0 on nearly every row), so archive-only rows fail `sold_comps`' `bid_count > 0` gate — same known gap as `public_surplus`. |
| `mnbid`         | Minnesota MNBid JSON API `minnbidapi-prod.ecommerce.auction` (the brief's `/api/front/...` is 404; real paths are `/api/custom/front/product/search` + `singleProduct`, `/api/product/bidhistory`). **Must send `Origin: https://mnbid.mn.gov`** or every call is HTTP 200 `"Front Domain Mismatch"` — a non-`success` body is a fetch failure. Whole open catalog (~160 lots, mostly vehicles) filtered by `FURNITURE_TERMS` on title + description; 0 matches is common and clean. `date_closed` is already UTC. Bid count = `bidhistory.totalRecords` (one POST per match). | `api_final` — `sold_sweep()` = `market_status: ["sold"]` newest close first, `wprice` = winning price |
| `utah_surplus`  | Utah State Surplus (`spoaucv2.dts.utah.gov`), Web Data Corporation "Surplus Property Software" (ASP.NET MVC) — **not** the MNBid software (the `mnBidHub` page marker misled the recon). robots.txt is 404; no login, no bot wall; terms cover bidding only. `POST /Mobile/GetLotsDataJs` returns the whole open catalog in one call (a JSON string holding `{"Table": [...]}`; ~67 lots), filtered by `base.is_furniture_text` on title + category + description (singular "chair" is in; vehicles and real estate are out), lots whose `VIN` field holds a real VIN dropped ("N/A", "0", "-" are placeholders). **Some lots are only mirrored here and are bid on GovDeals** (lot page: "auctioned on a third-party auction site"; price frozen at the starting bid): discover reads `GET /Mobile/AuctionLot?id=N` for each match and skips them (the sentence in any case, or a govdeals.com link) — the `govdeals` source owns those. **Request budget: `MAX_LOT_PAGES` = 60 lot pages per discover** (61 requests, soonest close first; 13 matches at probe time). A match past the budget is NOT recorded in that sweep — it could be a mirror — and the count is logged (`RECORDER ERROR … NOT read this sweep`); the feed has no field that marks a mirror. Rows are de-duplicated by `LotID`; a row with no usable id or an unreadable price is skipped and counted; rows but no `LotID`/`LotName` key, or every match unreadable, raises `SourceFetchFailed`. Stored record = the feed row minus any key that names a person (bidder, winner, buyer, e-mail, phone; none today). `ClosingDateTime` is naive **America/Denver** (proved against `RemainingSeconds`). `poll()` = one open-feed call for every tracked lot; a failed open feed raises. | `api_final` — a lot that left the open feed is looked up in `POST /Mobile/GetSoldLotsDataJs` (last 14 days): `Price` = sold price, bid count = `GetLotBidHistoryJs` row count (the rows name bidders: only the count is kept; after the first failed answer the route is not asked again in that poll). In neither feed 24 h after close = `gone` (`last_snapshot`). `sold_sweep()` returns nothing: sold rows have no title to scope. |
| `nc_surplus`    | NC State Surplus Property (`recoup.bid.assetworks.com`, AssetWorks "Bid" on Oracle APEX app 2501) — the table had no row for it until 2026-12-30; full recon in `recorder/sources/nc_surplus.py`. robots.txt is 404; 2 s between requests by choice. Discover = the landing page + the APEX Cards region fetch (form POST, session + salt from the landing page), the whole catalog; scope = the site's FURNITURE category plus `base.is_furniture_text` on the card title. **Lots are counted by distinct `AUCTION_ID`:** a page with no new id (a server that serves the same page again) or fewer distinct lots than `totalRows` raises `SourceFetchFailed`. A card with no usable id (ASCII digits, checked before it goes into the `f?p=` link), a title that is not text or a price cell that is not one strict amount is skipped and counted; every furniture card unreadable raises. **Privacy:** the lot page carries the leading bidder's display name and id and a staff e-mail and user id (`P4001_CURRENT_BIDDER`, `_CURRENT_BIDDER_ID`, `_CREATOR`, `_CREATOR_ID`); `raw.item` keeps the `ITEM_KEEP` allow-list only (lot facts), never those. **Time zone: the site says "Eastern Standard Time" and the adapter reads `America/New_York` (DST-aware), proven on December pages only — re-verify the zone after 2027-03-14** (compare a card's `END_DATE` with the lot page countdown once DST is on; a wall time that does not exist in that zone reads None and is the first sign of a fixed-EST server). | `api_final` — `poll()` reads the lot page (`P4001_*` items): current/final bid, end date (the close can extend), `IS_EXPIRED_BIT`; no bid count anywhere (`0` when the page shows no bid, else None). The "Error processing condition." page past `end_date` = `gone`. A 401/403/407/429 or a 200 page that is not this APEX app ends the batch at once (`last_poll_stats` aborted). No public closed list: `sold_sweep()` is `[]`. |

Public feed (2026-12-30, `automation/web/deals_sources.py` `SOURCES`): `utah_surplus`, `nc_surplus` and `restaurant_equipment_bid` are published; `hibid`, `wisconsin_surplus`, `mnbid`, `ibid_il` were already. `nc_surplus` is shown with no photo (nc.gov Terms of Use: no use of the State's images; operator accepted the source 2026-12-30). `restaurant_auction_company` and `obenauf` record no city or state, so the public normaliser would drop every row: not published. `usgovbid` (HTTP 403 to us) and `propertyroom` (no location) are not published.

## GovDeals finals (bidbox)

**Problem.** The search sweep only sees live lots, so every GovDeals close
used to be `last_snapshot` — the last bid seen before the lot vanished.
Soft close adds ~3 min per late bid, so that missed the finish: an audit
found 10 of 15 lots 15-73 % low (5282/3780/2: recorded $460, sold $1,725).

**Fix.** GovDeals' per-lot bidbox
(`GET /bids/bidbox/GD/{asset}/{account}/{auction}`) keeps answering after
close with the final `currentBid`, `bidCount`, the extended
`assetAuctionEndDateUTC` and a closed `assetStatusCd`. `poll()` sends every
tracked lot whose stored `end_date` has passed to the bidbox (≤1 request/s)
before anything else:

| Bidbox says | Recorded |
|---|---|
| `STA`, clock in the future (extended) | `active` row with the new end time + bid; keeps polling |
| `STA`, clock passed < 15 min (`deals.tracking.CLOSE_GRACE`) | nothing — read again next run |
| any other code, or `STA` past the grace | `closed` row, `current_bid`/`bid_count`/`end_date` from the bidbox |
| 204 (purged) | old path: `fetch_detail` corroboration → `gone` (`last_snapshot`), logged `RECORDER INFO` |
| network / HTTP error / no `currentBid` | nothing — retry next run |

Outcome (names match `deals.tracking.close_outcome` in PR #105):
`RNM`/`CNB` → `reserve_not_met`, `CAN` → `cancelled`, 0 bids → `no_bid`,
`SOA`/`SOL` → `sold`, anything else (`CLO`, `HFR`, stuck `STA`) → `unknown`
with the raw code kept. Codes seen live 2026-09-28: STA, SOA, RNM, CNB.

**Where it's stored — no new column.** `raw` is
`{"recorder_capture": {"method", "status_code", "outcome", "http_status",
"url", ...}, "bidbox": <untouched payload>}`. `method` is `bidbox_final`,
`bidbox_recheck`, or `bidbox_live` (the extended case). The current
`sold_comps` view already reads these closed rows as `api_final`; PENDING
migration `014_sold_comps_bidbox_final.sql` labels them `bidbox_final`,
appends `outcome`/`status_code`, and drops non-sales.

**7-day re-check.** `run` re-reads the bidbox once for each `SOA` final
whose row is ≥7 days old (≤20 per run), to catch payment default / relist.
It always writes one `bidbox_recheck` row (`changed: true|false`; on a 204
it carries the prior numbers with `result: purged`) — that row is also the
"done" marker, so each lot is re-checked exactly once. Re-check rows skip
change-gating on purpose.

**Backfill.** `finals-backfill` finds GovDeals lots whose last known clock
fell in `--since-days`, whose latest row is `closed`/`gone`, and that have no
bidbox row; it reads each bidbox and prints: checked, with final, purged,
outcomes, and a sample of last_snapshot vs bidbox final. Dry-run by default;
`--apply` writes the terminal rows (through `filter_changed`).

**DB backoff.** The finals/re-check reads back off when the Supabase session
pooler is full (`max clients reached`) instead of failing
(`store._read_with_backoff`).

## GovDeals scope — "track everything" (2026-09-29)

`RECORDER_GOVDEALS_SCOPE=all` (the default) makes `discover` sweep the whole
site: one unfiltered search sorted by close time, paged until it runs dry
(≤ `RECORDER_GOVDEALS_ALL_MAX_PAGES`, 300). `furniture` is the old chairs
cluster + `FURNITURE_TERMS`.

Measured 2026-09-29: **27,578 live lots = 230 pages ≈ 4 min at 1 req/s, ~76 MB
of JSON.** Whole-site closes run ~4,200/day (deal_lots, Jul–Aug: ~29k/week).

Per-run requests, and how a 5-minute run stays bounded:

| Step | Requests | Bound |
|---|---|---|
| discover (only when stale, ≥12 h on Render) | ~231 search pages | `ALL_MAX_PAGES`; ≤1 req/s |
| poll: past-end lots → bidbox | ≤120 | `RECORDER_GOVDEALS_BIDBOX_MAX_PER_RUN`, **just-closed first**; the rest wait a run |
| poll: upcoming lots → search refetch | usually 1–5 pages | only lots closing inside `RECORDER_GOVDEALS_REFETCH_HORIZON_HOURS` (24); ≤ `RECORDER_GOVDEALS_REFETCH_MAX_PAGES` (40) |
| 7-day SOA re-check | ≤20 | unchanged |
| lot archive | ≤15 lots × (≤1 bidbox + 1 detail + ≤6 photos) | `RECORDER_ARCHIVE_MAX_PER_RUN`, `RECORDER_ARCHIVE_TIME_BUDGET_S` (90 s) |

Every maestro call (search, bidbox, detail) shares one ≤1 req/s throttle
(`PoliteGovDealsAdapter` — `deals/` stays import-only; the subclass throttles
the inherited `discover`/`refetch`). A run that overruns just makes the next
cron tick a no-op (advisory lock).

**DB guard — read before enabling on a cron.** Every new lot is stored with its
~2.7 KB search `raw`; whole site means ~125k new lots a month → hundreds of MB
a month into `listing_snapshots`, against Supabase's 500 MB read-only ceiling.
`discover` refuses `all` while `pg_database_size` is over
`RECORDER_DB_MAX_MB_FOR_SCOPE_ALL` (450) and sweeps furniture instead, loudly.
It was 595 MB on 2026-09-29, so the switch is inert until space is reclaimed
and `listing_snapshots.raw` gets an archival path (like `deals/raw_archive.py`).

## Lot archive (the moat)

At close the recorder keeps the whole listing — maestro detail (116 keys incl.
the description), gallery, bidbox final, our snapshot/bid timeline — as one
gzip JSON document in R2 at `archive/lots/govdeals/{asset}_{account}_{auction}.json.gz`,
plus up to `LOT_ARCHIVE_PHOTOS` (6) photos resized to ≤1024 px JPEG q75 at
`archive/lots/govdeals/{slug}/{i}.jpg`. Private: never disguised, never public —
the admin page streams it behind the session cookie.

- `run` archives a bounded batch every tick (lots closed ≥1 h ago, newest
  first). Idempotent (document = done marker), read-back verified, R2 unset is a
  hard error for `archive-backfill --apply` and a `RECORDER NOTE` in `run`.
- Non-sales (reserve not met, no bid, cancelled) lose their detail at close
  (204), so they are archived `partial` at once from the bidbox + our snapshots,
  with the sweep's cover photo when the CDN still has it.
- Admin: tab `13 Archive` and `/admin/archive/govdeals/{a}/{b}/{c}` — the page
  rebuilt from the archive, with the LLM analyzer panel (cached, re-run button).
- Sample 2026-09-29: 30 lots, ~436 KB/lot → whole site ≈ 54 GB/month,
  ≈ $9.65/month after a year on R2. Detail + costs:
  `docs/claude-reference/lot-archive.md`.
- Index table `scripts/sql/015_lot_archive_index.sql` is **PENDING**; until it
  is applied the list reads `_meta/` sidecars from R2.

## Source health (circuit breaker, 2026-10-02)

**Problem.** A dead source cost every run: ~46k Public Surplus 30 s connect
timeouts, ~74k "unrecognized page shape", 5.9k Municibid 403s; `discover`
for public_surplus/municibid/mibid re-fired on every 5-minute run because an
aborted discover inserts nothing, so the source never looked fresh. One PS
poll batch could burn ~1 h → the run overran → the advisory lock turned the
next ticks into no-ops → GovDeals closes were missed.

**Fix** (`recorder/health.py`, pure): one breaker per source.
`closed → open` after `RECORDER_BREAKER_FAILURES` (3) failed attempts;
`open → half_open` (one probe) at `next_attempt_at`; success closes it.
Backoff once open = min(`RECORDER_BREAKER_BASE_MIN` (10) min × 2^k,
`RECORDER_BREAKER_MAX_H` (24) h).

| Counts as | |
|---|---|
| failed attempt | discover raised — `SourceFetchFailed` (the adapter could not fetch: network, 403/429, proxy down, page-shape drift) or any other exception; a poll batch that raised, was aborted by its `PollBudget`, or had ≥ 80 % of ≥ 3 lots fail (the `BLOCK_SUSPECT_*` thresholds) |
| success | discover returned — observations **or a clean `[]`** (fetched fine, matched 0 lots: mibid's furniture filter is empty most days; before 2026-10-09 that counted as a failure and kept the breaker open); a poll batch that inserted ≥ 1 row or had no failed lot |
| neither | a few lots failed, nothing new — no change |

**Adapter contract (2026-10-09):** `discover()` raises `recorder.sources.base.SourceFetchFailed`
when its fetch failed and returns `[]` only when the fetch worked and nothing
matched. The existing `RECORDER ERROR` / `WARNING` log lines are unchanged;
`sold_sweep()` and `poll()` still return `[]` on failure (poll health comes
from `PollBudget`). Pass `url=` to `SourceFetchFailed` so the host's last
transport error is appended to the breaker's `last_error` — except `gsa`,
whose error text can carry the api_key.

- `run` loads the breaker once, skips open sources (`poll source=X skipped:
  circuit open until …`, `discover source=X skipped: …`), records every
  outcome and saves once. Ends with `run: elapsed=…s`.
- Discover staleness = last clean *discover* (`last_discover_at`, migration
  020) only — a quiet source does not re-discover every run, and poll /
  `bidbox_recheck` rows never hold discover off (they did from 10-29 when the
  newer of the two counted). Only when `last_discover_at` is unknown (020
  missing, no health row) does the newest non-bidbox row
  (`raw->'recorder_capture' IS NULL`) stand in.
- `RECORDER_RUN_BUDGET_S` (default 0 = off): once a run has spent this long,
  remaining stale discovers wait for the next run (polls/closes come first).
- Public Surplus discover stops after the first term whose connection fails
  (host down = one 10 s timeout, not six).
- **"≤ 2 discovers per hour" for a dead source:** keep
  `RECORDER_BREAKER_FAILURES=3`; set `RECORDER_BREAKER_BASE_MIN=30`. A
  discover-only source (municibid, mibid) then opens after its 3rd failed
  run and probes at +30 / +60 / +120 min. With the default 10 the first hour
  still sees ~5–6 attempts.
- `poll-once` abandons lots whose `end_date` is more than
  `RECORDER_POLL_ABANDON_DAYS` (14) days past (no row written; reported
  `abandoned=n`).
- `PollBudget` (`sources/base.py`): a per-lot poller (public_surplus,
  municibid, mibid) stops its batch after
  `RECORDER_POLL_MAX_CONSECUTIVE_FAILURES` (10) failures in a row.
- HTTP: `polite_get/post` timeout is `(10, 30)` (connect, read). A 429 is
  returned at once, and the host then fails fast (`RateLimited`, no request)
  until `Retry-After` (default 60 s) has passed.
- Telegram `health` topic pings on closed → open and on recovery (→ closed)
  only — a failed half-open probe is the same outage, no ping. Best-effort,
  never raises. `RECORDER_HEALTH_TELEGRAM=0` silences it.
- `python -m recorder health` prints state / consecutive_failures /
  last_success_at / next_attempt_at / last_error; **exit 1** if a source has
  been open with no success for > 24 h.
- State table `recorder_source_health` = `scripts/sql/018_recorder_source_health.sql`
  + `020_recorder_source_health_discover.sql` (`last_discover_at`) — both
  **APPLIED to prod 2026-10-02**. The code reads/writes `last_discover_at`
  only when the column exists. A database without 018: in-memory per run + a
  `RECORDER NOTE`; `RECORDER_HEALTH_FILE=/path.json` keeps it across runs on
  one machine (laptop/dev only — Render disks are ephemeral).
- **Restart the web and recorder processes after a deploy** — column-presence
  checks are cached for the process lifetime.

## Scraper canary (GitHub Actions, self-healing)

`python -m recorder.canary --out canary-out [--source NAME]` asks two
questions, with no DB and nothing stored.

**1. Does each site still parse?** It runs every source's real `discover()`
once and sorts the source into `ok`, `blocked` (the site refused us:
401/403/429/5xx, timeout, proxy down) or `broken` (the site answered but the
parser got nothing usable: shape drift, moved URL, parser crash, malformed
lots, or 0 lots from a source in `EXPECT_LOTS`). The HTTP responses of every
non-ok source are saved as evidence.

Rules that keep the verdict honest (tests: `tests/stress/test_canary_stress.py`):

- The wire decides, not the exception type. A 200 challenge page
  (`is_challenge`) is `blocked`, whatever the adapter raised. A clean `[]`
  while half or more of the requests were refused is `blocked`, never `ok`.
- A page that answers 200 and announces lots that the parser no longer reads
  is `broken` (`unread_pages`: the Maxanet tenants, "Showing 1 - 44 of 44
  entries" with 0 cards read).
- A recorder source stops at 100 requests (`RECORDER_MAX_REQUESTS`). A source
  that reaches the stop is `blocked`: the check did not finish.
- One source that crashes, calls `sys.exit()` or cannot be built is one
  `broken` row. The other sources still run and `report.json` is written. A
  Ctrl-C writes the report for the sources read so far and exits 130.
- Every text that leaves goes through `canary.clean()`: credentials out (URL
  userinfo such as `socks5h://user:pass@host`, parameters named
  key/token/secret/password/sig/auth/session, `Authorization` and `Cookie`
  values), one line, 500 characters, no live `@mention`.

- Recorder sources: every name in `recorder.cli.SOURCE_NAMES`, the full
  furniture sweep, keys as they are (`usgovbid`).
- `deals/` sites: every `enabled=True` site in `deals/sites.py` that the
  recorder does not already check under the same name (so not `govdeals`),
  read from the registry at run time. Key = `deals-<site>` (`deals-kbid`); a
  hyphen because the key is also an artifact folder and a branch name.
  The read is small: `discover(**discover_kw, max_pages=1)` at the adapter's
  own pace, stop after 5 lots (`DEALS_LOTS`), and a hard stop at 6 requests
  (`DEALS_MAX_REQUESTS`, `--max-requests`). Normal cost per run: Equip-Bid 1,
  Auctions International 1, K-BID 2, MachineryMax 2, TXAuction 2 to 6 (1
  auction index + 1 page per search term until it has 5 lots), Mac.bid 6
  (3 list reads + 1 request per lot price, so 3 lots). A lot is well-formed
  when it passes `tests/deals/adapter_contract.py::check_lots`. 0 lots =
  `broken` (the adapters skip a lot with a garbled price; the skip messages
  are the reason). The adapter's own stop (`RuntimeError` on 403/429/challenge)
  = `blocked`.

**2. Do WE still read each site?** The live check runs from a GitHub runner,
so it stays green when our own job dies (2026-12: Public Surplus, MiBid and
PropertyRoom were not recorded for 13 days behind a dead proxy). The canary
reads the public `GET /platform/api/sites` (base URL = env / repository
variable `CANARY_STATUS_BASE_URL`, default `https://surpluslens.com`; no
secret). A site that is `paused` there (not read within 24 h, or 36 h for a
daily deals site: `platform_api.live_window`) is `stale`. `planned` is
ignored. A source that also fails the live check is `blocked+stale` /
`broken+stale`. If the feed does not answer or is not the expected list, that
is ONE row, `site-status-feed` = `blocked` ("could not read the site status
feed"), and no source is marked stale or un-stale in that run. Sites that are
not on the feed (TXAuction, and the recorder sources the feed lists as
`planned`) have no staleness check.

For a `stale` source look at: `python -m recorder health`,
`~/.blackwhole/logs/recorder.log`, `RECORDER_PROXY_URL` /
`RECORDER_PROXY_HOSTS`, and for a `deals-<site>` source the daily discovery
job (`scripts/run_discovery.sh`).

`.github/workflows/scraper-canary.yml` runs it every 6 h. One open issue per
failing source (`[scraper-canary] <source>`, label `canary:<state>`) is the
only state (`scripts/canary_triage.sh`, tested with a stub `gh` in
`tests/recorder/test_canary_triage.py`): a source alerts once, and its issue
closes itself when the source is `ok` again. If the canary wrote no report
(crash, timeout, failed install), triage opens ONE issue
`[scraper-canary] canary did not run` and alerts once.

A source that just became `broken` (or `broken+stale`) gets one headless
Claude Code run that fixes the adapter from the captured responses, and the
workflow opens a **draft** PR on `canary-fix/<source>-<run>`. `blocked` and
`stale` never start the agent: there is no parser to fix. Nothing merges or
deploys from the workflow.

### The fix agent is untrusted (4 jobs)

The agent reads scraped pages. Assume a page can steer it fully. So the
workflow is split by trust, and the agent's work crosses from job to job as a
patch file (data), never as a work tree.

| Job | Secrets it can read | Token permissions | Code it runs |
|---|---|---|---|
| `canary` | `GSA_API_KEY`, `TELEGRAM_*` | contents: read, issues: write | The base commit only. |
| `heal` | `CLAUDE_CODE_OAUTH_TOKEN` (agent step only) | contents: read | The agent with file tools only (no shell, no web tool). Then the patch is built. |
| `verify` | none | contents: read | The patched adapter and its tests. |
| `publish` | `TELEGRAM_*` (send step only) | contents: write, pull-requests: write, issues: write | `git` and `gh` only, on a fresh checkout. No python or pytest from the patch. |

- **Which files a fix may touch** comes from the registry, in the `canary`
  job (`scripts/canary_patch_check.py targets`): the module(s) that define the
  source's class (`deals-rollerauction` → `deals/adapters/auctioneersoftware.py`;
  `deals-bidrl` → `bidrl.py` + `auctionmethod.py`; `obenauf` → `obenauf.py` +
  `maxanet.py`), its test file and its fixture folder. Never a shared base
  module, `recorder/canary.py` or `tests/deals/adapter_contract.py`.
- **The agent** (`.github/scraper-canary-prompt.md`) has Read, Glob, Grep, Edit
  and Write. It can write only those paths. It cannot run a test: the tests
  run after it, in `verify`.
- **The hand-off** is `fix.patch` (`canary_patch_check.py build`: a new git
  directory, so no config, hook or filter of the agent's tree is read).
- **`verify` and `publish`** each start from a fresh checkout and run
  `canary_patch_check.py check`: the patch goes to the git index, the index is
  compared with `HEAD`, and one path outside the set (or a symlink, a mode
  change, a delete, code or configuration in the fixture folder) refuses the
  WHOLE patch. `publish` then comments on the issue and fails.
- **The test and live-check lines in the PR are a hint, not proof.** They come
  from the job that ran the patched code. The canary code is the base
  commit's, but the patched adapter runs in the same process. Read the diff.
  `gsa` is not rechecked live: it needs a key and `verify` gets none.

Tests: `tests/recorder/test_canary_patch.py`, `tests/stress/test_canary_stress.py`.

**Pins.** Every action is pinned to a commit, with the tag in a comment. To
bump one: `gh api repos/actions/checkout/git/ref/tags/v4 --jq .object.sha`
(if `.object.type` is `tag`, resolve it once more with
`gh api repos/actions/checkout/git/tags/<sha> --jq .object.sha`), then put the
new SHA in every `uses:` line of that action. The Claude Code CLI is pinned to
an exact version, because that program receives the model token: read the new
version with `npm view @anthropic-ai/claude-code version`, read its changelog
for changes to `--tools`, `--allowedTools`, `--permission-mode dontAsk` and
the `blockReadsOutsideWorkingDirectories` setting, then change the one
`npm install -g --silent @anthropic-ai/claude-code@<version>` line.
`tests/recorder/test_canary_patch.py` fails on an unpinned action or CLI.

Secrets: `CLAUDE_CODE_OAUTH_TOKEN` (`claude setup-token`); optional
`TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` / `TELEGRAM_TOPIC_HEALTH`,
`GSA_API_KEY`. Re-run the agent for an already-reported source: Actions →
scraper-canary → Run workflow → `force_heal`.

## Per-host proxy (Egypt-blocked sources, 2026-10-09)

**Problem.** From the operator's Egypt IP, `publicsurplus.com` refuses or
times out every connection and `mibid.michigan.gov` answers HTTP 403 — in the
same minute GovDeals works fine. Both breakers sat open from 2026-10-02 with
15 straight failures; mibid's was doubly stuck because its 0-match discover
counted as a failure (fixed above).

**Fix** (`recorder/sources/base.py`): `polite_get`/`polite_post` route only
the listed hosts through the Pi's residential US SOCKS5 tunnel.

| Env | Default (set by `scripts/recorder_local.sh` when neither the environment nor `.env` defines it) | Meaning |
|---|---|---|
| `RECORDER_PROXY_URL` | `socks5h://127.0.0.1:1081` | the tunnel (`proxy on` / `proxy doctor` on the Mac; `socks5h` = DNS through the proxy) |
| `RECORDER_PROXY_HOSTS` | `publicsurplus.com,mibid.michigan.gov,propertyroom.com` | comma list, hostname suffix match (`www.publicsurplus.com` matches; `notpublicsurplus.com` does not) |

- Every other host (GovDeals/AllSurplus maestro, GSA, Purple Wave, Municibid)
  stays direct — `proxies=` is only passed for a listed host.
- **A listed host is never fetched direct.** Proxy socket closed, URL unset
  or malformed → `ProxyUnavailable` (a `ConnectionError`) *before* any network
  call, with a message naming the proxy and the host; the adapter prints its
  usual `RECORDER ERROR`, `discover()` raises `SourceFetchFailed`, and the
  breaker opens with `last_error = "... recorder proxy socks5h://127.0.0.1:1081
  is not listening ..."`. Public Surplus's sweep stops after the first term
  (`host_down`), so a dead proxy costs one probe, not six.
- Unset both variables = everything direct (Render, where the IP is US).
- Needs `requests[socks]` (PySocks) — in `pyproject.toml`; `.venv` of the
  main checkout has it.
- Not verified live yet: the tunnel was down (port 1081 closed) when this
  shipped, so the Public Surplus fixtures (`tests/recorder/fixtures/public_surplus/`)
  are the 2026-07 capture. First run with the tunnel up: check the log for
  `[public_surplus] WARNING: ... 0 active listings` (page-shape drift) vs a
  real card count.

## Coverage metric (the Phase-0 done-measure)

`coverage --days N` (default 7) reports, per source, how many lots whose
latest-known `end_date` fell within the last N days got **any** observation
recorded with `observed_at > end_date` ("covered") vs. not ("missed"), plus
a percentage and an `_all` roll-up row. This is the number that matters:
**Phase 0 is done when coverage stays above 90% for 7 consecutive days.**
Below that, the recorder is silently losing comps exactly like not having
one at all — the whole point was never missing a close.

`coverage` also prints a `listing_snapshots table size: <pretty>` line
(`pg_total_relation_size` via `pg_size_pretty`) after the table — see
"Storage" below.

**`sold_comps`'s `bid_count > 0` gate** (the view's last `WHERE` clause)
deliberately excludes closed/gone lots whose `bid_count` came back honestly
`NULL` rather than `0` — a lot the recorder never got a priced observation
for isn't a "no-bid close," it's a gap in *our* coverage. Two known sources
of that gap today: residual `municibid` lots from before the 2026-10-09
adapter rewrite (the old search markup had no per-lot bid count past page 0;
the new browse cards always carry one), and
`public_surplus` lots that closed before the recorder's first poll caught
them (no `sold_sweep()` on that source — see the per-source table above).
Those lots are missing from `sold_comps` on purpose, not a bug — don't
"fix" the gate to include them without a real price.

## Deploy notes

**Render (target).** `render.yaml` adds a `recorder-run` cron service
(`*/5 * * * *`, `./scripts/recorder_cron.sh run --discover-stale-hours 12`,
same `blackwhole-secrets` env group and plan tier as the four `deals-*` cron
blocks). The 5-minute cadence exists specifically to catch closes inside
the schedule's 5-minute "hot" window — drop it to `*/10 * * * *` if Render
cron cost becomes a concern; coverage will degrade gracefully, not
catastrophically, since the confirming poll still fires on the next tick
regardless of cadence. `scripts/recorder_cron.sh` mirrors
`scripts/deals_cron.sh` line for line (committed script, `cd` to repo root,
`exec python -m recorder.cli "$@"`) — that pattern exists because an inline
`sh -c "... && ..."` form silently quote-mangled and exited 127 the first
time this project tried it.

**Storage.** The size line showed it was needed, so change-gating landed
2026-08-28. `discover()` has no memory of what it has already seen, so every
stale-refresh used to re-INSERT a fresh row for every active lot even when
nothing about it had moved — **31,383 of 47,115 rows were strictly interior to
a run of identical `(status, current_bid, bid_count, end_date)`**, two thirds
of a 112 MB table. `store.filter_changed()` now drops those before the insert;
`store.is_changed()` holds the rules and is pure, so it is tested without a
database (`tests/recorder/test_change_gating.py`).

One rule is worth knowing before you touch it: an observation later than the
lot's `end_date` is kept **even when every field is identical**, because
`coverage()` decides a close was *caught* by finding a snapshot past
`end_date`. Gate that away and a caught close is misreported as missed — the
one thing this recorder exists to get right. Anti-snipe extensions also keep
landing, because `end_date` is itself a gated field.

The historical duplicates were removed by `scripts/compact_listing_snapshots.py`
(backed up to R2 first, `sold_comps` checksummed before and after).
`--discover-stale-hours 12` remains the Render cron's value but is no longer
load-bearing as a stopgap. `poll()`'s inserts were never the problem — they
only fire for lots due per `schedule.is_due`, which is already sparse.

**Interim launchd (laptop, today).** Until the Render cron is deployed,
`scripts/recorder_local.sh` + `scripts/launchd/com.blackwhole.recorder.plist`
run the same `recorder.cli run` command locally every 300s. The plist is
**not installed by this commit** — install it by hand once the recorder has
been smoke-tested:

```bash
mkdir -p ~/.blackwhole/logs
cp scripts/launchd/com.blackwhole.recorder.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.blackwhole.recorder.plist
```

`recorder_local.sh` hardcodes the **main checkout's** venv Python
(`/Users/abdelnasser/Projects/blackwhole/listing_automation/.venv/bin/python`)
because launchd has no shell profile / venv activation, and this file may
currently live inside a worktree that has no venv of its own. Retire this
plist (`launchctl unload` + delete) once `recorder-run` is confirmed healthy
on Render.

**GSA_API_KEY.** The `gsa` adapter works out of the box against the shared
public `DEMO_KEY` (rate-limited, printed as a warning on every use), but for
production cadence sign up for a free key at
[api.data.gov/signup](https://api.data.gov/signup/) and set `GSA_API_KEY` in
`.env` (local) / the `blackwhole-secrets` env group (Render). Free tier is
5,000 calls/day, 5 calls/5s.
