"""The five deals/ sources switched on 2026-12-30 (BidRL, Roller Auctions, Booker Auction,
Jeff Martin Auctioneers, GCSurplus) on the public site, and the rule that makes the next
one cheap: the web layer reads its site lists from the registry (deals/sites.py).

GCSurplus is priced in CAD: tests/web/test_cad_lots.py holds the money rules."""
import importlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation import auctions_supabase
from automation.web import deal_lot_urls, deals_sources, flip_top, last_call, lot_costs, lot_pages, platform_api
from automation.web import public_deals as pd
from deals import listings_bridge, sites
from deals.adapters import auctioneersoftware as asw
from deals.adapters import bidrl, gcsurplus
from deals.fees import SITE_BUYER_PREMIUM, FeeModel

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests/deals/fixtures"
OLD = ("macbid", "kbid", "equipbid", "auctionsinternational", "machinerymax")
NEW = ("bidrl", "rollerauction", "bookerauction", "jeffmartin", "gcsurplus")
LATER = ("michenerallen",)                  # switched on after 2026-12-30
KIND = {"bidrl": "commercial", "rollerauction": "commercial", "bookerauction": "commercial",
        "jeffmartin": "commercial", "gcsurplus": "government"}
NOW = datetime.now(timezone.utc)
FEES = FeeModel()


def _row(site, native_id, currency="USD", bid=120.0, **kw):
    return {"source": site, "native_id": native_id, "asset_id": 7, "account_id": -sites.SITES[site].ordinal,
            "auction_id": 0, "title": "Lot of 30 laptops", "canonical_category": "computers_electronics",
            "native_category_name": "Computers", "city": "Denver", "state": "CO", "bid_count": 2,
            "current_bid": bid, "currency_code": currency, "end_utc": NOW + timedelta(hours=5),
            "outcome": None, "final_bid": None, "final_bid_count": None, "outcome_complete": False,
            "first_seen_at": NOW, "lat": 39.7, "lng": -104.9, "hero_image_url": None, **kw}


def _fixture_lots(site) -> list:
    """Real lots from the site's saved pages, through its own adapter code."""
    if site == "bidrl":
        _t, _p, recs = bidrl.parse_items_page(json.loads((FIX / "bidrl/getitems_keyword_chair.json").read_text()))
        return [bidrl.record_to_lot(r) for r in recs]
    if site == "gcsurplus":
        return [gcsurplus.row_to_lot(r) for r in gcsurplus.parse_listing(
            (FIX / "gcsurplus/listing_page.html").read_text())["rows"]]
    page = {"rollerauction": "catalog_closed_page6.html", "bookerauction": "catalog_closed.html",
            "jeffmartin": "catalog_live.html"}[site]
    _total, cards = asw.parse_catalog((FIX / site / page).read_text())
    return [asw.card_to_lot(c, tenant=asw.TENANTS[site]) for c in cards]


# ── registry ────────────────────────────────────────────────────────────────

def test_the_five_are_on_with_a_small_daily_budget():
    on = sites.enabled_sites()
    for key in NEW:
        spec = sites.SITES[key]
        assert key in on and spec.star and spec.host and spec.kind == KIND[key]
        assert (spec.classify, spec.archive, spec.relist) == (False, False, False)
        assert spec.discover_kw and spec.watch_limit and spec.watch_limit <= 40
    assert sites.SITES["jeffmartin"].watch_limit == 20                 # 10 s a request
    assert "govdeals_ca" not in on                                     # still not a second sweep
    assert [k for k, s in sites.SITES.items() if s.links_only] == ["bookerauction"]


def test_wired_sites_are_the_registry_rows_with_a_kind_in_ordinal_order():
    assert sites.wired_sites() == (*OLD, "bidrl", "rollerauction", "bookerauction", "jeffmartin", "gcsurplus", *LATER)
    assert sites.daily_sites() == list(sites.wired_sites())            # every wired site is on today
    for key in ("govdeals", "allsurplus", "txauction", "publicsurplus", "govdeals_ca"):
        assert key not in sites.wired_sites()


