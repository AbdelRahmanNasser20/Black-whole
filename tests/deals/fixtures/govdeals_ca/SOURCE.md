# GovDeals Canada fixtures — source

Fetched 2026-12-10, logged-out, from an Egypt IP. User-Agent = the generic browser
string the GovDeals adapter already sends. 5 s between requests. 16 requests in all;
every one answered 200 except `maestro.lqdt1.com/robots.txt` (404, the host has no
robots file). No 403, 429, captcha or challenge.

## Legal

- `robots.txt` — the copy in this folder (`https://www.govdeals.ca/robots.txt`).
  `User-agent: *`, `Crawl-delay: 5`, `Disallow: /account/`, `Disallow: /assets/`
  (allowed: `/assets/images/`, `/assets/i18n_cb/`). No AI or named crawler rule.
  Same rules as the govdeals.com record in `docs/blackwhole-28/research/R6-legal.md`.
- **The Terms text was NOT read.** The terms page (`/content/site-terms`) is an Angular
  shell; its text loads from `/assets/i18n-useragreement/…json`, a path robots.txt
  disallows. It was not fetched and must stay unfetched. The operator continued on the
  basis that the project already runs govdeals.com on the same stack under the same
  robots rules (decision 2026-12-10). A person should read the page in a browser before
  `enabled=True`.
- The adapter never touches `www.govdeals.ca` at all. It calls `maestro.lqdt1.com` only.

## What govdeals.ca is (verified, recon was half right)

- Same app, same maestro host, same anonymous `maestroApiKey` as govdeals.com. Business
  id `GD`; the site id is 5 (`GovDealsCa=5` in the bundle).
- It is **not a separate catalog**. The site shows GD lots through its own
  `/search/list` call with `facetsFilter: ['{!tag=region}region:"Americas"',
  '{!tag=countryDesc}countryDesc:"Canada"']`.
- The endpoint our GovDeals adapter uses (`POST /search/assets/advanced`) **ignores that
  filter** (list form and string form, with and without `businessId: "GD"`: same
  `x-total-count`). It already returns the Canadian lots inside the normal sweep:
  `country: "CAN"`, `currencyCode: "CAD"`. Page 1 of the firehose: 4 of 120 rows.
- So the adapter sends the unchanged GovDeals request and keeps `country == "CAN"` rows
  (not business `GI` = AllSurplus). No new key, no `Authorization`, no
  `Ocp-Apim-Subscription-Key`, no `/search/list`.
- Consequence: the live `govdeals` sweep already stores these lots as `site='govdeals'`
  with `currency_code='CAD'`.

## Files

- `search_page.json` — 19 raw `assetSearchResults` rows, untouched, from two calls to
  `POST https://maestro.lqdt1.com/search/assets/advanced` with the GovDeals adapter body:
  - `searchText: ""` (firehose page 1, sorted by close): 3 USA rows, 2 AUS rows
    (AllSurplus, AUD), 4 Ontario rows.
  - `searchText: "BC"`: 6 British Columbia rows, 3 more Ontario rows, 1 MEX row
    (AllSurplus, USD).
  - 13 Canadian rows in total, all `currencyCode: "CAD"`.
- `robots.txt` — as above.

## Currency

Every Canadian row says `currencyCode: "CAD"`. `currentBid` is in CAD. The adapter
refuses a Canadian row whose currency is missing or not CAD (`mapping.asset_to_lot`
reads a missing code as USD).

## End time

`assetAuctionEndDateUtc` (`…Z`) is what the adapter stores. The naive
`assetAuctionEndDate` is **US Eastern** for Ontario and for British Columbia rows:
`2026-12-14T19:30:00` / `07:30 PM EST` / `2026-12-15T00:30:00Z` (Sechelt, BC). So
`auction_extractors/end_dates.py::parse_end_date` ("naive GovDeals time = Eastern")
holds for .ca. Only winter (EST) rows were seen.

## Not verified

- The lot URL `https://www.govdeals.ca/en/asset/{asset}/{account}` comes from the
  bundle's route (`/asset/<assetId>/<accountId>`). The site answers 200 with the same
  shell for every path, so a plain fetch cannot confirm it.
- Detail and bidbox endpoints for a Canadian lot were not called.
