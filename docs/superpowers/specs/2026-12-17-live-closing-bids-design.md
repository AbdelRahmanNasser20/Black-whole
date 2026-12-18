# Live bids on closing lots — design

**Date:** 2026-12-17 · **Status:** phase 1 built (draft PR), not deployed · **For:** SurplusLens `/deals` and the admin

## Summary

- **Goal.** Show the correct bid on every lot that is about to close, on every site we scrape, and store the correct final price. Use few requests.
- **Finding 1.** The bids on `/deals` were stale because two crons were broken, not because the design was slow. Fix: PR #220.
- **Finding 2.** No site has a public live feed. Each site must be polled. The cheap way is the site's own "closing soonest" list. GovDeals' list hides about one third of the lots that close (the evening lots), so those need a per-lot request.
- **Design.** One list request per minute per site, plus a fixed request budget that follows the open lots the list hides and reads every final, most urgent first.

## What we measured (2026-12-18, 04:25 to 05:15 UTC)

### Our system

| Fact | Value |
|---|---|
| `deals-watch` cron | Failed on every run: `DuplicatePreparedStatement` on the transaction pooler |
| `deals-discover` cron | 21,731 errors in 23,119 lots, same cause |
| Age of the stored bid, GovDeals lots that end in less than 1 hour | Median 956 minutes |
| GovDeals lots that ended in the last 7 days with no outcome | 29,007 |
| Other `deals/` sites (K-BID, Equip-Bid, Auctions International, MachineryMax, Mac.bid, TXAuction) | Bid read once a day; final read for 30 to 40 lots per site per day |
| "As of" time on public pages | None |

### GovDeals (95 % of our closes: about 5,400 lots each day)

| Fact | Value |
|---|---|
| Search list, sorted by close | 500 lots in one request, 1.1 s. Has bid, bid count, end time |
| A lot in the list | Stays until its status changes, about 2 minutes after its clock (3 of 3 lots watched through 05:00 UTC) |
| **The list hides open lots** | Between 04:30 and 05:00 UTC it showed none of the 40 open lots that ended before midnight US Eastern. They were not in any of the 19,500 rows. The bidbox said they were open |
| Why (probable) | The list filters on the end DATE in Eastern time against the UTC date. So a lot that ends 7 pm to midnight Eastern is hidden from 00:00 UTC until it closes: up to 5 hours |
| Stored data agrees | Lots that closed 00:00 to 05:00 UTC: 92 % were last seen in the list before 00:00 UTC. Other hours: about 15 % |
| Size of that gap | 35 % of GovDeals closes are in 00:00 to 05:00 UTC |
| Not yet proven | The exact rule. Test at 00:05 UTC: a lot that ends 23:30 Eastern must be absent from the list and open in the bidbox |
| Extension | A bid in the last 3 minutes adds 3 minutes. 28 of 30 stored end-time changes are exactly 180 s. It repeats. The bidbox has `autoExtension` and `autoExtensionCount` |
| Status after the clock | Can stay `STA` for 18+ minutes on a lot that is over. The end time and `isReserveNotMet` are correct at once |
| Sold lot after close | Bidbox keeps the data (`SOA`, `soldAmount`) |
| Example of the error today | Lot 13/33028: we stored $40 and 4 bids. Real close: $210, 9 bids, reserve not met |
| Example of a hidden lot | Lot 2827/25803, 4 minutes before close: stored $310 and 10 bids, real $410 and 16 bids. It sold at $410 |

### How lots close on each site (published rules)

| Site | A bid in the last … | Adds / resets to | Final can change after close |
|---|---|---|---|
| GovDeals, AllSurplus | 3 min | +3 min | Yes: reserve, seller approval |
| Public Surplus | 5 min | +5 min | Not found |
| GSA Auctions | set per lot (5 to 20 min seen) | the same period | "Reserve not met" exists |
| Purple Wave | 5 min | closes after 5 quiet min; lots close 1 to 3 per minute | Not found |
| Municibid | 2 min | 2 min from the bid | Not found |
| MiBid | 5 min | +5 min | Not found |
| HiBid | set per auctioneer (1 to 3 min seen) | varies | Not found |
| K-BID | 3 min | resets to 3 min; lots close one after the other | Reserve can be lowered after close |
| Equip-Bid | 5 min | open until 5 quiet min | "Reserve not met" label |
| Mac.bid | 2 min | resets to 2 min | Some lots need seller confirmation |
| Auctions International | 1 min | resets to 1 min | Seller approval, 1 to 3 days |
| MachineryMax | 5 min | +5 min | Not found |
| TXAuction | "final minutes" | 2 to 5 min | Seller can reject a bid |
| BidSpotter | 1 to 10 min, set per auction | resets to that time | Not found |
| PropertyRoom | 1 min | 1 min from the bid | Not found |