# ── the lists that used to be hand-written tuples come from the registry ────

def test_web_lists_are_derived_from_the_registry():
    wired = sites.wired_sites()
    assert lot_pages._NEW_DEAL_SITES == wired
    assert lot_pages.DEAL_LOT_SITES == ("govdeals", "allsurplus", "txauction", *sites.daily_sites())
    assert flip_top.NO_SITE_PREMIUM == frozenset(wired)
    assert not flip_top.NO_SITE_PREMIUM & set(SITE_BUYER_PREMIUM)      # never a guessed premium
    assert platform_api.deal_site_keys() == sites.daily_sites()
    web_app = importlib.import_module("automation.web.app")
    for key in wired:
        spec = sites.SITES[key]
        assert lot_pages.SOURCE_NAMES[key] == spec.name
        assert platform_api.SITES[key] == (spec.name, spec.kind)
        assert key not in platform_api.PLANNED_SITES
        assert web_app._PLATFORM_SOURCE_NAMES[key] == spec.name
        token = deal_lot_urls.TOKENS[key]
        assert token.isalnum() and deal_lot_urls.SOURCES[token] == key
        assert auctions_supabase.SOURCE_NAMES[spec.star] == spec.name
        assert auctions_supabase.source_of_link(f"https://www.{spec.host}/x") == spec.star
        assert spec.star in auctions_supabase.SOURCES and spec.star in web_app.AUCTION_SOURCES
        assert web_app._public_site(key) == key                        # /deals/api/lots?site=<key>
    assert deal_lot_urls.TOKENS["auctionsinternational"] == "auctionsintl"      # a published URL never moves
    assert len(set(deal_lot_urls.TOKENS.values())) == len(deal_lot_urls.TOKENS)


def test_a_site_with_no_adapter_file_of_its_own_is_still_a_tracked_source():
    # rollerauction / bookerauction / jeffmartin share deals/adapters/auctioneersoftware.py
    rows = [{"source": "rollerauction", "lots": 12, "last_seen": NOW - timedelta(hours=30)},
            {"source": "bidrl", "lots": 139, "last_seen": NOW - timedelta(hours=40)}]
    by = {s["key"]: s for s in platform_api.sites(lambda: rows)}
    assert (by["rollerauction"]["status"], by["rollerauction"]["lots"], by["rollerauction"]["kind"]) == \
        ("live", 12, "commercial")
    # the count is what is stored (BidRL = its `chair` search only), never a claim of the whole site
    assert (by["bidrl"]["status"], by["bidrl"]["lots"]) == ("paused", 139)
    assert (by["bookerauction"]["status"], by["bookerauction"]["lots"]) == ("paused", 0)   # no open lot yet
    assert by["gcsurplus"]["kind"] == "government" and by["jeffmartin"]["status"] == "paused"


# ── the lists that are still by hand stay in step with the registry ─────────

def test_admin_js_and_the_auctions_tab_know_every_star_prefix():
    shared = (ROOT / "automation/web/static/admin/shared.js").read_text()
    auctions = (ROOT / "automation/web/static/admin/auctions.js").read_text()
    ldb = (ROOT / "automation/web/static/admin/listings_db.js").read_text()
    index = (ROOT / "automation/web/templates/index.html").read_text()
    for key in sites.wired_sites():
        spec = sites.SITES[key]
        assert f"['{spec.star}', '{spec.host}']" in shared, key
        assert re.search(rf"\b{spec.star}: '", shared), key
        assert f"`{spec.star}:${{m[" in auctions, key
        assert f"'{spec.star}'" in ldb, key
        assert f'data-value="{spec.star}"' in index, key


