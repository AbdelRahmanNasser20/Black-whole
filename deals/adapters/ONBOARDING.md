# Onboard <SITE> (<URL>) into the deal tracker

You are onboarding one auction site. Work only inside listing_automation/. Do not touch prod
credentials for bidding accounts. Budget: one session.

1. PROBE: .venv/bin/python scripts/onboard_probe.py <URL> --site <key>
   Read PROBE-REPORT.md. STOP and report back (do not build) if: legal != ok and the
   crawl-delay is not honorable, robots blocks the listing paths, access: blocked with a
   CAPTCHA, or the site requires login to see listings.
2. FIXTURES: capture 2 real pages (a search/category page + one lot page) into
   tests/deals/fixtures/<key>/. Trim to <500 KB each. Record the fetch URL in a comment.
3. ADAPTER: create deals/adapters/<key>.py with class <Key>Adapter: site = "<key>";
   discover(**kw) -> Iterator[Lot] (use models.synth_ids(site, native_id, ordinal=<N>) for the
   id trio; set native_id to the site's own stable lot id; price missing/garbled → raise
   ValueError, never 0); refetch(keys) -> dict[str, Snapshot] (re-fetch the lot pages; OK to
   be O(n) requests at Crawl-delay pace). fetch_detail optional.
4. TEST: tests/deals/test_<key>_adapter.py parses ONLY the saved fixtures (no network) and
   calls adapter_contract.check_lots(lots, site="<key>"). Add one test for the price-fails-loud
   path with a mutilated fixture record.
5. REGISTER: add SiteSpec to deals/sites.py with the next ordinal, a lot_url lambda built from
   native_id, enabled=False.
6. VERIFY: .venv/bin/python -m pytest tests/deals/ -q (all green), then a live dry-run:
   .venv/bin/python -m deals.cli discover --site <key> --limit 20 --dry-run
   (dry-run prints Lots, writes nothing).
7. REPORT: paste PROBE-REPORT verdict, lot count seen, 3 sample titles+prices, and any
   category/quantity parsing gaps. The operator flips enabled=True after reading.

Rules that override everything: logged-out only; honor Crawl-delay (min 2 s); stop on 403 or
challenge; no accounts; geo note — record state per lot so ingestion can filter GA/LA/IL/AZ+300mi.

Pattern note — SSR sites with an inline GraphQL cache (first seen: txauction.com, 2026-10-10):
if the probe reports `access: embedded-json (__APOLLO_STATE__)`, parse that blob, not the DOM.
`extract_apollo_state()` in deals/adapters/txauction.py is the template: one regex
`window\.__APOLLO_STATE__\s*=\s*(\{.*?\});?\s*</script>` → json; entities are flat
(`Type.<id>`), lists are `{"__ref": "Type.<id>"}`, and the page's queries are the
`ROOT_QUERY` keys (`lots({...})`, `lot({...})`). Never call the site's `/api/` GraphQL
endpoint even though the blob shows its shape — check robots.txt first. Also note the
probe's `legal: crawl-delay=N` reads ANY Crawl-delay line; check which User-agent it is for.

Pattern note — Auctioneer Software sites (the txauction platform; 2026-12-30): the same blob on
every site, so a new site is one `Tenant` line in `TENANTS` (deals/adapters/auctioneersoftware.py:
key, ordinal, host, time zone) plus its SiteSpec. Do the legal gate per site all the same: the
terms differ. robots.txt disallows every `search` / `filter` / `sort` / `pageSize` URL, so
`discover` walks the catalogs (`/auctions` → `/auctions/<id>?page=N`) and never searches.
The server allows 1 request a second (`ratelimit-limit: 1`) and `/auctions/<id>` answers 301 to its slug
URL: never let the HTTP client follow a redirect by itself (that second request is a 429). The adapter
paces the redirect and uses the index's `public_url`.
