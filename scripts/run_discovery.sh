#!/bin/sh
# Discovery cron entrypoint for the black-whole-discovery Render cron job.
#
# Why a script instead of an inline `dockerCommand`: Render's dockerCommand
# field mangled the nested quotes in `sh -c "python a && python b"`, so the
# whole string was exec'd as one program name and every run died with exit 127
# ("command not found"). A committed script removes all quoting ambiguity — the
# cron just runs `sh scripts/run_discovery.sh`.
set -e

# The staging block (GovDeals scrape ... transfer to Supabase) stops at its first
# fatal step, as before: `set -e` is armed inside the subshell. But its failure no
# longer ends the script (until 2026-12-30 a failed GovDeals scrape cost TXAuction and
# all ten daily sites their run). The deals/ sites below do not read the staging DB,
# so they run anyway, and the script still EXITS with the block's code at the end, so
# Render shows the run as failed. `set +e` around the subshell and no `||` after it:
# a `||` would switch `set -e` off inside the subshell.
set +e
(
set -e
echo "[discovery] GovDeals scrape -> staging DB"
python auction_extractors/govdeals_chairs_extraction.py

# Public Surplus was absent here until 2026-07-14, so PS rows only ever landed
# when someone ran a scrape from the dashboard by hand. They last did on 06-17,
# and /api/auctions drops anything not re-seen within max_stale_days=2 — so the
# Auctions tab showed zero PS listings regardless of what PS actually had.
#
# PS has no JSON API and this image ships no Chromium (see Dockerfile), so run
# the plain-HTTP path and forbid the Playwright fallback. Non-fatal on purpose:
# a PS failure must never cost us the GovDeals sync below (`set -e` is armed).
echo "[discovery] Public Surplus scrape -> staging DB"
PUBLICSURPLUS_USE_API=1 PUBLICSURPLUS_ALLOW_BROWSER=0 \
  python auction_extractors/public_surplus_automation.py \
  || echo "[discovery] Public Surplus scrape FAILED — continuing with GovDeals rows only"

# BidSpotter is plain-HTTP (AWS WAF handled by in-script retries) — safe in
# this Chromium-less image. Non-fatal: a BS failure must never cost us the
# GovDeals/PS sync below.
echo "[discovery] BidSpotter scrape -> staging DB"
python auction_extractors/bidspotter_automation.py \
  || echo "[discovery] BidSpotter scrape FAILED — continuing without BS rows"

echo "[discovery] transfer staged listings -> Supabase"
python scripts/transfer_listings_to_supabase.py
)
staging_rc=$?
set -e
[ "$staging_rc" -eq 0 ] \
  || echo "[discovery] staging block FAILED (exit $staging_rc) — continuing with the deals/ sites; this run will exit $staging_rc"

# TXAuction (Gaston & Sheehan) is a deals/ adapter, not an auction_extractors
# scraper: discover -> deal_lots, watch-once -> finals off the lot pages, then
# mirror the live chair lots into auction_listings so the Auctions tab shows
# them next to GovDeals. Plain HTTP (SSR pages, no browser). Each step is
# non-fatal: a TXAuction failure must never cost us the rows synced above.
echo "[discovery] TXAuction discover -> deal_lots"
python -m deals.cli discover --site txauction --profile chairs \
  || echo "[discovery] TXAuction discover FAILED — continuing"
echo "[discovery] TXAuction watch-once"
python -m deals.cli watch-once --site txauction \
  || echo "[discovery] TXAuction watch-once FAILED — continuing"
echo "[discovery] TXAuction mirror -> auction_listings"
python -m deals.cli mirror-auctions --site txauction --profile chairs \
  || echo "[discovery] TXAuction mirror FAILED — continuing"

# The five deals/ adapters switched on 2026-12-11 (operator decision, Refs #190). They ride
# this EXISTING daily job on purpose: no new paid Render cron. Same three steps as
# TXAuction, one site after the other, every step non-fatal, so one site that fails (or
# answers 403/429 and stops itself) never costs the others or the rows synced above.
# Each site's request budget lives in deals/sites.py (`discover_kw`, `watch_limit`); the
# adapters keep their own pace (3 s, Auctions International 5 s = its robots.txt
# Crawl-delay). Worst case about 20 minutes for those five.
#
# Five more ride the same loop since 2026-12-30 (operator decision). Requests a day per
# site = discover + watch-once (mirror reads the database only), at the adapter's pace:
#   bidrl          3 list pages ("chair" search) + 30 lots =  33 requests x  5 s =  2.8 min
#   rollerauction  1 index + 3 catalogs x 2 pages + 40 lots =  47 requests x  3 s =  2.4 min
#   bookerauction  1 index + 3 catalogs x 2 pages + 40 lots =  47 requests x  3 s =  2.4 min
#   jeffmartin     1 index + 3 catalogs x 2 pages + 20 lots =  27 requests x 10 s =  4.5 min
#   gcsurplus      4 list pages + 40 lots                   =  44 requests x  3 s =  2.2 min
#   michenerallen  1 index + 3 catalogs x 2 pages + 40 lots =  47 requests x  3 s =  2.4 min (2027-01-01)
# = 245 requests, about 18 minutes of waiting. On the four Auctioneer Software sites a
# catalog link that redirects costs one more paced request (6 at most per site), so
# Jeff Martin, the slow one, is 5.5 minutes at worst. Worst case about 43 minutes for all
# eleven. The default list below must equal deals/sites.py `daily_sites()`
# (tests/web/test_sources_live_1230.py fails when it does not).
#
# To leave a site out without a deploy, set DISCOVERY_DAILY_SITES in the cron's
# environment (space-separated keys; "none" = skip them all). The dedicated per-site crons
# of the first five are written, commented out, at the end of render.yaml.
DAILY_SITES="${DISCOVERY_DAILY_SITES:-kbid equipbid auctionsinternational machinerymax macbid bidrl rollerauction bookerauction jeffmartin gcsurplus michenerallen}"
[ "$DAILY_SITES" = "none" ] && DAILY_SITES=""
# `set -f`: the list is split on spaces but never glob-expanded (a "*" in the variable
# would become every file name in the directory). A key is [a-z0-9_]+ or it is skipped.
set -f
for site in $DAILY_SITES; do
  case "$site" in
    *[!a-z0-9_]*) echo "[discovery] SKIPPED site key '$site' (not [a-z0-9_]+)"; continue ;;
  esac
  echo "[discovery] $site discover -> deal_lots"
  python -m deals.cli discover --site "$site" \
    || echo "[discovery] $site discover FAILED — continuing"
  echo "[discovery] $site watch-once"
  python -m deals.cli watch-once --site "$site" \
    || echo "[discovery] $site watch-once FAILED — continuing"
  echo "[discovery] $site mirror -> auction_listings"
  python -m deals.cli mirror-auctions --site "$site" --profile chairs \
    || echo "[discovery] $site mirror FAILED — continuing"
done
set +f

if [ "$staging_rc" -ne 0 ]; then
  echo "[discovery] done, with a FAILED staging block (exit $staging_rc)"
  exit "$staging_rc"
fi
echo "[discovery] done"