def test_daily_job_default_is_the_registry_and_render_has_no_new_cron():
    import yaml
    sh = (ROOT / "scripts/run_discovery.sh").read_text()
    m = re.search(r'DAILY_SITES="\$\{DISCOVERY_DAILY_SITES:-([a-z ]+)\}"', sh)
    assert m and m.group(1).split() == ["kbid", "equipbid", "auctionsinternational", "machinerymax", "macbid", *NEW, *LATER]
    assert set(m.group(1).split()) == set(sites.daily_sites())
    names = [s["name"] for s in yaml.safe_load((ROOT / "render.yaml").read_text())["services"]]
    assert not [n for n in names if any(k in n for k in NEW)]


def test_onboarding_doc_lists_every_by_hand_place():
    doc = (ROOT / "deals/adapters/ONBOARDING.md").read_text()
    for place in ("deals/sites.py", "scripts/run_discovery.sh", "deals_sources.py", "shared.js", "auctions.js",
                  "listings_db.js", "index.html", "lot_costs.py", "test_sources_live_1230.py"):
        assert place in doc, place


# ── star keys (his picks stay hidden) ───────────────────────────────────────

@pytest.mark.parametrize("site,native,key,link", [
    ("bidrl", "193632/26198248", "br:193632/26198248", "https://www.bidrl.com/auction/193632/item/26198248/"),
    ("rollerauction", "25098/631346", "ra:631346", "https://bid.rollerauction.com/auctions/25098/lot/631346"),
    ("bookerauction", "10189/78527", "ba:78527", "https://www.bookerauction.co/auctions/10189/lot/78527"),
    ("jeffmartin", "501/9001", "jm:9001", "https://www.jeffmartinauctioneers.com/auctions/501/lot/9001"),
    ("gcsurplus", "621451/783749", "gc:621451/783749",
     "https://gcsurplus.ca/mn-eng.cfm?snc=wfsav&sc=enc-bid&scn=621451&lcn=783749&lct=L&srchtype=&lci=&str=1"
     "&lotnf=1&frmsr=1&sf=ferm-clos&saleType=A"),
])
def test_star_key_is_the_same_from_the_row_the_link_and_the_mirror(site, native, key, link):
    assert sites.lot_url({"site": site, "native_id": native}) == link
    assert sites.star_key(site, native) == key
    assert sites.star_key_from_link(link) == key
    assert listings_bridge.asset_key(site, native) == key
    assert key in pd.favorite_keys(site=site, native_id=native)


# ── public rows ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("site", NEW)
def test_a_real_fixture_lot_becomes_a_feed_row_with_the_real_site_and_link(site):
    lot = _fixture_lots(site)[0]
    spec = sites.SITES[site]
    row = pd.enrich_public(_row(site, lot.native_id, currency=lot.currency_code, bid=lot.current_bid,
                                title=lot.title, city=lot.city, state=lot.state,
                                hero_image_url=lot.hero_image_url), FEES)
    assert (row["source"], row["source_name"]) == (site, spec.name)
    assert row["url"] == sites.lot_url(lot) and spec.host in row["url"] and "govdeals" not in row["url"]
    assert site not in SITE_BUYER_PREMIUM and row["landed_cost"] is None and row["unit_landed"] is None
    path = row["viewer_url"]
    assert path and deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (site, lot.native_id)
    assert lot_pages._source_url(site, lot.native_id) == row["url"]
    if site != "gcsurplus":
        assert lot.currency_code == "USD" and row["current_bid"] == lot.current_bid
        assert not row.get("price_on_source")


def test_the_feed_and_lot_page_take_part_for_each_new_site():
    for key in NEW:
        assert pd.govdeals_half(key) and key in pd.deal_lot_sites() and key in lot_pages.DEAL_LOT_SITES
        assert pd.site_where(key) == (" AND deal_lots.site = %s", [key])


# ── photos: the site's own link, or none ────────────────────────────────────

