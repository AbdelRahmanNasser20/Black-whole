# Michener Allen fixtures: source

- Summary: www.maauctions.com (Edmonton, AB) is an Auctioneer Software site, like Roller Auctions. Legal gate passed.
  - Fetched 2027-01-01, logged-out, generic browser User-Agent, 3 s between requests in the adapter. All answers 200.

## Legal gate

- `probe/robots.txt`: `User-agent: *` has `Content-Signal: search=yes,ai-train=no,use=reference` and `Allow: /`. A second `*` group has the platform's usual rules (`/api`, `/asset`, search and filter URLs), which the adapter obeys.
  - AI training crawlers (ClaudeBot, GPTBot and others) are refused by name. SurplusLens lists lots with a link (`search`) and must never train a model on them.
- `/terms` (read 2027-01-01): buyer terms only. No text on scraping, robots, automated access, copyright or reproduction.
- No login, no CAPTCHA.
- **Operator decision:** pending. Abdel asked for the GovAuctions sources on 2027-01-01; merging the pull request switches this site on.

## Files

- `auctions_index.html`: `/auctions`, 17 auctions. 5 are on this host. The others are on www.jardineauctioneers.com and www.northtorontoauction.com. Both hosts answered 403, so they are not sources.
- `catalog_live.html`: auction 25342, 3 of 338 lots, all in Winnipeg.
- `catalog_mixed_yards.html`: auction 25361, 6 of 328 lots, 2 for each yard.
- `catalog_offsite.html`: auction 25368, 3 of 99 lots ("Offsite", with their own city).
- `lot_page.html`: lot 25342/256024.
- Trimmed: only the Apollo state is kept, long auction texts are null, bidder names are `REDACTED`.

## What they prove

- **Time zone:** `companyInfo.timezone` = `US/Mountain`; `end_time` has a `Z`.
- **Location:** every auction and yard lot says `AB`, also in Winnipeg. The lot's `Location` field names the real yard (`Tenant.yards`).
- **Currency:** CAD. The public site shows no number for these lots.
