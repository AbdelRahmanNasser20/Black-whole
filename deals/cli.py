# deals/cli.py
import argparse
import os
from datetime import date, datetime
from deals import sites
from deals import profiles as _profiles
from deals.discover import run_discovery
from deals.watch import poll_once
from deals.digest import send_daily_digest
from deals.fees import fee_model_from_env
from deals.store import init_schema

FURNITURE = ["372","47B","47C","47A","46","47D","28E","266"]
AV_EQUIPMENT = ["22"]              # projectors, screens, sound gear
# resale-vetted verticals (2026-07-03) — see deals/categories.py for the canonical mapping
TOOLS      = ["90","249","375","28I","153","159"]   # tools, power tools, generators, compressors
KITCHEN    = ["287","21","632","631","630","25U"]   # commercial food service + kitchen
COMPUTERS  = ["219","217","218","29","291","220"]   # laptops, desktops, tablets, parts, monitors
RADIOS     = ["28","28S"]                           # two-way radios / comms
LAB        = ["57","57M"]                           # laboratory / test equipment
MEDICAL    = ["67","301"]                           # Class I medical + hospital
FITNESS    = ["147","208"]                          # exercise + fitness/rec
MUSIC      = ["70"]                                 # school-band instruments
LAWN       = ["71","373"]                           # mowing + parks/grounds
DEFAULT_CATEGORIES = (FURNITURE + AV_EQUIPMENT + TOOLS + KITCHEN + COMPUTERS
                      + RADIOS + LAB + MEDICAL + FITNESS + MUSIC + LAWN)

def sweep_categories(arg: str | None, env: dict) -> list[str]:
    """Resolve which categories to sweep. 'all' (arg or env) = whole site,
    which the maestro API expresses as an empty categoryIds string."""
    raw = arg if arg is not None else env.get("DEALS_SWEEP_CATEGORIES", "")
    if raw.strip().lower() == "all":
        return [""]
    if raw.strip():
        return [c.strip() for c in raw.split(",") if c.strip()]
    return DEFAULT_CATEGORIES

# Sites whose adapter actually filters by a native category id (the maestro
# API). Every other adapter ignores `category_ids`, so sweeping it once per id
# would just repeat the same search N times.
CATEGORY_SITES = ("govdeals", "allsurplus")

def site_categories(site: str, cats: list[str]) -> list[str]:
    return cats if site in CATEGORY_SITES else [""]

def discover_budget(site: str, max_pages: int | None) -> dict:
    """discover() keyword arguments for one site: its budget from deals/sites.py,
    with an explicit --max-pages on top. No budget and no flag = 60 pages."""
    kw = sites.discover_kwargs(site)
    if max_pages is not None:
        kw["max_pages"] = max_pages
    kw.setdefault("max_pages", 60)
    return kw

def profile_arg(p):
    """--profile <slug>: a research_profiles row (deals/profiles.py). Unset
    (and no DEALS_PROFILE env) = today's chairs-shaped behaviour."""
    p.add_argument("--profile", default=os.environ.get("DEALS_PROFILE") or None,
                   help="research profile slug (research_profiles); env DEALS_PROFILE")