@pytest.mark.parametrize("site,host", [
    ("bidrl", "d3ugkdpeq35ojy.cloudfront.net"), ("rollerauction", "d3j17a2r8lnfte.cloudfront.net"),
    ("jeffmartin", "jeffmartininc.s3.us-east-1.amazonaws.com"), ("gcsurplus", "gcsurplus.ca"),
])
def test_photo_hosts_cover_what_the_adapters_emit(site, host):
    heroes = [l.hero_image_url for l in _fixture_lots(site) if l.hero_image_url]
    assert heroes
    for url in heroes:
        assert url.startswith(f"https://{host}/"), url
        assert deals_sources.deal_photo_url(site, url) == url


def test_photo_allow_list_is_exact_for_the_new_hosts():
    for url in ("https://other-bucket.s3.us-east-1.amazonaws.com/a.jpg",
                "https://s3.us-east-1.amazonaws.com/jeffmartininc/a.jpg",
                "https://jeffmartininc.s3.us-east-1.amazonaws.com.evil.example/a.jpg",
                "https://gcsurplus.ca.evil.example/a.jpg", "http://gcsurplus.ca/ic-ci/images/1.jpg"):
        assert deals_sources.safe_photo_url(url) is None, url
    assert "amazonaws.com" not in deals_sources.PHOTO_HOSTS and "s3.us-east-1.amazonaws.com" not in deals_sources.PHOTO_HOSTS


def test_booker_never_shows_a_photo_on_any_public_reader():
    heroes = [l.hero_image_url for l in _fixture_lots("bookerauction") if l.hero_image_url]
    assert heroes and deals_sources.safe_photo_url(heroes[0])          # the host itself is on the allow-list
    for url in heroes:
        assert deals_sources.deal_photo_url("bookerauction", url) is None
    hero = heroes[0]
    row = pd.enrich_public(_row("bookerauction", "10189/78527", hero_image_url=hero), FEES)
    assert row["photo_url"] is None
    lc = last_call._from_deal_lot({"site": "bookerauction", "native_id": "10189/78527", "title": "Disk",
                                   "currency_code": "USD", "opening_bid": 5, "hero_image_url": hero,
                                   "closed_at": NOW})
    assert lc["photo_url"] is None and lc["source_name"] == "Booker Auction"
    card = flip_top._card({"site": "bookerauction", "native_id": "10189/78527", "title": "Disk", "city": "Eltopia",
                           "state": "WA", "current_bid": 5, "bid_count": 1, "end_utc": NOW,
                           "hero_image_url": hero},
                          type("R", (), dict(score=1, comp_value=10.0, comp_count=3, cost=5.0))(), True)
    assert card["photo_url"] is None
    # the same row from a site that allows it keeps its photo
    assert pd.enrich_public(_row("rollerauction", "25098/631346", hero_image_url=hero), FEES)["photo_url"] == hero


def test_pins_carry_no_booker_photo(monkeypatch):
    hero = "https://d3j17a2r8lnfte.cloudfront.net/bkr2/a.jpg"
    rows = [{**_row(s, n), "site": s, "hero_image_url": hero}
            for s, n in (("bookerauction", "10189/78527"), ("rollerauction", "25098/631346"))]
    for r in rows:
        r.pop("source")
    monkeypatch.setattr(pd.db, "fetch_all", lambda sql, params=(): [dict(r) for r in rows])
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    pd.clear_cache()
    try:
        by = {p["source"]: p for p in pd.fetch_pins()["points"]}
    finally:
        pd.clear_cache()
    assert by["bookerauction"]["photo_url"] is None and by["rollerauction"]["photo_url"] == hero


class _Conn:
    def __init__(self, row):
        self.row, self.seen = row, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.seen.append(sql)
        row = None if "FROM lot_archive" in sql else ({"pct": self.row.get("_pct")} if "raw->>" in sql else self.row)
        return type("Cur", (), {"fetchone": lambda s: dict(row) if row else None})()


