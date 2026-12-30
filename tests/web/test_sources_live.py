"""The five deals/ sources switched on 2026-12-11 (K-BID, Equip-Bid, Auctions International,
MachineryMax, Mac.bid) and GovDeals Canada, on the public site: real name, real link,
no guessed premium, and never a "$" on an amount that is not USD."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation.web import deal_lot_urls, deals_sources, lot_costs, platform_api
from automation.web import public_deals as pd
from deals import listings_bridge, sites
from deals.fees import SITE_BUYER_PREMIUM, FeeModel

ROOT = Path(__file__).resolve().parents[2]
NEW = ("kbid", "equipbid", "auctionsinternational", "machinerymax", "macbid")
NOW = datetime.now(timezone.utc)
FEES = FeeModel()


def _row(site="govdeals", native_id="305/10340/1", currency="USD", bid=120.0, **kw):
    return {"source": site, "native_id": native_id, "asset_id": 305, "account_id": 10340, "auction_id": 1,
            "title": "Lot of 30 laptops", "canonical_category": "computers_electronics",
            "native_category_name": "Computers", "city": "Austin", "state": "TX", "bid_count": 2,
            "current_bid": bid, "currency_code": currency, "end_utc": NOW + timedelta(hours=5),
            "outcome": None, "final_bid": None, "final_bid_count": None, "outcome_complete": False,
            "first_seen_at": NOW, "lat": 30.2, "lng": -97.7, "hero_image_url": None, **kw}


# ── registry ────────────────────────────────────────────────────────────────

def test_five_sources_are_on_and_govdeals_canada_is_not_a_second_sweep():
    on = sites.enabled_sites()
    for key in NEW:
        spec = sites.SITES[key]
        assert key in on and spec.star and spec.star_full_id and spec.host
        # no LLM calls, no photo copies, no relist noise, a bounded daily budget
        assert (spec.classify, spec.archive, spec.relist) == (False, False, False)
        assert spec.discover_kw and spec.watch_limit and spec.watch_limit <= 40
    assert "govdeals_ca" not in on and sites.SITES["govdeals_ca"].enabled is False
    assert len({s.star for s in sites.SITES.values() if s.star}) == len([s for s in sites.SITES.values() if s.star])


def test_platform_site_list_names_only_sources_that_are_switched_on():
    assert platform_api.deal_site_keys()[:5] == ["macbid", "kbid", "equipbid", "auctionsinternational",
                                                 "machinerymax"]        # registry (ordinal) order
    for key in NEW:
        assert platform_api.has_adapter(key) and key not in platform_api.PLANNED_SITES
        assert platform_api.SITES[key][0] == sites.SITES[key].name
    assert not platform_api.deals_backed("govdeals_ca")            # disabled = not a tracked source
    # an adapter file is not a published source: PropertyRoom stays planned, with no count
    rows = [{"source": "propertyroom", "lots": 999, "last_seen": NOW}, {"source": "kbid", "lots": 41, "last_seen": NOW}]
    by = {s["key"]: s for s in platform_api.sites(lambda: rows)}
    assert by["propertyroom"]["status"] == "planned" and by["propertyroom"]["lots"] is None
    assert by["kbid"]["status"] == "live" and by["kbid"]["lots"] == 41
    assert by["macbid"]["status"] == "paused" and by["macbid"]["lots"] == 0     # on, not read yet


def test_a_daily_source_is_live_for_a_day_and_a_half_not_for_two():
    rows = [{"source": "kbid", "lots": 5, "last_seen": NOW - timedelta(hours=30)},
            {"source": "equipbid", "lots": 5, "last_seen": NOW - timedelta(hours=40)},
            {"source": "gsa", "lots": 5, "last_seen": NOW - timedelta(hours=30)}]
    by = {s["key"]: s["status"] for s in platform_api.sites(lambda: rows)}
    assert (by["kbid"], by["equipbid"], by["gsa"]) == ("live", "paused", "paused")


def test_photo_hosts_cover_what_the_adapters_emit():
    for url in ("https://k-img.k-bid.com/a.jpg", "https://d3uhivlqr3f1yq.cloudfront.net/a.jpg",
                "https://dc312twq8p77z.cloudfront.net/a.jpg", "https://media.mac.bid/a.jpg",
                "https://mmaxstorage.blob.core.windows.net/a.jpg"):
        assert deals_sources.safe_photo_url(url) == url, url
    assert deals_sources.safe_photo_url("https://evil.example/a.jpg") is None


# ── star keys (his picks stay hidden) ───────────────────────────────────────

@pytest.mark.parametrize("site,native,key,link", [
    ("kbid", "67695/12", "kb:67695/12", "https://www.k-bid.com/auction/67695/item/12"),
    ("macbid", "104763/1799R", "mb:104763/1799R", "https://www.mac.bid/auction/104763/lot/1799R"),
    ("equipbid", "1678882", "eb:1678882", "https://www.equip-bid.com/item/lot-1678882"),
    ("auctionsinternational", "50432/318599", "ai:50432/318599",
     "https://www.auctionsinternational.com/auction/50432/item/318599/"),
    ("machinerymax", "84837406", "mm:84837406", "https://machinerymax.com/Event/LotDetails/84837406"),
])
def test_star_key_is_the_same_from_the_row_the_link_and_the_mirror(site, native, key, link):
    assert sites.star_key(site, native) == key
    assert sites.star_key_from_link(link) == key
    assert listings_bridge.asset_key(site, native) == key
    assert sites.lot_url({"site": site, "native_id": native}) == link
    assert key in pd.favorite_keys(site=site, native_id=native)


def test_admin_js_builds_the_same_star_keys():
    js = (ROOT / "automation/web/static/admin/auctions.js").read_text()
    for prefix in ("mb", "kb", "eb", "ai", "mm"):
        assert f"`{prefix}:${{m[1]}}" in js, prefix
    shared = (ROOT / "automation/web/static/admin/shared.js").read_text()
    for host in ("k-bid.com", "equip-bid.com", "auctionsinternational.com", "machinerymax.com", "mac.bid"):
        assert host in shared, host


# ── public rows ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("site,native,name,host", [
    ("kbid", "67932/231", "K-BID", "www.k-bid.com"),
    ("macbid", "104948/1060Q", "Mac.bid", "www.mac.bid"),
    ("equipbid", "1707230", "Equip-Bid", "www.equip-bid.com"),
    ("auctionsinternational", "50036/315708", "Auctions International", "www.auctionsinternational.com"),
    ("machinerymax", "84352266", "MachineryMax", "machinerymax.com"),
])
def test_feed_row_carries_the_real_site_link_and_no_guessed_premium(site, native, name, host):
    assert site not in SITE_BUYER_PREMIUM                 # the rate differs per auction
    row = pd.enrich_public(_row(site, native, asset_id=7, account_id=-12, auction_id=0), FEES)
    assert row["source"] == site and row["source_name"] == name
    assert row["url"].startswith(f"https://{host}/") and "govdeals" not in row["url"]
    assert row["current_bid"] == 120.0 and row["landed_cost"] is None and row["unit_landed"] is None
    path = row["viewer_url"]
    assert path and deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (site, native)


def test_a_cad_govdeals_row_is_govdeals_canada_and_has_no_price():
    row = pd.enrich_public(_row(currency="CAD", bid=455.0), FEES)
    assert row["source"] == "govdeals" and row["source_name"] == "GovDeals Canada"
    assert row["url"].startswith("https://www.govdeals.ca/")
    assert row["price_on_source"] is True
    for key in pd.PRICE_KEYS:                             # every one prints with a "$"
        assert row.get(key) is None, key
    usd = pd.enrich_public(_row(), FEES)
    assert usd["source_name"] == "GovDeals" and usd["current_bid"] == 120.0 and usd["landed_cost"]
    assert "govdeals.com" in usd["url"] and not usd.get("price_on_source")


def test_an_unknown_currency_is_never_a_dollar_amount():
    for cur in (None, "", "EUR", "usd "):
        assert pd.usd_only({"current_bid": 5.0, "unit_bid": 1.0, "currency_code": cur})["current_bid"] is None


def test_site_filter_and_price_bound_sql():
    assert pd.site_where("kbid") == (" AND deal_lots.site = %s", ["kbid"])
    assert pd.site_where("govdeals_ca")[1] == ["govdeals", "CAD"]
    sql, args = pd.site_where("govdeals")
    assert "IS DISTINCT FROM" in sql and args == ["govdeals", "CAD"]
    assert pd.site_where(None) == ("", [])
    where, args = pd.build_public_where(max_price=100)
    assert "deal_lots.currency_code = %s" in where and "USD" in args      # a CAD bid is not "under $100"
    where, _ = pd.build_public_where()
    assert "currency_code" not in where
    for key in (*NEW, "govdeals", "txauction", "govdeals_ca"):
        assert pd.govdeals_half(key)
    assert not pd.govdeals_half("gsa")


class _Conn:
    def __init__(self):
        self.seen = []

    def execute(self, sql, params=()):
        self.seen.append(sql)
        rows = []
        if "SELECT site AS value" in sql:
            rows = [{"value": "govdeals", "cad": False, "count": 900}, {"value": "govdeals", "cad": True, "count": 40},
                    {"value": "govdeals", "cad": None, "count": 3}, {"value": "kbid", "cad": False, "count": 49}]
        one = {"tracked": 1, "active": 1, "closed": 0, "no_bid": 0, "states": 1, "since": None, "c": 0}
        return type("Cur", (), {"fetchall": lambda _s: rows, "fetchone": lambda _s: one})()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_facets_list_each_source_and_split_govdeals_canada(monkeypatch):
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(deals_sources, "lots", lambda status="active", now=None: [])
    pd.clear_cache()
    try:
        by = {s["value"]: s for s in pd.fetch_facets()["sites"]}
    finally:
        pd.clear_cache()
    assert by["govdeals"]["count"] == 903 and by["govdeals"]["name"] == "GovDeals"
    assert by["govdeals_ca"] == {"value": "govdeals_ca", "name": "GovDeals Canada", "count": 40}
    assert by["kbid"]["name"] == "K-BID" and by["kbid"]["count"] == 49


# ── every other reader of a deal_lots price ─────────────────────────────────

def test_readers_that_print_a_dollar_sign_ask_for_usd():
    from automation import platform_alerts
    assert "currency_code = 'USD'" in listings_bridge._SELECT        # the mirror writes "$12.00"
    for sql in (platform_alerts.MATCH_SQL, platform_alerts.FEED_SELECT):
        assert pd.USD_BID_SQL in sql
    assert "THEN deal_lots.current_bid END" in pd.USD_BID_SQL and "'USD'" in pd.USD_BID_SQL


def test_saved_page_shows_no_dollar_amount_for_a_cad_lot(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from automation import db
    from automation.web import platform_auth, platform_routes
    end = NOW + timedelta(days=2)
    monkeypatch.setattr(db, "fetch_all", lambda sql, params=None: [
        {"source": "govdeals", "lot_key": "1/2/3", "title": "Snow plow", "current_bid": 455.0,
         "currency_code": "CAD", "end_utc": end, "bid_count": 2, "outcome_complete": False,
         "asset_id": 1, "account_id": 2}])
    monkeypatch.setattr(platform_auth, "maybe_user", lambda request: {
        "user_id": "u1", "email": "a@example.test", "onboarded_at": NOW})
    app = FastAPI()
    app.include_router(platform_routes.router)
    html = TestClient(app).get("/platform/saved").text
    assert "Snow plow" in html and "$455" not in html and "455" not in html
    assert "govdeals.ca" in html


# ── cost block: a stated rate or no line ────────────────────────────────────

def test_premium_line_only_from_a_rate_the_auction_states():
    assert lot_costs.estimate("kbid", 100.0)["known"] is False            # no rate on file: no line
    assert lot_costs.estimate("macbid", 100.0)["total"] is None
    assert lot_costs.stated_pct("machinerymax", "18") == pytest.approx(0.18)
    assert lot_costs.stated_pct("auctionsinternational", 10) == pytest.approx(0.10)
    for bad in (None, "", "abc", "-1", "80"):
        assert lot_costs.stated_pct("machinerymax", bad) is None
    assert lot_costs.stated_pct("kbid", "13") is None                     # not a source that stores one
    est = lot_costs.estimate("machinerymax", 1000.0, lot_pct=0.18)
    assert est["known"] and est["stated"] and est["premium"] == pytest.approx(180.0)
    assert est["total"] == pytest.approx(1180.0)
    assert "stated" not in lot_costs.estimate("govdeals", 100.0)


def test_flip_score_skips_sites_with_no_premium_on_file():
    from automation.web import flip_top
    assert frozenset(NEW) <= flip_top.NO_SITE_PREMIUM       # the whole set: test_sources_live_1230.py
    assert not flip_top.NO_SITE_PREMIUM & set(SITE_BUYER_PREMIUM)


# ── scheduling: the existing daily job, no new paid cron ────────────────────

def test_daily_job_runs_every_new_source_and_render_has_no_new_cron():
    import yaml
    sh = (ROOT / "scripts/run_discovery.sh").read_text()
    m = re.search(r'DAILY_SITES="\$\{DISCOVERY_DAILY_SITES:-([a-z ]+)\}"', sh)
    assert m and set(NEW) <= set(m.group(1).split())        # five more since 2026-12-30
    loop = sh.split("for site in $DAILY_SITES; do", 1)[1].split("done", 1)[0]
    for step in ("discover --site", "watch-once --site", "mirror-auctions --site"):
        assert step in loop
    assert loop.count("|| echo") == 3                      # one site failing never stops the others
    text = (ROOT / "render.yaml").read_text()
    names = [s["name"] for s in yaml.safe_load(text)["services"]]
    assert not [n for n in names if any(k in n for k in NEW)]
    assert "NOT CREATED. COSTS MONEY. THE OPERATOR TURNS THEM ON." in text
    for key in NEW:
        assert f"#   name: deals-{key}-discover" in text and f"#   name: deals-{key}-watch" in text


@pytest.mark.parametrize("site", ["kbid", "equipbid", "auctionsinternational", "machinerymax",
                                  "macbid", "txauction", "govdeals_ca", "allsurplus"])
def test_the_feed_route_accepts_every_published_site(site):
    """Live 2026-12-11: /deals/api/lots?site=kbid answered 400, the route checked an old list."""
    import importlib
    web_app = importlib.import_module("automation.web.app")   # the package exports the FastAPI object under the same name
    assert web_app._public_site(site) == site


def test_the_feed_route_still_refuses_an_unknown_site():
    from fastapi import HTTPException
    import importlib
    web_app = importlib.import_module("automation.web.app")   # the package exports the FastAPI object under the same name
    with pytest.raises(HTTPException) as e:
        web_app._public_site("not-a-site")
    assert e.value.status_code == 400
