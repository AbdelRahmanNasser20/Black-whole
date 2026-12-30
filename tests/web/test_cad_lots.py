"""GCSurplus is the first switched-on site in `deal_lots` that is priced in CAD.

The rule: a "$" is a USD amount or nothing, and a CAD number never enters a USD filter,
sort, sum, score or alert. One CAD row is followed through every reader of a
`deal_lots` price. A Canadian province is a place, never a US state."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation import platform_alerts
from automation.web import chairs_feed, deal_lot_urls, deal_sitemap, deals_sources, flip_top, last_call, lot_pages
from automation.web import market_pages, platform_api
from automation.web import public_deals as pd
from deals import digest, listings_bridge, saved_search_alerts, sites, verdict_store
from deals.adapters import gcsurplus
from deals.fees import FeeModel, price_text

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.now(timezone.utc)
FEES = FeeModel()
SITE, NATIVE = "gcsurplus", "621451/783749"
HERO = "https://gcsurplus.ca/ic-ci/images/683941-2003439.jpg"
CAD_ROW = {"site": SITE, "native_id": NATIVE, "asset_id": 9, "account_id": -23, "auction_id": 0,
           "title": "Lot of 60 stacking chairs", "description": "", "canonical_category": "other",
           "native_category_name": "Office furniture", "native_category_id": "7100",
           "city": "Edmonton", "state": "AB", "lat": None, "lng": None, "bid_count": 1,
           "current_bid": 5100.0, "currency_code": "CAD", "end_utc": NOW + timedelta(days=2),
           "outcome": None, "final_bid": None, "final_bid_count": None, "outcome_complete": False,
           "first_seen_at": NOW, "hero_image_url": HERO}
NO_MONEY = ("5100", "5,100", "$51")


def _no_money(payload) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    for bad in NO_MONEY:
        assert bad not in text, bad


def _feed_row(**kw) -> dict:
    row = {k: v for k, v in CAD_ROW.items() if k != "description"}
    row["source"] = row.pop("site")
    return {**row, **kw}


class _Conn:
    """Answers every deal_lots read with the CAD row; keeps the SQL."""
    def __init__(self, rows):
        self.rows, self.seen = rows, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.seen.append(sql)
        rows = [] if "FROM lot_archive" in sql or "raw->>" in sql else [dict(r) for r in self.rows]
        one = {"c": len(rows)} if "count(*)" in sql else (rows[0] if rows else None)
        return type("Cur", (), {"fetchall": lambda s: rows, "fetchone": lambda s: one})()


# ── the adapter: CAD or nothing ─────────────────────────────────────────────

def test_every_gcsurplus_lot_is_cad_with_a_province_and_no_point():
    lots = [gcsurplus.row_to_lot(r) for r in gcsurplus.parse_listing(
        (ROOT / "tests/deals/fixtures/gcsurplus/listing_page.html").read_text())["rows"]]
    assert lots and {l.currency_code for l in lots} == {"CAD"}
    assert {l.state for l in lots} <= set(gcsurplus.PROVINCES) and all(l.lat is None and l.lng is None for l in lots)


# ── public feed: cards, table, sort, filters ────────────────────────────────

def test_feed_row_has_no_price_and_says_so():
    row = pd.enrich_public(_feed_row(), FEES)
    assert (row["source"], row["source_name"]) == (SITE, "GCSurplus")
    assert row["price_on_source"] is True and row["url"].startswith("https://gcsurplus.ca/")
    for key in pd.PRICE_KEYS:
        assert row.get(key) is None, key
    assert row["photo_url"] == HERO                        # the site's own link, never a copy
    _no_money({k: v for k, v in row.items() if k != "url"})


def test_feed_page_sorts_and_bounds_prices_in_usd_only(monkeypatch):
    conn = _Conn([{k: v for k, v in CAD_ROW.items() if k != "description"}])
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: conn)
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    out = pd.fetch_page(sort="bid", dir="desc")
    order = next(s for s in conn.seen if "ORDER BY" in s)
    # a CAD 5,100 bid is not "the highest bid": it sorts with the lots that have no USD bid
    assert f"ORDER BY {pd.USD_BID_SQL} DESC NULLS LAST" in order
    assert "ORDER BY current_bid" not in order
    assert out["rows"][0]["current_bid"] is None and out["rows"][0]["price_on_source"] is True
    _no_money([{k: v for k, v in r.items() if k != "url"} for r in out["rows"]])
    for kw in ({"max_price": 10000}, {"min_price": 1}):
        where, args = pd.build_public_where(**kw)
        assert "deal_lots.currency_code = %s" in where and "USD" in args
    assert pd.public_order("ends", None) == "ORDER BY end_utc ASC NULLS LAST"
    assert pd.public_order("bids", None) == "ORDER BY bid_count DESC NULLS LAST"


def test_map_pins_carry_no_cad_amount(monkeypatch):
    point = {**{k: v for k, v in CAD_ROW.items() if k != "description"}, "lat": 53.5, "lng": -113.5}
    monkeypatch.setattr(pd.db, "fetch_all", lambda sql, params=(): [dict(point)])
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    pd.clear_cache()
    try:
        pins = pd.fetch_pins()["points"]
    finally:
        pd.clear_cache()
    assert pins[0]["current_bid"] is None and pins[0]["price_on_source"] is True
    assert pins[0]["source_name"] == "GCSurplus" and "currency_code" not in pins[0]
    _no_money([{k: v for k, v in p.items() if k != "url"} for p in pins])


def test_site_facet_names_gcsurplus_and_does_not_call_it_govdeals_canada(monkeypatch):
    class Facets(_Conn):
        def execute(self, sql, params=()):
            rows = [{"value": SITE, "cad": True, "count": 100}] if "SELECT site AS value" in sql else []
            one = {"tracked": 1, "active": 1, "closed": 0, "no_bid": 0, "states": 1, "since": None}
            return type("Cur", (), {"fetchall": lambda s: rows, "fetchone": lambda s: one})()
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: Facets([]))
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    pd.clear_cache()
    try:
        facet = pd.fetch_facets()["sites"]
    finally:
        pd.clear_cache()
    assert facet == [{"value": SITE, "name": "GCSurplus", "count": 100}]
    assert not pd.is_canada(SITE, "CAD") and pd.source_label(SITE, "CAD") == "GCSurplus"


# ── lot page: price line, cost block, sold line, structured data ────────────

def test_lot_page_shows_no_number_no_cost_total_and_no_offer(monkeypatch):
    monkeypatch.setattr(lot_pages.db, "connect", lambda: _Conn([{**CAD_ROW, "public_ok": True}]))
    monkeypatch.setattr(lot_pages.site_settings, "get_all", lambda: {"deal_lot_photos": 2})
    monkeypatch.setattr(pd, "similar_rows", lambda **kw: [])
    lot_pages.clear_cache()
    lot = lot_pages.resolve(SITE, NATIVE, now=NOW)
    assert lot["current_bid"] is None and lot["price_on_source"] is True and lot["sold_price"] is None
    assert lot["source_name"] == "GCSurplus" and lot["premium_pct"] is None and lot["description"] is None
    view = lot_pages.view(lot, "https://x.test")
    assert view["price"] is None
    assert view["cost"]["known"] is False and view["cost"]["total"] is None and view["cost"]["premium"] is None
    assert "$" not in view["meta"]["title"] + view["meta"]["description"]
    assert "offers" not in view["jsonld"][0]
    _no_money({k: v for k, v in view.items() if k not in ("canonical_url",)})
    template = (ROOT / "automation/web/templates/deal_lot.html").read_text()
    assert "lot.price_on_source" in template and "Price shown on the auction site" in template


def test_an_ended_gcsurplus_lot_never_says_sold_for(monkeypatch):
    ended = {**CAD_ROW, "public_ok": True, "outcome": "sold", "outcome_complete": True,
             "end_utc": NOW - timedelta(days=1)}
    monkeypatch.setattr(lot_pages.db, "connect", lambda: _Conn([ended]))
    lot = lot_pages.resolve(SITE, NATIVE, now=NOW)
    assert SITE not in lot_pages.ARCHIVE_SOURCES                    # "Sold for $X" = a confirmed USD archive sale
    assert lot["ended"] and lot["sold_price"] is None and lot_pages.robots(lot) == "noindex,follow"
    assert "Sold for" not in json.dumps(lot_pages.meta(lot))


# ── scores, comps, top deals, market pages, last call ───────────────────────

def test_scoring_and_comp_reads_take_usd_rows_only():
    for sql in (flip_top._LIVE_SQL, flip_top._SOLD_SQL):
        assert "currency_code = 'USD'" in sql
    assert SITE in flip_top.NO_SITE_PREMIUM


def test_verdict_candidates_digest_and_mirror_sql_are_usd_only():
    import inspect
    assert "l.currency_code = 'USD'" in inspect.getsource(verdict_store)
    assert "l.site = 'govdeals'" in inspect.getsource(verdict_store)
    for sql in (digest.VIEW_SQL, digest._CANDIDATE_SQL, listings_bridge._SELECT):
        assert "currency_code = 'USD'" in sql                           # each prints "$" on the row it reads


def test_market_page_rows_blank_a_cad_bid(monkeypatch):
    monkeypatch.setattr(market_pages.db, "fetch_all", lambda sql, params=(): [dict(CAD_ROW)])
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    rows = list(market_pages._live_rows())
    assert rows[0]["current_bid"] is None and rows[0]["source"] == SITE


def test_last_call_keeps_the_currency_code_and_leaves_cad_out_of_price_filters():
    row = last_call._from_deal_lot({**CAD_ROW, "opening_bid": 5100.0, "closed_at": NOW})
    assert row["currency"] == "CAD" and row["source_name"] == "GCSurplus" and row["final_price"] is None
    f = last_call.clean_filters(max_price=10000)
    assert last_call.filter_rows([row], f) == []                        # a price bound is a USD bound
    assert last_call.filter_rows([row], last_call.clean_filters()) == [row]
    js = (ROOT / "automation/web/static/deals/last_call.js").read_text()
    assert "currency === 'USD' ? '$' + n : `${currency} ${n}`" in js     # shown as "CAD 5,100", never "$"


# ── alerts ──────────────────────────────────────────────────────────────────

def test_alert_matcher_and_email_never_price_a_cad_lot():
    for sql in (platform_alerts.MATCH_SQL, platform_alerts.FEED_SELECT):
        assert f"{pd.USD_BID_SQL} AS current_bid" in sql
    assert "deal_lots.current_bid <= %s::real AND deal_lots.currency_code = 'USD'" in platform_alerts.MATCH_SQL
    lot = platform_alerts._lot_dict({"source": SITE, "lot_key": NATIVE, "title": "Chairs", "current_bid": None,
                                     "end_utc": NOW, "state": "AB", "asset_id": 9, "account_id": -23,
                                     "currency_code": "CAD"})
    assert lot["current_bid"] is None and lot["url"].startswith("https://gcsurplus.ca/")


def test_operator_saved_search_alert_labels_the_currency():
    text = saved_search_alerts.format_search_alert("chairs", [
        {**CAD_ROW}, {**CAD_ROW, "site": "govdeals", "asset_id": 1, "account_id": 2, "currency_code": "USD",
                      "current_bid": 40.0, "state": "TX", "city": "Austin"}])
    assert "CAD 5,100" in text and "$5100" not in text and "$5,100" not in text
    assert "$40" in text
    assert price_text(12.5, "USD") == "$12" and price_text(12.5, "CAD") == "CAD 12" and price_text(3, None) == "? 3"


# ── operator Chairs feed ($/chair) ──────────────────────────────────────────

def test_chairs_feed_reads_usd_lots_only_and_names_the_real_site(monkeypatch):
    seen = {}
    monkeypatch.setattr(chairs_feed.db, "fetch_all", lambda sql, params=(): seen.update(sql=sql) or [])
    chairs_feed._govdeals_rows()
    assert "currency_code = 'USD'" in seen["sql"]                       # $/chair is a USD number
    assert "site, native_id" in seen["sql"]
    shaped = chairs_feed.shape_govdeals(
        {"site": "bidrl", "native_id": "193632/26198248", "asset_id": 5, "account_id": -19, "auction_id": 0,
         "title": "Lot of 60 stacking chairs", "description": None, "current_bid": 120.0, "bid_count": 1,
         "end_utc": NOW, "city": "Galt", "state": "CA", "operator_pick": False}, FEES)
    assert (shaped["source"], shaped["source_name"]) == ("bidrl", "BidRL")
    assert shaped["url"] == "https://www.bidrl.com/auction/193632/item/26198248/"
    assert shaped["unit_bid"] == 2.0 and shaped["landed_cost"] is None and shaped["unit_landed"] is None
    gd = chairs_feed.shape_govdeals(
        {"site": "govdeals", "native_id": "305/10340/1", "asset_id": 305, "account_id": 10340, "auction_id": 1,
         "title": "Lot of 60 stacking chairs", "description": None, "current_bid": 120.0, "bid_count": 1,
         "end_utc": NOW, "city": "Austin", "state": "TX", "operator_pick": False}, FEES)
    assert gd["source"] == "govdeals" and gd["url"] == "https://www.govdeals.com/en/asset/305/10340"
    assert gd["landed_cost"] and gd["viewer_url"] == "/admin/deals/305/10340/1"


def test_operator_deals_tab_prints_the_currency_code_for_a_non_usd_row():
    js = (ROOT / "automation/web/static/admin/deals.js").read_text()
    assert "const usd = r => !r.currency_code || r.currency_code === 'USD';" in js
    assert "'$' + r.current_bid" not in js and "<td>$${r.landed_cost}</td>" not in js


# ── sitemap, /platform numbers ──────────────────────────────────────────────

def test_sitemap_and_platform_stats_read_no_price(monkeypatch):
    seen = []
    monkeypatch.setattr(deal_sitemap.db, "fetch_all", lambda sql, params=(): seen.append(sql) or (
        [{"site": SITE, "native_id": NATIVE, "title": CAD_ROW["title"], "state": "AB", "updated_at": NOW}]
        if "FROM deal_lots" in sql else []))
    monkeypatch.setattr(deals_sources, "lots", lambda *a, **k: [])
    urls = deal_sitemap.collect()
    assert urls[0][0] == "/deals/lot/lot-of-60-stacking-chairs-ab-gcsurplus-621451.783749"
    for sql in (*seen, platform_api._STATS_SQL):
        assert "current_bid" not in sql and "final_bid" not in sql and "sum(" not in sql.lower()


# ── location: a province is not a US state ──────────────────────────────────

def test_a_province_is_never_filed_as_a_us_place():
    from automation.alerts import geo
    provinces = set(gcsurplus.PROVINCES)
    assert provinces and not provinces & set(geo.STATE_CENTROIDS)
    for lat, lng in ((47.6, -122.3), (42.9, -78.9), (44.98, -93.27)):        # Seattle, Buffalo, Minneapolis
        assert not provinces & set(pd.plausible_states(lat, lng, 500))       # a `near=` search never admits one
    for city, prov in (("Ottawa", "ON"), ("Vancouver", "BC"), ("Edmonton", "AB")):
        assert geo.resolve_place(city, prov, None)[0] is None                # no pin on a US town of that name
        assert deals_sources.city_point(city, prov) is None
    where, args = pd.build_public_where(origin=(47.6, -122.3, 500.0))
    assert "lat IS NOT NULL" in where and "state = ANY(%s)" in where         # a lot with no point is not "near"
    assert market_pages.lot_links(title="Desk", canonical="other", native=None, state="ON")["state"] is None


def test_lot_url_carries_the_province_and_round_trips():
    path = deal_lot_urls.build(SITE, NATIVE, title="Desk set", state="ON")
    assert path == "/deals/lot/desk-set-on-gcsurplus-621451.783749"
    assert deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (SITE, NATIVE)
    assert deal_lot_urls.build("kbid", "1/2", title="x", state="") == "/deals/lot/x-us-kbid-1.2"


def test_state_filter_takes_a_province_as_a_plain_value():
    where, args = pd.build_public_where(state="on")
    assert "state = %s" in where and "ON" in args
    assert sites.SITES[SITE].relist is False and sites.SITES[SITE].classify is False