def _lot_page(monkeypatch, site, native, **kw):
    row = {"site": site, "native_id": native, "asset_id": 7, "account_id": -1, "auction_id": 0,
           "title": "Stack chairs", "description": "<p>Seller text we must not copy</p>",
           "canonical_category": "other", "native_category_name": None, "city": "Eltopia", "state": "WA",
           "lat": None, "lng": None, "bid_count": 1, "current_bid": 40.0, "currency_code": "USD",
           "end_utc": NOW + timedelta(days=2), "outcome": None, "final_bid_count": None,
           "outcome_complete": False, "first_seen_at": NOW, "native_category_id": None, "public_ok": True,
           "hero_image_url": "https://d3j17a2r8lnfte.cloudfront.net/bkr2/a.jpg", **kw}
    monkeypatch.setattr(lot_pages.db, "connect", lambda: _Conn(row))
    return lot_pages.resolve(site, native, now=NOW)


def test_booker_lot_page_has_no_description_and_no_photo(monkeypatch):
    lot = _lot_page(monkeypatch, "bookerauction", "10189/78527")
    assert lot["source_name"] == "Booker Auction" and lot["title"] == "Stack chairs"
    assert lot["description"] is None and lot["photos"] == []
    assert lot["url"] == "https://www.bookerauction.co/auctions/10189/lot/78527"
    product = lot_pages.jsonld(lot, "https://x.test", photos=True)[0]
    assert "description" not in product and "image" not in product
    assert "Seller text" not in json.dumps(lot, default=str)
    # a site with no such limit keeps both
    other = _lot_page(monkeypatch, "rollerauction", "25098/631346")
    assert other["description"] == "Seller text we must not copy" and other["photos"]


def test_gcsurplus_listing_rows_store_no_description_text():
    assert all(l.description == "" and not l.raw.get("description") for l in _fixture_lots("gcsurplus"))


# ── cost block: a stated rate or no line ────────────────────────────────────

def test_bidrl_premium_is_the_percent_its_own_auction_states():
    stated = {l.raw.get("buyer_premium") for l in _fixture_lots("bidrl")}
    assert stated == {"15.000", "13.000"}                              # a percent, like the sibling tenant
    assert lot_costs.LOT_PREMIUM_RAW_KEY["bidrl"] == "buyer_premium"
    assert lot_costs.stated_pct("bidrl", "15.000") == pytest.approx(0.15)
    assert lot_costs.stated_pct("bidrl", "0.15") == pytest.approx(0.0015)      # read as a percent, never upscaled
    est = lot_costs.estimate("bidrl", 100.0, lot_pct=lot_costs.stated_pct("bidrl", "13.000"))
    assert est["stated"] and est["total"] == pytest.approx(113.0)
    for site in ("rollerauction", "bookerauction", "jeffmartin", "gcsurplus"):
        assert site not in lot_costs.LOT_PREMIUM_RAW_KEY               # the adapter stores no rate
        assert lot_costs.estimate(site, 100.0)["known"] is False and lot_costs.stated_pct(site, "15") is None


def test_bidrl_lot_page_shows_the_stated_premium(monkeypatch):
    lot = _lot_page(monkeypatch, "bidrl", "193632/26198248", _pct="15.000", state="CA", city="Galt")
    assert lot["premium_pct"] == pytest.approx(0.15)
    cost = lot_pages.view(lot, "https://x.test")["cost"]
    assert cost["stated"] and cost["total"] == pytest.approx(46.0)


# ── copy: no page claims a schedule or a coverage that is not true ──────────

def test_public_copy_names_the_daily_sites_from_the_registry():
    for name in ("sources.html", "platform_how.html"):
        html = (ROOT / "automation/web/templates" / name).read_text()
        assert "daily_source_names" in html and "MachineryMax" not in html, name
    web_app = importlib.import_module("automation.web.app")
    names = web_app.templates.env.globals["daily_source_names"]
    assert names == [sites.SITES[k].name for k in sites.daily_sites()]
    assert "GCSurplus" in (ROOT / "automation/web/templates/sources.html").read_text()
