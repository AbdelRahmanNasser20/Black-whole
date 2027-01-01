# GovAuctions.app sources and SurplusLens (2027-01-01)

GovAuctions (Ben Wallace) says it reads 53 sources in 9 countries. Its public pages name the ones below.

- **US and Canada:** we have 14 of them on the site, and 2 more as adapters that are not public. Michener Allen is new. Linebarger is built but off.
- **Other countries:** phase 2 of #190.

The list comes from `govauctions.app/sources`, the country pages and `llms.txt`.

## US and Canada

| Source | Status | Reason or next step |
|---|---|---|
| GovDeals, GovDeals Canada, GSA Auctions, Municibid, Purple Wave, Public Surplus | Have | |
| Wisconsin Surplus, MNBid, Illinois iBid, Michigan MiBid, Utah Surplus | Have | |
| Auctions International, Roller Auctions, GCSurplus | Have | |
| PropertyRoom, USGovBid | Adapter exists, not public | PropertyRoom gives no location. USGovBid answers 403 |
| Apple Auctioneering | Through HiBid | Its auctions run on `appletowing.hibid.com` |
| **Michener Allen** (CA) | **New** | Same software as Roller Auctions. CAD |
| **Linebarger Tax Sales** | **Built, off** | No bid data, and its server certificate chain is incomplete: see its `SOURCE.md` |
| CivilView | Hold | No bid price on the sale list. Rows name home owners |
| Bid4Assets, GovPlanet, Freddie Mac HomeSteps, Fannie Mae HomePath, BC Auction | Not built | Terms not read. GovPlanet `robots.txt` refuses its search pages |
| Georgia county tax sales, Mississippi tax land | Not built | Small lists, not live auctions |
| Midwest Gov & Fleet | Ask | One small sale a month. GovAuctions has the company's permission |
| J.J. Kane | Ask | No live bid on its pages. Search needs a key from its page code |
| SRI Services | Ask | Its data API needs a key from its page code |
| GSA Fleet | Ask | Bids are hidden until sign-in. The API host answers 403 |
| McDougall (CA) | Ask | `robots.txt` refuses scrapers that take the lot list |
| Police Auctions Canada | Blocked | Lot pages answer 403 |
| HUD HomeStore, GSA Real Estate | Blocked | `robots.txt`: `Disallow: /` |
| CWS Marketing, Alberta Surplus | No answer | Connection failed on 2027-01-01. Try again |
| Ontario Gazette | Not built | Notices of land sales, not auctions |

## Other countries (phase 2)

| Country | Sources |
|---|---|
| UK | Wilsons, BPI, Apex, Commercial Vehicle Auctions, RAW2K |
| Australia | Pickles, Grays, Allbids, Manheim, Nasco |
| Germany | ZVG-Portal, Zoll-Auktion, VEBEG, Justiz-Auktion, Fundbürodeutschland |
| France, Netherlands | Agorastore, Onlineveilingmeester |
| Poland | Licytacje komornicze, eLicytacje KAS |
| Belgium | One source. Its page did not name it |
