# GCSurplus fixtures — source

- Fetched 2026-12-30 (20:57 to 21:02 UTC), logged-out, plain curl, a generic desktop Chrome User-Agent (no name, no email, no project), 3 to 4 s between requests. 16 page fetches for the probe + 1 for the dry run = 17. The 16 curl fetches asked `www.gcsurplus.ca`, which answers a redirect to `gcsurplus.ca`, so they cost 32 HTTP exchanges; the adapter asks `gcsurplus.ca` directly.
- Answers: `robots.txt` = 404. Every other fetch = 200. Two of the 200s were the site's own error page (see "Lot link" below). No 403, 429, CAPTCHA or challenge. No login for listings, lot pages or the sold list.
- Site: gcsurplus.ca = GCSurplus, Public Services and Procurement Canada (PSPC). It sells surplus and seized goods for every federal department. Server-rendered HTML (ColdFusion/Lucee, WET-BOEW theme), English `mn-eng.cfm`, French `mn-fra.cfm`.

## Legal

- **robots.txt: none.** `https://www.gcsurplus.ca/robots.txt` answers HTTP 404 with the site's "Not Found" page. So there is no Disallow rule, no User-agent rule and no Crawl-delay. The adapter keeps 3 s between requests.
- **Terms and conditions** (`mn-eng.cfm?snc=tc`, the page the footer links as "Terms and conditions"; read in full 2026-12-30, about 127,000 characters of text). It holds the sale terms (General terms and conditions A and B, GCDonate, GCTransfer, GCMil), the privacy notice, the social media notice and the Crown copyright notice.
  - **No clause on automated access.** The words robot, scrape, crawl, spider, harvest, "data mining" and "screen" do not occur. The only "monitor" clause is about the site's own security: "GCSurplus employs software programs to monitor network traffic to identify unauthorized attempts to upload or change information, or otherwise cause damage."
  - The registration clauses bind registered bidders ("At the registration stage, when you click "I agree"…"). The adapter has no account.
  - **Crown copyright — OPERATOR DECISION, not made yet.** Exact text:
    > Can I copy GCSurplus images, videos or text to advertise the resale of an item on other websites?
    > Images, videos and text from the advertisements on GCSurplus have been prepared and published under the direction of the government of Canada and are subject to crown copyright.

    > Permission is always required when the work is being revised, adapted, or translated regardless if the purpose of the reproduction is for personal or public non-commercial distribution, or for cost-recovery purposes.
    > Permission is always required when the work being reproduced will be distributed for commercial purposes.

    > Commercial reproduction
    > Reproduction of multiple copies of materials on this site, in whole or in part, for the purposes of commercial redistribution is prohibited except with written permission from the Government of Canada's (GC) copyright administrator, PSPC.

    > When permission is not required
    > Permission to reproduce Government of Canada works, in part or in whole, and by any means, for personal or public non-commercial purposes, or for cost-recovery purposes, is not required, unless otherwise specified in the material you wish to reproduce.

    The permission contact the page names is PSPC Communications, 11 Laurier Street, Phase III, Place du Portage, Gatineau, QC K1A 0S5, `questions@pwgsc-tpsgc.gc.ca`.
  - What this means for us: reading the pages is not restricted. Showing GCSurplus titles, descriptions or photos on a commercial site is "commercial reproduction" under this notice and needs PSPC's written permission. So the site is registered `enabled=False`, with `archive=False` (no photo copies). A person must decide (ask PSPC, or show facts only: price, close time, city, link) before `enabled=True`.
  - **Operator accepted, switched on 2026-12-30** (`enabled=True`): links only, no photo copies (`archive=False`). The public site shows the title, the facts and the lot link, hotlinks the site's own photo, and shows no price (CAD).
  - Currency clause: "Unless otherwise specified in the Special Instructions to Bidders, all bids and payments must be in Canadian currency."

## What the probe found (the 2026-12-10 recon said "about 1,100 lots, price field not confirmed")

