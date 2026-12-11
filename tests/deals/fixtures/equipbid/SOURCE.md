# Equip-Bid fixtures — source

- Fetched 2026-12-10 (about 18:50 UTC), logged-out, plain `requests`, UA `Mozilla/5.0 (BLACKWHOLE onboarding probe; contact: abdel@black-whole.com)`, 2.5 s between requests. Every page answered 200. No challenge page.
- Site: equip-bid.com (Equip-Bid.com, Inc., Lenexa KS) — a marketplace of independent auction sellers. Next.js app router on Vercel. Data = the React flight stream (`self.__next_f.push([1,"…"])`) plus JSON-LD.
- **Trimmed**: each file keeps the `<title>`, the canonical link, every JSON-LD block, the rendered "Closes … UTC" labels (as plain `<p>` lines), and the flight stream joined into one `push`. Item rows are cut to the first N (every copy in the stream, and the JSON-LD `ItemList` to the same ids). The JS chunk path lists are replaced by `/_next/static/…`. The rendered DOM is dropped. Every field the adapter reads is untouched.
- `item_list.html` — `https://www.equip-bid.com/item` (first 12 of 45 rows; `totalRowsCount` 11075; closing soonest first).
- `item_search_chair.html` — `https://www.equip-bid.com/item?searchText=chair` (first 20 of 45 rows; total 171; states MO, KS, NE; one 0-bid lot).
- `item_closed.html` — `https://www.equip-bid.com/item/closed` (first 10 of 45 rows; `statusName: Closed`; `closesAt` has 7 fraction digits).
- `item_page.html` — `https://www.equip-bid.com/item/lot-1678882` (dining table with 6 chairs, Wichita KS, 23 bids, $37, 11 images). The site resolves any slug that ends in `-<id>`.
- `item_list_no_payload.html` — `https://www.equip-bid.com/item?searchText=chair&page=2` (answers `initialData: null` and "No items match your search"; same answer on a second try). `https://www.equip-bid.com/item?page=2` without a search works.
- `item_page_missing.html` — `https://www.equip-bid.com/item/1678882` (no slug: HTTP 200 with no `itemData`).
- `probe/` — raw artifacts from `scripts/onboard_probe.py` (robots.txt, sitemap.xml, sample.html = the home page, PROBE-REPORT.md).
- robots.txt: `User-Agent: *` — `Allow: /`; disallows `/dashboard/`, `/login`, `/register`, `/forgot-password`, `/reset-password`, `/email-confirmation-success`, `/email-confirmation-failed`, `/error/`, `/test-error`. No Crawl-delay.
- Terms (`/terms`, effective 2026-06-07): no clause on automated access, scraping, bots or data reuse. Nearest text: section 16 "You may not use Equip-Bid to break the law, defraud anyone, or interfere with the platform or other users." and section 20 "The Equip-Bid name, logo, and site content are trademarks and property of Equip-Bid.com, Inc. or its licensors."
- Time zone: `closesAt` is naive UTC. Same instant three ways on the item page: flight `2026-12-11T00:10:00`, JSON-LD `validThrough` `2026-12-11T00:10:00.000Z`, rendered "Closes Dec 11 at 12:10 AM UTC"; the page prose says "closes December 10, 2026" (Central).
- Also looked at, not saved: `/auction` (JSON-LD `ItemList` of `SaleEvent`, 45 auctions on page 1) and `/auction/<slug>-12482?tab=items` (JSON-LD `SaleEvent` + `AggregateOffer` + `PostalAddress`; no item rows in the HTML).
- Not verified: `/item` answered with `X-Nextjs-Prerender: 1`, `X-Vercel-Cache: HIT`, `Age: 94502`. Three reads in 7 minutes gave the same 45 rows with the same bids. The rows can be a cached copy and not live. Compare a list row with its item page before `enabled=True`.
- One read of plain `/item` (the first dry run) answered a null payload; the next read was good. `discover` reads a null list page one more time, then raises.
- Live requests for this onboarding: 19 (3 probe, 14 capture and checks, 2 dry runs).
