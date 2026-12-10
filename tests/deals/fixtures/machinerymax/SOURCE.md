# MachineryMax — STOPPED at the legal gate (no adapter)

- Summary: the Terms forbid copying and public display of site content. No adapter was built. An operator decision or written permission is necessary.
  - Fetched 2026-12-10, logged-out, plain curl, generic browser User-Agent, 3 s between requests. 3 requests to machinerymax.com, all 200 (`www.` redirects to the apex host).
  - `probe/robots.txt` — `https://machinerymax.com/robots.txt`. `user-agent: *` only. It disallows `/Account/`, `/RealTime/`, `/signalr/`, `/Listing/History`, `/Listing/Action`, `/Listing/AddWatch`. It does not disallow `/Events`, `/Event/Details/`, `/Listing/Details/` or `/Browse`. No Crawl-delay. No AI crawler is named. robots.txt passes.
  - `terms.txt` — `https://machinerymax.com/Home/Terms` ("User Agreement", effective January 1, 2024), main text only, tags removed.
    - §7 USER RESPONSIBILITIES: "you agree that you will not do any of the following: … Copy, reproduce, modify, create derivative works from, distribute, or publicly display any content (except for your information) from any MachineryMax INC Website without the prior express written permission of the Company"
    - §13: "the modification, distribution or republication of such material without the prior written permission from the Company, is strictly prohibited."
    - Page footer: "No part of this web page may be reproduced in any way without the prior written permission of MachineryMax.com."
    - The Terms have no clause on robots, scraping, automated access or monitoring.
  - Platform: AuctionWorx (RainWorx), ASP.NET, behind Cloudflare. No challenge was seen. Paths seen on the home page: `/Events?ViewFilter=Current|Closed`, `/Event/Details/<id>/<slug>`, `/Listing/Details/<id>/<slug>`, `/Browse/C<id>/<slug>`.
  - Not checked (stopped first): closed-lot prices, the end-time zone, the buyer's premium per auction.
  - Reserved: site key `machinerymax`, ordinal 18. Not registered in `deals/sites.py`.