def resolve_profile(slug):
    return _profiles.resolve(slug) if slug else None

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover")
    d.add_argument("--categories", default=None)
    d.add_argument("--max-pages", type=int, default=None,
                   help="pages per sweep (default: the site's own budget in deals/sites.py, else 60)")
    d.add_argument("--site", default="govdeals", choices=list(sites.SITES) + ["all"])
    d.add_argument("--dry-run", action="store_true",
                   help="print Lots (full_key, title, bid, close) — never writes the store")
    d.add_argument("--limit", type=int, default=None, help="dry-run only: stop after N lots")
    profile_arg(d)
    ar = sub.add_parser("archive-active",
                        help="backfill image archives for active lots before their listings expire")
    ar.add_argument("--limit", type=int, default=100)
    ar.add_argument("--max-mb", type=float, default=200.0)
    ar.add_argument("--zero-bid-only", action="store_true")
    tb = sub.add_parser("track-bidders",
                        help="sample who is leading the lots we care about (GovDeals bidbox)")
    tb.add_argument("--favorites", action="store_true",
                    help="only the lots starred on the Auctions tab")
    tb.add_argument("--category", default="seating_furniture",
                    help="canonical category to sample; 'all' for no filter")
    tb.add_argument("--title-like", default=None, help="extra title filter, e.g. 'chair'")
    tb.add_argument("--ending-within", type=int, default=None,
                    help="only lots closing within N hours (where lead changes are unrecoverable)")
    tb.add_argument("--min-bids", type=int, default=0,
                    help="only lots with at least N bids (an un-bid lot has no bidder to name)")
    tb.add_argument("--limit", type=int, default=100)
    profile_arg(tb)
    tk = sub.add_parser("track", help="tracking list: follow chosen lots through their close")
    tks = tk.add_subparsers(dest="track_cmd", required=True)
    tka = tks.add_parser("add", help="add a lot by URL or asset/account")
    tka.add_argument("ref")
    tka.add_argument("--label", default="default", help="list name, e.g. 'banquet chairs'")
    tka.add_argument("--note", default=None)
    tkr = tks.add_parser("remove")
    tkr.add_argument("ref")
    tks.add_parser("list")
    tks.add_parser("sync", help="one poll pass over due tracked lots (the web app does this itself)")
    tkh = tks.add_parser("history", help="bid timeline + bidders for one lot")
    tkh.add_argument("ref")
    bc = sub.add_parser("backfill-classify",
                        help="fill in lots the str.format bug left unclassified")
    bc.add_argument("--limit", type=int, default=450)
    bc.add_argument("--rpm", type=int, default=18)
    bc.add_argument("--reset-fakes", action="store_true",
                    help="blank the provably-fake other/0.0 rows, then exit")
    rawa = sub.add_parser("archive-raw",
                    help="cold-store closed lots' raw blob to R2, then null it in Postgres")
    # 6000 x ~2.7 KB ~= 16 MB per object: one HTTP PUT, and small enough that a
    # failed run wastes little. Pending is state-defined, so this is cron-safe
    # forever -- a drained backlog prints "nothing pending" and exits 0.
    rawa.add_argument("--limit", type=int, default=6000)
    rawa.add_argument("--lag-hours", type=int, default=48,
                    help="skip lots touched recently; absorbs anti-snipe re-sweeps")
    rawa.add_argument("--no-null", action="store_true",
                    help="export and verify only; leave raw in place")
    lv = sub.add_parser("live", help="GovDeals: fresh bids on every lot that closes within the hour")
    lv.add_argument("--for", dest="seconds", type=float, default=0,
                    help="keep sweeping this many seconds (default 0 = one sweep)")
    lv.add_argument("--interval", type=float, default=60.0,
                    help="seconds between sweeps; keep it under the 3-minute extension")
    wo = sub.add_parser("watch-once"); profile_arg(wo)
    wo.add_argument("--site", default="govdeals", choices=list(sites.SITES),
                    help="poll one site's due lots (default govdeals — the 20-min Render cron)")
    wo.add_argument("--limit", type=int, default=None,
                    help="lots re-read this pass, soonest close first (default: the site's "
                         "watch_limit in deals/sites.py, else DEALS_WATCH_MAX_PER_RUN)")
    ma = sub.add_parser("mirror-auctions",
                        help="copy a foreign site's live profile-matching deal_lots into "
                             "auction_listings (the Auctions tab's table)")
    ma.add_argument("--site", default="txauction", choices=list(sites.SITES))
    ma.add_argument("--dry-run", action="store_true", help="print the rows, write nothing, no LLM")
    profile_arg(ma)
    sub.add_parser("backfill-outcomes")
    sub.add_parser("analyze")
    dg = sub.add_parser("digest"); profile_arg(dg)
    sub.add_parser("rank")
    sub.add_parser("saved-search-alerts",
                   help="run the saved-search alert sweep once (manual test path)")
    ds = sub.add_parser("distress-sync",
                        help="bankruptcy (CourtListener) + WARN closure leads → distress_cases")
    ds.add_argument("--since", default=None, help="filed_after YYYY-MM-DD (default: 30 days ago)")
    ds.add_argument("--dry-run", action="store_true",
                    help="print the rows it would upsert; never writes the DB or Telegram")
    ds.add_argument("--no-warn", action="store_true", help="skip the laborcurrent WARN feed")
    ds.add_argument("--max-docket-entries", type=int, default=0,
                    help="scan up to N dockets' entries for sale notices (needs COURTLISTENER_TOKEN)")
    ds.add_argument("--max-pages", type=int, default=5, help="search pages (20 hits each)")
    ds.add_argument("--no-petitions", action="store_true",
                    help="skip petition PDF downloads (NAICS / ZIP enrichment)")
    sub.add_parser("init-schema")
    ch = sub.add_parser("chairs",
                        help="operator chairs feed: live seating lots with qty >= N, every source, ranked $/chair")
    ch.add_argument("--min-qty", type=int, default=50)
    ch.add_argument("--site", default=None, help="one source (govdeals, gsa, purple_wave, ...)")
    ch.add_argument("--state", default=None, help="two-letter state")
    ch.add_argument("--ending", type=float, default=None, help="only lots closing within N hours")
    ch.add_argument("--sort", default="unit_bid", choices=["unit_bid", "ends", "quantity", "bid"])
    ch.add_argument("--limit", type=int, default=None, help="print at most N rows")
    ch.add_argument("--json", action="store_true", help="JSON instead of a table")
    ft = sub.add_parser("flip-top",
                        help="read-only: the welcome page's top deals (bid against similar closed lots, no LLM)")
    ft.add_argument("--limit", type=int, default=10)
    ft.add_argument("--json", action="store_true", help="JSON instead of a table")
    a = ap.parse_args()
    if a.cmd == "flip-top":     # read-only; same read the web process memoises
        return run_flip_top(a)
    if a.cmd == "chairs":       # read-only; dispatched before the GovDeals adapter (its --site is any source)
        return run_chairs(a)
    prof = resolve_profile(getattr(a, "profile", None))
    pw = _profiles.deal_lots_where(prof) if prof else None
    # discover / watch-once / mirror-auctions pick per --site; the rest are GovDeals-only
    adapter = sites.get_adapter(getattr(a, "site", None) or "govdeals") \
        if getattr(a, "site", "govdeals") != "all" else None
    if a.cmd == "init-schema":
        init_schema(); print("schema ready")
    elif a.cmd == "discover":
        # explicit --categories always wins; else the profile's native ids; else the sweep default
        cats = (list(prof.native_category_ids)
                if prof and prof.native_category_ids and a.categories is None
                else sweep_categories(a.categories, os.environ))
        pred = (lambda lot: _profiles.matches(prof, lot.title, lot.description)) if prof else None
        for key in (sites.enabled_sites() if a.site == "all" else [a.site]):
            if a.dry_run:
                # onboarding verification path: bypass run_discovery entirely,
                # so nothing (store, classify, relist) can touch prod
                from deals.models import full_key
                n = 0
                for lot in sites.get_adapter(key).discover(**discover_budget(key, a.max_pages)):
                    print(f"{full_key(lot)}\t{lot.title[:60]}\t"
                          f"${lot.current_bid:.2f} ({lot.bid_count} bids)\t{lot.end_utc.isoformat()}")
                    n += 1
                    if a.limit and n >= a.limit:
                        break
                print(f"[dry-run] {key}: {n} lot(s), nothing written")
                continue
            spec = sites.SITES[key]
            rep = run_discovery(sites.get_adapter(key), categories=site_categories(key, cats),
                                classify=spec.classify, archive_candidates=spec.archive,
                                relist_scan=spec.relist,
                                discover_kwargs=discover_budget(key, a.max_pages),
                                archive_predicate=pred)
            print(f"[{key}] {rep}" if a.site == "all" else rep)
    elif a.cmd == "archive-active":
        from deals.archive import archive_active
        print(archive_active(adapter, limit=a.limit, max_mb=a.max_mb,
                             zero_bid_only=a.zero_bid_only))
    elif a.cmd == "track-bidders":
        from deals import bidders, store
        if a.favorites:
            keys = bidders.favorite_targets(adapter)
        else:
            # with a profile, the profile is the filter: drop the seating default
            keys = store.bidder_targets(
                limit=a.limit,
                category=(None if (a.category == "all" or prof) else a.category),
                title_like=a.title_like, ending_within_hours=a.ending_within,
                min_bids=a.min_bids, extra_where=pw)
        print(f"sampling {len(keys)} lots")
        print(bidders.track_bidders(adapter, keys))
    elif a.cmd == "track":
        from deals import tracking, tracking_store
        if a.track_cmd == "add":
            row = tracking.add_tracked(adapter, a.ref, label=a.label, note=a.note)
            print(f"tracking {row['asset_id']}/{row['account_id']} [{row['label']}] "
                  f"auction={row['auction_id']} {row['title'] or ''}")
        elif a.track_cmd == "remove":
            pair = tracking.parse_lot_ref(a.ref)
            print("removed" if pair and tracking_store.delete(*pair) else "not tracked")
        elif a.track_cmd == "list":
            for r in tracking.landed_costs(tracking_store.list_all()):
                c = r["cost"]
                cost = ""
                if c["total"]:
                    est = "" if c["basis"] == "exact" else " (est)"
                    per = f" · ${c['per_chair']:,.2f}/chair" if c["per_chair"] else ""
                    cost = f"  qty {c['qty'] or '?'} · all-in ${c['total']:,.2f}{est}{per}"
                state = (f"CLOSED ${r['final_bid'] or 0:,.2f} / {r['final_bid_count'] or 0} bids "
                         f"→ {r['final_bidder_username'] or '—'}" if r["closed_at"]
                         else f"${r['current_bid'] or 0:,.2f} / {r['bid_count'] or 0} bids "
                              f"high={r['high_bidder_username'] or '—'} "
                              f"ends={r['end_utc'].isoformat() if r['end_utc'] else '?'}")
                print(f"[{r['label']}] {r['asset_id']}/{r['account_id']}  {state}{cost}  {r['title'] or ''}")
        elif a.track_cmd == "sync":
            print(f"adopted {tracking.adopt_favorites(adapter, verbose=True)} favorite(s)")
            print(tracking.sync_tracked(adapter))
            print(f"filled costs on {tracking.fill_missing_costs(adapter, limit=100, verbose=True)} closed lot(s)")
        elif a.track_cmd == "history":
            pair = tracking.parse_lot_ref(a.ref)
            if not pair:
                raise SystemExit(f"not a lot ref: {a.ref}")
            rows = tracking_store.history(*pair)
            for o in rows:
                print(f"{o['observed_at'].isoformat(timespec='minutes')}  auction {o['auction_id']}  "
                      f"{o['bid_count']:>3} bids  ${float(o['current_bid']):>9,.2f}  "
                      f"{o['high_bidder_username'] or '—'} ({o['high_bidder'] or '—'})")
            print("bidders:")
            for b in tracking.bidder_summary(rows):
                print(f"  {b['handle'] or '—'} ({b['bidder_id']})  led {b['times_led']}x  "
                      f"max ${b['max_bid'] or 0:,.2f}")
    elif a.cmd == "backfill-classify":
        from deals.backfill_classify import run as run_backfill_classify
        print(run_backfill_classify(limit=a.limit, rpm=a.rpm, reset=a.reset_fakes))
    elif a.cmd == "archive-raw":
        from deals.raw_archive import run_archive_raw
        print(run_archive_raw(limit=a.limit, lag_hours=a.lag_hours,
                              null_after=not a.no_null))
    elif a.cmd == "live":
        from deals import live
        live.run(adapter, seconds=a.seconds, interval=a.interval)
    elif a.cmd == "watch-once":
        limit = a.limit if a.limit is not None else sites.SITES[a.site].watch_limit
        if limit is not None:       # one request per lot: a daily pass must stay inside its budget
            os.environ["DEALS_WATCH_MAX_PER_RUN"] = str(max(1, limit))
        print(poll_once(adapter, datetime.now().astimezone(), extra_where=pw, site=a.site))
    elif a.cmd == "mirror-auctions":
        from deals.listings_bridge import mirror
        print(mirror(a.site, prof or _profiles.resolve(None), dry_run=a.dry_run))
    elif a.cmd == "backfill-outcomes":
        from deals.backfill import run_backfill
        print(f"closed {run_backfill()} lots")
    elif a.cmd == "analyze":
        from deals.analyze import run_analysis
        print(run_analysis())
    elif a.cmd == "digest":
        ok, err = send_daily_digest(fee_model_from_env(), profile=prof)
        print("digest sent" if ok else f"digest failed: {err}")
    elif a.cmd == "rank":
        from deals.rank import run_rank
        print(f"ranked {run_rank()} verdicts")
    elif a.cmd == "saved-search-alerts":
        from deals.saved_search_alerts import run_saved_search_alerts
        print(f"sent {run_saved_search_alerts()} alert(s)")
    elif a.cmd == "distress-sync":
        from deals import distress
        since = date.fromisoformat(a.since) if a.since else None
        try:
            print(distress.run_sync(since=since, dry_run=a.dry_run, warn=not a.no_warn,
                                    max_docket_entries=a.max_docket_entries, max_pages=a.max_pages,
                                    petitions=not a.no_petitions))
        except distress.DistressUnavailable as e:
            raise SystemExit(f"distress-sync failed: {e}")