- **Lot count:** 895 records for all sale types on 2026-12-30 (192 "Buy Now", 0 "Closed Bid", so 703 "Open Bidding"). The list pages 10 or 25 rows; the adapter asks 25.
- **Furniture:** commodity `7100 - Office furniture and equipment, household furniture` = 128 of 895 (14 %); 126 of the 703 open-bid lots (18 %). 9 of the first 50 furniture titles name chairs (office and reception chairs; no banquet chairs seen).
- **Lot id:** the lot link carries `scn` (sale number) and `lcn` (lot number). `lcn` alone is unique (the sold list links by `lcn` only), but the open lot page needs both, so native_id = `<scn>/<lcn>`.
- **Lot link:** only the long form the listing links to works: `mn-eng.cfm?snc=wfsav&sc=enc-bid&scn=<scn>&lcn=<lcn>&lct=L&srchtype=&lci=&str=1&lotnf=1&frmsr=1&sf=ferm-clos&saleType=A`. It works without any cookie. The short form (`…&scn=&lcn=&lct=L` and nothing more) answers 200 with "An error has occured" (`lot_page_error.html`), with or without a session cookie. Which of the extra parameters is needed was not probed.
- **Price:** "Current Bid (CAD): $51.00" plus the bid date when the lot has a bid; "Current Bid (CAD): $0.00" + "Minimum bid: $150.00" when it has none. Always CAD.
- **Bid count:** not shown on any page. "Show Bids" on the lot page is a JavaScript call; it was not called.
- **Sold list (`vndsld=1`) is public:** "Sold For (CAD): $50.00" + "Sold On: 30-December-2026" (a date, no time). A lot that closed the same day reads "In Progress ( $16.00 )". The furniture sold list said "1- 25 of 500" (500 looks like a cap).
- **Sealed bids:** the "Closed Bid" filter (`saleType=CB`) returned 0 records, so there is no sample. The adapter does not emit that sale type.
- **Location:** "City,PR" on every row (two-letter province code); the lot page adds the street address and the postal code.
- **Category:** "Commodity: 7100 - Office furniture…" on every list row. The lot page does not name it.

## Time zone — one zone for every lot: Eastern

The site prints no zone ("Closing: 30-December-2026 @ 4:45 p.m."). Evidence that it is Eastern time for lots in every province:

- `listing_page.html`, fetched 20:58:38 UTC: the Edmonton, AB lot 783749 closes "4:45 p.m." and shows "Remaining: 46 minutes 22 seconds" → the close is 21:45:00 UTC → 4:45 p.m. = UTC-5 (EST). Edmonton's own clock (MST) said 1:58 p.m.
- The first list page (not kept), fetched 20:58:14 UTC: lots in Edmonton AB, Victoria BC and Regina SK closing "4:00 p.m." to "4:14 p.m." showed 1 to 15 minutes remaining.
- Every lot page carries hidden fields with the close and the server's clock: `hClosingDt = 2027-01-02 21:20:00.000`, `hSysdate = {ts '2026-12-30 15:59:04'}` on a page fetched at 20:59:05 UTC → the server clock is UTC-5. Same on the Winnipeg and Edmonton lot pages.
- The adapter reads the stamp in `America/Toronto` (EST in winter, EDT in summer). **Summer time was not observed** (the probe ran in December); EDT is the tz database's rule, not a measured fact.
- Soft close: a bid in the last minute moves the close by two minutes (the lot page says so).

## Files

**Trimmed**: `<head>`, the site header/footer/nav and every `<script>`, `<style>`, `<svg>`, `<select>`, `<noscript>` block and HTML comment in the body are removed. Blank lines are removed. Each file starts with a comment that names its fetch URL and time. **Redacted**: the "Contact" and "Divestment Officer" blocks of the lot pages (staff names), every e-mail address, every phone number, the Google Maps key and the `h_urltoken` form token. No bidder name is on any page.

- `listing_page.html` — furniture, all sale types, page 1: `…&saleType=A&hpcs=7100&str=1&sr=1&rpp=25` ("1- 25 of 128", 25 rows, all "Open Bidding").
- `listing_page_2.html` — furniture, open bidding, page 2: the page's own "Next" link with `saleType=OB` and `str=26` ("26- 50 of 126"; the first 5 rows are kept).
- `listing_buy_now.html` — `…&saleType=BN` ("1- 25 of 192"; the first 3 rows are kept). No close time: not auction lots.
- `listing_closed_bid_empty.html` — `…&saleType=CB` ("0 records").
- `listing_page_fr.html` — the French twin `mn-fra.cfm?…&saleType=OB&hpcs=7100&rpp=10` (the first 3 rows are kept). Used only to prove a French page is refused.
- `sold_page.html` — `…&vndsld=1&so=DESC&hpcs=7100&rpp=25` ("1- 25 of 500"; the first 8 rows are kept).
- `lot_page.html` — lot 622604/784961, live, has a bid, $15.00, Winnipeg MB, 4 photos.
- `lot_page_no_bid.html` — lot 623463/785860, live, no bid, minimum bid $125.00, Winnipeg MB.
- `lot_page_closed.html` — lot 620663/782927, fetched 2 minutes after its close: "Sale is now closed", last bid $21.00, Edmonton AB. How long a closed lot page stays up was not probed.
- `lot_page_error.html` — the short lot link → the site's error page.

- **Redirects and whole pages (2026-12-30, adapter stress test).** The adapter asks `gcsurplus.ca`, the host `www.` redirects to, so it treats ANY 3xx as a refusal and does not follow it (`allow_redirects=False`). All 10 saved pages end with `</html>`: a listing or lot page without it is refused as cut off. A "Next" link is followed only to `https://gcsurplus.ca/mn-eng.cfm?…`. Not verified live: that no listing or lot URL the adapter builds answers a redirect (the 17 probe fetches of the apex host did not).
