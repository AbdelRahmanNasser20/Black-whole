# MachineryMax fixtures — source

- Summary: machinerymax.com is an AuctionWorx (RainWorx) site, ASP.NET, behind Cloudflare. All pages are server-rendered HTML. The legal gate passed by an operator decision, with a "facts only" limit.
  - Fetched 2026-12-10, logged-out, generic browser User-Agent, 3 s or more between requests. 16 page requests to machinerymax.com (11 for the gate and fixtures, 5 in the live dry run), all 200. Two of them answered a redirect first: `www.` → apex host (301), `/Listing/Details/84837407` → `/Event/LotDetails/84837406` (302). No 403, 429 or challenge.

## Legal gate

- `probe/robots.txt` — `https://machinerymax.com/robots.txt`. `user-agent: *` only. It disallows `/Account/`, `/RealTime/`, `/signalr/`, `/Listing/History`, `/Listing/Action`, `/Listing/AddWatch`. It does not disallow `/Events`, `/Event/Details/`, `/Event/LotDetails/`, `/Listing/Details/` or `/Browse`. No Crawl-delay. No AI crawler is named. robots.txt passes.
- `terms.txt` — `https://machinerymax.com/Home/Terms` ("User Agreement", effective January 1, 2024), main text only, tags removed.
  - §7 USER RESPONSIBILITIES: "you agree that you will not do any of the following: … Copy, reproduce, modify, create derivative works from, distribute, or publicly display any content (except for your information) from any MachineryMax INC Website without the prior express written permission of the Company"
  - §13: "the modification, distribution or republication of such material without the prior written permission from the Company, is strictly prohibited."
  - Page footer: "No part of this web page may be reproduced in any way without the prior written permission of MachineryMax.com."
  - The Terms have no clause on robots, scraping, automated access or monitoring.
- **First result: STOP** (the gate lists "copying").
- **Operator decision, 2026-12-10, relayed by the coordinating agent:** §7 and §13 are copyright wording, not a ban on automated access. Continue onboarding. Gate 1 passed on that basis.
  - Limit from the same decision: the adapter stores **facts only** (title, price, bid count, end time, location, category, lot URL) and the source's own photo LINK. No description text. No photo copies.
  - The adapter obeys it: `Lot.description` is always `""`, `raw` holds ids and facts only, `hero_image_url` is the site's own link.

## Files

- Trim, all pages: every `<script>`, `<style>`, `<svg>`, `<select>`, HTML comment, `<header>`, `<nav>`, `<footer>` and the category side list is removed. The one script line `var timeZoneLabel = 'PT';` is kept. `og:description` and `keywords` meta tags are removed, each event summary is replaced by `TRIMMED`, and each masked "High Bidder" name is replaced by `REDACTED`. On the two event pages the block from "Managed by" to the first lot card (staff contact, inspection, payment and removal text) is removed. Blank lines are removed. Each file starts with a comment that names its fetch URL.
- `events_current.html` — `/Events?ViewFilter=Current` (10 events per page; the first 3 are kept).
- `events_closed.html` — `/Events?ViewFilter=Closed` (329 pages; the first 3 events are kept).
- `event_live.html` — `/Event/Details/84837379/…Portland-OR` (14 lots, "15% Buyer's Premium"; the first 5 cards are kept).
- `event_closed.html` — `/Event/Details/84400529/…Yelm-WA` (closed 2026-12-10, 9 lots, all "Sold" with the final price).
- `lot_live.html` — `/Listing/Details/84837407` → 302 → `/Event/LotDetails/84837406` (live, 1 bid, $250.00, "No Reserve", 17 photos). Cut before the event block, so no description is in the file.
- `lot_closed.html` — `/Event/LotDetails/84516020/…` (ended, "Winning Bid : $4,300.00 USD", "Sold", 45 bids). Same cut.
- `home_cards.html` — two cards of the home page marquee and the two time-zone script lines. Nothing else of the home page.

## What the fixtures prove

- **Time zone = US Pacific.** Lot times are naive site time (`data-action-time="12/11/2026 09:00:00"`). Each page sets `timeZoneLabel = 'PT'` and the site script uses `timeZone: 'America/Los_Angeles'`. `home_cards.html` states the same instant in UTC (`data-time="12/11/2026 5:00:00 PM"`): 8 hours later, which is PST in December. The adapter raises if a page's label is not `PT`.
- **Closed prices are public.** A closed event keeps its cards (price, bid count, "Sold", real end time). A closed lot page shows "Winning Bid".
- **Soft close.** Yelm lot 003: scheduled 10:00:00 PT, ended 10:20:31 PT. The closed lot page states only the scheduled time.
- **Buyer's premium** is stated on the event page ("A 15% Buyer's Premium will be applied to the final price."). On the lot page the same line is inside an HTML comment, so the adapter does not read it there.
- **Two ids.** A lot has a lot id (public URL) and a listing id (`data-listingid`). `native_id` = the lot id.

## Not seen (no fixture)

- A closed lot with no sale (unsold, or reserve not met).
- A lot with a reserve.
- A lot in Canada or with another currency. The currency is read from the page, never assumed.
- The site search and the `/Browse/C<id>` category pages (not fetched). Cards carry no category.
