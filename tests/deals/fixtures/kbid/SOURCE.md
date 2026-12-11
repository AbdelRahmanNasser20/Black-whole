# K-BID fixtures — source

- Fetched 2026-12-10, logged-out, plain curl, UA `Mozilla/5.0 (BLACKWHOLE onboarding probe; contact: abdel@black-whole.com)`, 2–3 s between requests. Every page answered 200.
- Site: k-bid.com (K-BID Online, Inc., Medina MN) — a venue for independent auctioneers. Server-rendered HTML ("Powered by OAS").
- **Trimmed**: every `<script>`, `<style>`, `<svg>` and `<select>` block is removed, except the one script that holds `galleriaData` on the lot pages (the photo list). The guest websocket token in that script is replaced by `REDACTED`. Blank lines are removed. Each file starts with a comment that names its fetch URL.
- `auction_list.html` — `https://www.k-bid.com/auction/list` (open auctions; the page said "Showing 1 to 50 of 162 Auctions"; the first 10 panels are kept).
- `auction_page.html` — `https://www.k-bid.com/auction/67826` (live jewelry auction, Edina MN; "Showing 1 to 50 of 235 items"; the first 10 lot cards are kept).
- `auction_page_today.html` — `https://www.k-bid.com/auction/67695` (Council Bluffs IA, closing the same day, fetched about 12:55 pm CST; the first 4 cards are kept: 1 "Information" card with no lot link + 3 lots whose close reads "Today 06:16 pm CST").
- `auction_page_closed.html` — `https://www.k-bid.com/auction/67529` (closed 2026-12-09, Hutchinson MN, 3 lots: one "Reserve Not Met", two sold).
- `search_page.html` — `https://www.k-bid.com/auction/search?search=submit&search_phrase_inline=banquet+chairs&search=Search` (1 hit, 0 bids, "Be the First to Bid").
- `lot_page.html` — `https://www.k-bid.com/auction/67826/item/0B` (live, 5 bids, $10,000.00, reserve not met, 7 photos + 1 video).
- `lot_page_closed.html` — `https://www.k-bid.com/auction/67529/item/1` (closed, 7 bids, $5,600.00, reserve not met).
- `probe/` — artifacts from `scripts/onboard_probe.py` (robots.txt, sitemap.xml, sample.html = the home page with the same trim, PROBE-REPORT.md).
- robots.txt: `User-agent: *` / `Disallow:` (nothing blocked), no Crawl-delay, explicit `Allow: /` for GPTBot, ClaudeBot and other AI crawlers.
- Website Terms (`/terms`, read in full 2026-12-10): no clause on automated access, scraping, bots or data reuse. The terms cover bidding, payment, removal and fraud.
- Time zone: every time carries its zone (`title="-06:00 UTC / CST"`, "06:00 pm CST"). December = CST (UTC-6).