Sources: each site's own help or terms page, read 2026-12-17. GovDeals, AllSurplus, GSA, Purple Wave, MiBid, Equip-Bid, Auctions International and BidSpotter wording came from search snippets of the site's page (direct fetch was blocked); treat those as near-verbatim. Stored history agrees for AllSurplus (3 min), HiBid (1 min) and MNBid (2 min).

**Rule that follows.** Every site extends on a late bid. So a poll interval shorter than the site's extension window can never miss the final bid: a bid after our last read moves the end time, and the lot is still open at the next read.

## Approaches

| | Approach | Requests per day (GovDeals) | Verdict |
|---|---|---|---|
| A | Poll the close-sorted list only | about 1,400 | Not accurate. The list hides one third of the closes and gives no final status |
| B | Poll every lot by itself until it closes | 800,000+ | Not possible at 1 request per second |
| **C** | **List for all lots, plus a fixed request budget for the lots the list hides and for finals** | **about 15,000 to 40,000 (cap 57,600)** | **Picked.** Cost is fixed per minute. Accuracy goes where the bids are |
| D | Site push feed (websocket) | 0 | No site documents one. Not available without a login session |

## The design (approach C)

One loop per site. Each minute:

1. **Read the list.** One request returns every lot that closes in the next hour. Compare with our rows in memory. Write only the lots that changed (one batch).
2. **Find the lots the list does not show.** Sort them:
   1. clock passed more than 60 s ago → read the final,
   2. open, has bids, ends in less than 10 minutes → read again each minute,
   3. every other hidden lot → read again each 5 minutes, oldest read first.
3. **Spend the budget** (40 bidbox requests, 1 per second) from the top of that order. The rest wait one minute.
4. **Close a lot** when the bidbox status is not `STA`, or when the clock has passed and the end time did not move. Reserve comes from the bidbox flag.

Rules kept:
- A failed list read writes nothing. A missing lot is never "closed" from absence alone before its clock.
- The loop makes about 4 database round trips each minute, not 4 for each lot.
- `deals-watch` no longer closes a GovDeals lot because it is not in the list. It waits for the clock plus 15 minutes. Before, it closed a hidden lot up to 30 minutes early with an old bid.
- Limit: a hidden lot that is more than 1 hour from its close is not read. It keeps the bid from before 00:00 UTC until it comes inside the hour. At the evening peak the budget can be full; then finals come first and quiet lots wait.

## Phases

**Phase 1 — GovDeals core (built, this PR).**
`deals/live.py`, `GovDealsAdapter.closing()`, `store.open_lots_between` / `apply_live`, CLI `deals.cli live --for N --interval 60`, the `deals-watch` fix. No migration. Not on a cron.

**Phase 2 — show it (not built).**
- A "bid as of HH:MM" line on the lot page and the feed. Needs one small table: one row for each sweep (`site`, `swept_at`, `covered_until`). A lot is as fresh as the last sweep that covered its end time. This is one write each minute, not one for each lot.
- The lot page reads the bid again each 30 s when the lot ends in less than 1 hour.
- A short edge cache for lots that end soon. Today `stale-while-revalidate=86400` can serve a bid that is one day old.
- "Closing now" state: a lot past its clock with no final yet must not read as "ended".

**Phase 3 — the other sites (not built).** The same loop, one adapter method for each site.

| Site | Cheap list for closing lots | Poll interval that fits its rule |
|---|---|---|
| AllSurplus | same API as GovDeals (`GI`) | 60 s |
| Equip-Bid | `/item?page=` is sorted soonest first, 45 per page | 2 min |
| GSA | one request returns all lots (5,000 calls per day limit) | 5 min |
| Purple Wave | one search request | 2 min |
| Auctions International | `/api/getitems`; robots asks 5 s between requests | 1 min for lots in their last 10 min |
| Mac.bid | per-lot live record only | 1 min for lots in their last 10 min |
| K-BID, MachineryMax | one page per auction lists its lots | 2 min |
| Public Surplus, Municibid, MiBid | per-lot page; proxy for two of them | 2 to 4 min, final window only |

## Decisions for the operator

1. **Where the loop runs.** Recommended: a Render cron `deals-live` each 10 minutes that runs for 9.5 minutes (block is in `render.yaml`, commented out). It runs almost all day, so it costs about one always-on starter service. Other choice: a thread in the web process (no new cost; a fault there can slow the site).
2. **Request rate.** At most 1 request per second to the GovDeals API, about 15,000 to 40,000 each day (5,400 finals, the rest for hidden lots). The GovDeals terms are still not read. `DEALS_LIVE_MAX_REQUESTS` and `DEALS_LIVE_REQUEST_GAP` set the rate.
3. **Sites whose terms forbid automation** (TXAuction, HiBid, PropertyRoom). This design does not raise their request rate.

## Not in scope

- Bidding. This reads only.
- A login session on any site.
- New sources.
