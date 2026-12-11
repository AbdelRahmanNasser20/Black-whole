# Auctions International — fixtures and gate evidence (2026-12-10)

Site: https://www.auctionsinternational.com (AuctionMethod platform, US municipal surplus).

## How fetched
- `curl` and one adapter dry run. Logged-out, no cookies sent, no Authorization header, no key.
- Generic User-Agent (`Mozilla/5.0 (compatible; research-fetch/1.0)`; the adapter sends
  `Mozilla/5.0 (compatible; surplus-research/1.0)`).
- 16 requests in total on 2026-12-10 / 2026-12-11 UTC. One was not HTTP 200:
  `POST /api/past_sales` with an empty month answered **500** (the site needs a month).
- No 401, 403, 429, captcha or challenge page.

## Gate 1 — legal

**robots.txt** (`robots.txt`, GET /robots.txt): `User-agent: *` / `Disallow:` (empty = all
allowed) / `Crawl-delay: 5`. No AI-crawler rule. The adapter waits 5 s between requests.

**User Agreement** (`terms.txt`, `terms_staticpage.json` = GET /api/staticpage/terms, the body
of the "Terms of Use" page `/terms.html`). No clause names robots, scraping, monitoring or
automated access. Item 16:

> All information contained on www.auctionsinternational.com is the sole property of Auctions
> International, Inc., and protected by United States Copyright laws. No one shall copy,
> reproduce, modify, create derivative works from, distribute, or publicly display any content
> from the Site without the prior expressed written consent of Auctions International, Inc.

**Operator decision, 2026-12-10** (given to the build agent by the coordinator session):
item 16 is copyright wording, not a ban on automated access. Onboarding continues with these
limits:
- The adapter stores facts only: title, price, bid count, end time, location, category, lot URL.
- It keeps the source's own photo link. It makes no photo copies (`fetch_gallery` returns `[]`).
- It stores no description text.

The first pass of this task stopped at item 16. The build started only after that decision.

## Gate 2 — access
The public pages are an Angular shell. Logged-out pages load their data from these routes
(read from the site's own script, `js/app.rev168.js`), with no key:

| Fixture | Request | Notes |
|---|---|---|
| `getitems_page.json` | `POST /api/getitems`, form `filters[page]=1&filters[perpage]=24` | the "all items" page: 1,603 open lots |
| `getitems_ending_soonest.json` | same + `filters[allitems_sort]=gc.end_time ASC` | HTTP `Date: Fri, 11 Dec 2026 00:02:27 GMT` |
| `getitems_keyword_chair.json` | same + `filters[keyword]=chair`, `perpage=60` | 32 lots |
| `itemdata_open.json` | `POST /api/ItemData`, form `item_id=318599&auction_id=0&track_opened=0` | `Date: Fri, 11 Dec 2026 00:03:25 GMT` |
| `itemdata_closed.json` | `POST /api/ItemData`, form `item_id=318052&auction_id=0&track_opened=0` | `Date: Fri, 11 Dec 2026 00:04:25 GMT` |
| `past_sales_2026-12.json` | `POST /api/past_sales`, form `past_sales_month=2026-12&page=1&perpage=25` | "Past Prices" page |
| `timesync.json` | `GET /timesync.json` | `Date: Fri, 11 Dec 2026 00:02:58 GMT` |

Also read, not saved: `/`, `/terms.html` (empty shells), the 2.4 MB site script,
`POST /api/past_sales/month` (the month list), `GET /auction/50432/item/318599/` (the short
lot URL the registry builds: HTTP 200, the shell).

**The fixtures are trimmed (facts only).** Removed from the real answers: description text
(`description`, `item_description`, `auction_description`, `disclaimers`, `payment_happens`),
bidder ids and names (`winner`, `high_bidder`, `highbidder_username`, `buyer_number`,
`item_high_bidder_*`), the `bid_history` rows, increment tables, filter models, `items_offers`.
All other keys and values are as the site sent them.

## Gate 3 — time zone proof (US Eastern; the epoch fields are NOT UTC)
1. `timesync.json` = `1796947378.72`. The HTTP `Date` of that answer is 00:02:58 GMT =
   1796947378. So the site clock (`current_time`) is real unix time.
2. `itemdata_closed.json`: `closed: true`, `bidding_status: "Closed"`, `current_time: 1796947465`,
   but `end_time: 1796949044`. A closed lot can't end 26 minutes in the future, so `end_time`
   is not real unix time.
3. The same record has `time_offset: 3600`, `timezone: "America/New_York"`,
   `end_time_display: "Thu, Dec 10, 2026 at 06:30:44 pm  ET"`.
   `1796949044 - 3600` = 2026-12-10 23:30:44 UTC = 6:30:44 pm EST. It matches the display.
4. The site script counts down with `ends - (current_time + time_offset)`: the same rule.
5. All 80 list records in the three `getitems_*` fixtures agree:
   `end_time - time_offset` = `display_end_time` read as America/New_York.

Rule in the adapter (`parse_end`): real end = `end_time - time_offset`, and the record's own
Eastern display string must name the same instant. If the offset or the display string is
missing, or they disagree, the lot raises. A time is never assumed UTC.

Use the per-lot `end_time`. `ends` is the auction's first close; lots close 1 minute apart.
Soft close: a bid in the last minute extends the lot by 1 minute (User Agreement item 8;
`itemdata_closed.json` has `bidding_extended: "1"` and ends 44 s after `ends`).

## Price and sale
- Price = `current_bid` when `bid_count > 0`, else `starting_bid`. Missing or garbled raises.
- A closed lot's final bid stays public on `ItemData` and on Past Prices.
- "All items ... are sold 'Subject to Seller Approval'" (item 6). Past Prices carries
  `item_status`: `Pending` and `Approved` seen. Only `Approved` is a sale. The word for a
  declined bid was not seen in the sample.
- Buyer's premium is per auction (`buyer_premium`: 12.77, 10.77, 7.77 and 0 seen), kept in `raw`.
