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

## What an adapter raises (2026-12-30, after the adapter stress test)

The words are in `deals/adapters/base.py`; `auctionmethod.py`, `auctioneersoftware.py` and
`gcsurplus.py` follow them. A new adapter must too.

- **Blocked = a bare `RuntimeError`** (never a subclass: `recorder/canary.py` tests the exact
  type). 401/403/429, a redirect we do not follow, a 200 challenge or login page
  (`base.refusal_page`, asked only for a page WITHOUT the markup the adapter expects). The
  run stops at that request, in `discover` and in `refetch`. Canary state `blocked`: no fix agent.
- **Changed = a `ValueError` that leaves `discover()` or a page parser.** No listing markup, a
  cut-off page, "N lots" on the page and none (or fewer) readable, every lot of the run
  garbled (`N skipped, 0 kept`). `deals.cli discover` exits non-zero, `--dry-run` too. Canary
  state `broken`. "Fetched fine, 0 matches" is the only clean empty answer.
- **One garbled lot = a `ValueError` inside the record → Lot function.** It never leaves the
  adapter: `discover` prints `skipping bad <site> lot <id>` and goes on. That function is the
  one choke point: it turns `AttributeError`/`TypeError`/`KeyError`/`OverflowError` from an
  odd record into `ValueError`, so one record never ends the run.
- **Transport = `requests.RequestException`** (timeout, reset, 404/5xx). Never retried.

Rules the stress test added: never let the HTTP client follow a redirect (`allow_redirects=False`;
follow it yourself, paced, https, same host, a path robots.txt allows, or refuse it); every
page walk has a constant page budget; money goes through `base.us_amount` (US format only,
finite, not negative: "120,00 $", "1e3", "1_000" and non-ASCII digits are garbled); ids are
`[0-9]+`, never `\d` or `str.isdigit`; a naive site time is read in the site's zone with
`base.existing_wall_time` (a wall time that does not exist raises); "no bid" is
`bid_count == 0` exactly, and an unknown lot status is never "sold".

## Switch a site on and put it on the public site (2026-12-30)

The web layer reads its site lists from the registry: `deals/sites.py::wired_sites()` = every
SiteSpec with a `kind`. Derived, so never edit them for a new site: `lot_pages._NEW_DEAL_SITES`
/ `DEAL_LOT_SITES` / `SOURCE_NAMES`, `flip_top.NO_SITE_PREMIUM`, `deal_lot_urls.TOKENS` (the
token is the site key), `platform_api.SITES` + `deals_backed`, `app._PLATFORM_SOURCE_NAMES`,
the `daily_source_names` page copy, `auctions_supabase` source letters and names.

By hand, in this order (`tests/web/test_sources_live_1230.py` fails on a missed one):

1. `deals/sites.py`, the site's `SiteSpec`: `enabled=True`, `kind="government"|"commercial"`,
   `star`, `host`, `discover_kw`, `watch_limit`; `links_only=True` when the terms forbid
   using the site's material (no photo, no description text on a public page). A new
   Auctioneer Software site also needs its `Tenant` line (`deals/adapters/auctioneersoftware.py`
   `TENANTS`) and its `_LINK_KEYS` row (`deals/sites.py`).
2. `scripts/run_discovery.sh`: the key in the `DAILY_SITES` default + one line in the
   request-count table above it (requests = discover + `watch_limit`, times the pace).
3. `automation/web/deals_sources.py` `PHOTO_HOSTS`: the site's own image host, exact. A
   shared host (`s3.amazonaws.com/<bucket>/`) goes in `PHOTO_PREFIXES`. Skip for `links_only`.
4. `automation/web/static/admin/shared.js` (`SOURCE_NAMES`, `SOURCE_HOSTS`),
   `auctions.js` (`_assetIdFromLink`, the same key as `sites.star_key_from_link`),
   `listings_db.js` (`SOURCES`), `auctions.css` + `listings-db.css` (badge colour),
   `templates/index.html` (`#ldb-source` button).
5. `automation/web/lot_costs.py` `LOT_PREMIUM_RAW_KEY`: only when the adapter stores the
   premium the auction itself states, as a percent, in `raw`. If the unit is not proved by a
   fixture, leave it out.
6. `tests/deals/fixtures/<site>/SOURCE.md`: one dated line with the operator's decision.
7. A site that is not priced in USD: read "Currency" in `docs/claude-reference/deals.md`
   first. Every "$" reader filters `currency_code = 'USD'` (`tests/web/test_cad_lots.py`).