def run_flip_top(a) -> int:
    import json
    from automation.web import flip_top
    data = flip_top.compute(limit=a.limit)
    if a.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"live lots read {data['scanned']}, scored {data['scored']}, shown {len(data['lots'])}")
    for c in data["lots"]:
        print(f"{c['score']:>3}  ${c['bid']:>9,.0f} bid ({c['bid_count']:>2})  comp ${c['comp_value']:>9,.0f} "
              f"x{c['comp_count']:<2}  {c['ends'][:16]}Z  {c['title'][:60]}")
    return 0


def run_chairs(a, out=None) -> int:
    """`deals.cli chairs` — twin of GET /api/deals/chairs (same chairs_feed.fetch)."""
    import json
    import sys
    from automation.web import chairs_feed, lot_pages
    out = out or sys.stdout
    if a.site and a.site not in lot_pages.SOURCE_NAMES:
        raise SystemExit(f"unknown site {a.site!r}; one of {sorted(lot_pages.SOURCE_NAMES)}")
    res = chairs_feed.fetch(min_qty=a.min_qty, site=a.site, state=a.state,
                            ending_within=a.ending, sort=a.sort)
    rows = res["rows"][:a.limit] if a.limit else res["rows"]
    if a.json:
        json.dump({**res, "rows": rows}, out, default=str, indent=2)
        out.write("\n")
        return 0

    def money(v):
        return "—" if v is None else f"${float(v):,.2f}"

    for e in res["errors"]:
        out.write(f"WARNING {e}\n")
    out.write(f"{res['total']} live seating lot(s) with qty >= {res['min_qty']} "
              f"(sort {res['sort']}): {res['sites']}\n")
    for i, r in enumerate(rows, 1):
        end = r["end_utc"].isoformat(timespec="minutes") if r["end_utc"] else "?"
        place = ", ".join(x for x in (r["city"], r["state"]) if x) or "?"
        pick = " *" if r["operator_pick"] else ""
        out.write(f"{i:>3}. {money(r['unit_bid']):>9}/ea  qty {r['quantity'] or '?':>5} "
                  f"({r['quantity_source']})  bid {money(r['current_bid'])} x{r['bid_count'] or 0}  "
                  f"ends {end}  [{r['source']}] {place}{pick}\n"
                  f"      {r['title']}\n      {r['url'] or ''}\n")
    return 0


if __name__ == "__main__":
    main()
