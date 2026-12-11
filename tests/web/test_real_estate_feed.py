"""Real estate on the public /deals surface: the `subcategory` filter on both
halves (deal_lots SQL + the snapshot memo), the facets, the routes, the feed
files, and the policy (operator picks stay hidden with the filter on).
DB-free: `db` is monkeypatched everywhere."""
import importlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation.web import deals_sources as ds
from automation.web import flip_top
from automation.web import public_deals as pd
from deals import real_estate

app_mod = importlib.import_module("automation.web.app")
STATIC = Path(app_mod.__file__).resolve().parent / "static"
NOW = datetime.now(timezone.utc)
NO_PICKS = pd.OperatorPicks()


# ── the SQL half ─────────────────────────────────────────────────────────────

def test_subcategory_filter_is_real_estate_only_and_on_the_closed_list():
    assert pd.clean_subcategory("real_estate", "land") == "land"
    assert pd.clean_subcategory("real_estate", " House ") == "house"
    assert pd.clean_subcategory("real_estate", "castle") is None          # not on the list: no filter
    assert pd.clean_subcategory("vehicles", "land") is None               # no meaning outside real estate
    assert pd.clean_subcategory(None, "land") is None
    assert pd.clean_subcategory("real_estate", None) is None


def test_where_carries_the_derived_subcategory_and_keeps_the_policy():
    plain, plain_args = pd.build_public_where(category="real_estate", status="active")
    where, args = pd.build_public_where(category="real_estate", subcategory="land", status="active")
    expr, sub_args = real_estate.subcategory_sql()
    assert f"({expr}) = %s" in where and where.count("%s") == len(args)
    assert args == [*plain_args[:1], *sub_args, "land", *plain_args[1:]]   # category, rules, value, then the policy args
    # Operator picks are still hidden: the three pick tables are in the WHERE.
    for tbl in ("tracked_lots", "auction_favorites", "deal_list_items"):
        assert f"FROM {tbl}" in where
    assert "CASE WHEN COALESCE(title" not in plain


def test_where_ignores_a_subcategory_outside_real_estate():
    assert pd.build_public_where(category="vehicles", subcategory="land") == pd.build_public_where(category="vehicles")
    assert pd.build_public_where(subcategory="land") == pd.build_public_where()
    assert (pd.build_public_where(category="real_estate", subcategory="x' OR 1=1 --")
            == pd.build_public_where(category="real_estate"))


def test_where_hides_seating_too_when_the_switch_is_on(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEALS_HIDE_SEATING", "1")
    where, args = pd.build_public_where(category="real_estate", subcategory="house")
    assert "canonical_category <> ALL(%s)" in where and where.count("%s") == len(args)


# ── the snapshot half ────────────────────────────────────────────────────────

def _maestro(title, code, lot="3/32415/5"):
    return {"source": "allsurplus", "source_lot_id": lot, "title": title, "category": "Vacant Land - Residential",
            "category_code": code, "city": "Belleville", "state": "IL", "country": "USA", "currency": "USD",
            "current_bid": 500, "bid_count": 2, "end_date": NOW + timedelta(hours=5),
            "first_seen": NOW - timedelta(days=1), "ref_a": None, "ref_b": None, "photo": None}


@pytest.fixture
def _no_geo(monkeypatch):
    monkeypatch.setattr(ds.geo, "resolve_place", lambda city, state, zip_code: (None, None, None))
    ds.clear_cache()
    yield
    ds.clear_cache()


def test_snapshot_row_gets_category_and_subcategory_from_the_native_code(_no_geo):
    land = ds.normalise(_maestro("(0.22 Ac) City Lot in Belleville, IL", "95F"), "active", NO_PICKS)
    house = ds.normalise(_maestro("Single Family House in Anderson, IN", "95B", lot="4/32415/6"), "active", NO_PICKS)
    truck = ds.normalise(_maestro("2016 Ford F-250", "94A", lot="5/32415/7"), "active", NO_PICKS)
    assert (land["canonical_category"], land["subcategory"]) == ("real_estate", "land")
    assert (house["canonical_category"], house["subcategory"]) == ("real_estate", "house")
    assert (truck["canonical_category"], truck["subcategory"]) == ("vehicles", None)
    assert set(land) == set(ds.ROW_KEYS)                                   # still the allow-list, nothing extra


def test_a_non_maestro_source_is_never_real_estate_by_title(_no_geo):
    row = {"source": "municibid", "source_lot_id": "83491678", "title": "5 Acre Vacant Land Parcel", "category": None,
           "category_code": None, "city": "Reno", "state": "NV", "country": None, "currency": None, "current_bid": 5,
           "bid_count": 0, "end_date": NOW + timedelta(hours=5), "first_seen": NOW, "ref_a": None, "ref_b": None,
           "photo": None}
    rec = ds.normalise(row, "active", NO_PICKS)
    assert rec["canonical_category"] is None and rec["subcategory"] is None


def test_operator_pick_stays_hidden_in_the_real_estate_set(_no_geo):
    picks = pd.OperatorPicks(pairs={(3, 32415)})
    rows = [_maestro("(0.22 Ac) City Lot in Belleville, IL", "95F"),
            _maestro("0.5 Acre Lot", "95F", lot="9/777/1")]
    built = ds.build(rows, "active", picks)
    assert [r["source_lot_id"] for r in built] == ["9/777/1"]
    assert ds.apply_filters(built, category="real_estate", subcategory="land") == built
    assert ds.apply_filters(built, category="real_estate", subcategory="house") == []


def test_apply_filters_subcategory():
    items = [{"source": "allsurplus", "title": t, "canonical_category": "real_estate", "subcategory": s}
             for t, s in (("a", "land"), ("b", "house"), ("c", "land"), ("d", "other"))]
    assert [i["title"] for i in ds.apply_filters(items, category="real_estate", subcategory="land")] == ["a", "c"]
    assert len(ds.apply_filters(items, category="real_estate")) == 4


# ── fetch_page / fetch_pins / fetch_facets ───────────────────────────────────

def _gd(asset_id, title, code):
    return {"asset_id": asset_id, "account_id": 10, "auction_id": 1, "title": title,
            "canonical_category": "real_estate", "native_category_name": "x", "native_category_id": code,
            "city": "Carmi", "state": "IL", "bid_count": 1, "current_bid": 900.0, "currency_code": "USD",
            "end_utc": NOW + timedelta(hours=asset_id), "outcome": None, "final_bid": None,
            "final_bid_count": None, "outcome_complete": False, "first_seen_at": NOW - timedelta(days=1),
            "lat": 38.1, "lng": -88.2, "site": "govdeals", "native_id": f"{asset_id}/10/1", "hero_image_url": None}


class _Conn:
    def __init__(self, rows):
        self.rows, self.seen = rows, []

    def execute(self, sql, params=()):
        self.seen.append((sql, tuple(params)))
        if "FILTER" in sql:
            row = {"tracked": 9, "active": 2, "closed": 7, "no_bid": 1, "states": 1, "since": None}
            return type("Cur", (), {"fetchone": lambda _s: row})()
        if "GROUP BY" in sql:
            if sql.startswith("SELECT (CASE"):
                out = [{"value": "land", "count": 2}, {"value": "house", "count": 1}]
            elif "canonical_category AS value" in sql:
                out = [{"value": "real_estate", "count": 3}]
            else:
                out = [{"value": "IL", "count": 3}]
            return type("Cur", (), {"fetchall": lambda _s: out})()
        if "count(*)" in sql:
            return type("Cur", (), {"fetchone": lambda _s: {"c": len(self.rows)}})()
        return type("Cur", (), {"fetchall": lambda _s: [dict(r) for r in self.rows]})()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


SNAP = [{"id": "allsurplus:1/2/3", "source": "allsurplus", "source_name": "AllSurplus", "source_lot_id": "1/2/3",
         "asset_id": None, "account_id": None, "auction_id": None, "title": title, "canonical_category": "real_estate",
         "subcategory": sub, "native_category_name": None, "city": "Reno", "state": "NV", "lat": 39.5, "lng": -119.8,
         "bid_count": 0, "current_bid": 50.0, "currency_code": "USD", "end_utc": NOW + timedelta(hours=30),
         "outcome": None, "final_bid": None, "final_bid_count": None, "outcome_complete": False,
         "first_seen_at": NOW, "url": "https://example.test/x", "viewer_url": None, "photo_url": None}
        for title, sub in (("10 Acres Near Reno", "land"), ("Former Bank Building", "commercial"))]


@pytest.fixture
def feed(monkeypatch):
    conn = _Conn([_gd(1, "Large 50 X 100 Sq ft (0.11 Ac) Lot in Carmi, IL", "95B"),
                  _gd(2, "Single Family House in Carmi, IL", "95B")])
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: conn)
    monkeypatch.setattr(pd.db, "fetch_all", lambda sql, params=(): conn.seen.append((sql, tuple(params))) or [])
    monkeypatch.setattr(ds, "lots", lambda status="active", now=None: [dict(r) for r in SNAP])
    pd.clear_cache()
    yield conn
    pd.clear_cache()


def test_page_rows_carry_the_subcategory_and_no_native_code(feed):
    body = pd.fetch_page(category="real_estate")
    by_title = {r["title"]: r for r in body["rows"]}
    assert by_title["Large 50 X 100 Sq ft (0.11 Ac) Lot in Carmi, IL"]["subcategory"] == "land"      # title beats the house code
    assert by_title["Single Family House in Carmi, IL"]["subcategory"] == "house"
    assert by_title["Former Bank Building"]["subcategory"] == "commercial"
    assert all("native_category_id" not in r for r in body["rows"])                                    # read for the rule, never sent


def test_page_filters_both_halves_by_subcategory(feed):
    body = pd.fetch_page(category="real_estate", subcategory="land")
    sqls = [(s, p) for s, p in feed.seen if "FROM deal_lots" in s]
    assert sqls and all("CASE WHEN" in s and "land" in p and "FROM tracked_lots" in s for s, p in sqls)
    assert [r["title"] for r in body["rows"] if r["source"] == "allsurplus"] == ["10 Acres Near Reno"]
    feed.seen.clear()
    pd.fetch_page(category="vehicles", subcategory="land")                 # ignored outside real estate
    assert all("CASE WHEN" not in s for s, _p in feed.seen)


def test_pins_filter_and_cache_key_carry_the_subcategory(feed):
    land = pd.fetch_pins(category="real_estate", subcategory="land")
    sql, params = [x for x in feed.seen if "FROM deal_lots" in x[0]][-1]
    assert "CASE WHEN" in sql and "land" in params and "FROM tracked_lots" in sql
    assert [p["title"] for p in land["points"]] == ["10 Acres Near Reno"]
    everything = pd.fetch_pins(category="real_estate")                     # a different memo entry
    assert [p["title"] for p in everything["points"]] == ["10 Acres Near Reno", "Former Bank Building"]


def test_facets_list_real_estate_subcategories_from_both_halves(feed):
    f = pd.fetch_facets()
    assert {s["value"]: s["count"] for s in f["subcategories"]["real_estate"]} == {"land": 3, "house": 1, "commercial": 1}
    assert {c["value"]: c["count"] for c in f["categories"]} == {"real_estate": 5}
    sql, params = next(x for x in feed.seen if x[0].startswith("SELECT (CASE"))
    assert "FROM tracked_lots" in sql and params[-1] == "real_estate"      # counted under the public policy


# ── routes + the feed files ──────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    seen = {}
    monkeypatch.setattr(pd, "fetch_page", lambda **kw: seen.setdefault("lots", kw) and {"rows": [], "total": 0, "page": 1, "per_page": 25, "pages": 1})
    monkeypatch.setattr(pd, "fetch_pins", lambda **kw: seen.setdefault("pins", kw) and {"points": [], "capped": False})
    return TestClient(app_mod.app, base_url="https://testserver"), seen


def test_routes_pass_the_subcategory_through(client):
    c, seen = client
    assert c.get("/deals/api/lots?category=real_estate&subcategory=land").status_code == 200
    assert c.get("/deals/api/pins?category=real_estate&subcategory=house").status_code == 200
    assert (seen["lots"]["category"], seen["lots"]["subcategory"]) == ("real_estate", "land")
    assert (seen["pins"]["category"], seen["pins"]["subcategory"]) == ("real_estate", "house")
    assert c.get("/deals/api/lots?subcategory=" + "x" * 21).status_code == 422


def test_feed_and_map_keep_the_subcategory_in_the_url_and_the_page_has_the_chip_row(client):
    feed_js = (STATIC / "deals" / "feed.js").read_text()
    map_js = (STATIC / "deals" / "map.js").read_text()
    for src in (feed_js, map_js):
        line = next(l for l in src.splitlines() if l.startswith("const FILTER_KEYS"))
        assert "'subcategory'" in line                                     # CLAUDE.md: map.js carries every feed filter
    assert "'subcategory'" in next(l for l in feed_js.splitlines() if l.startswith("const KEYS"))
    assert "real_estate: 'Real estate'" in feed_js
    html = client[0].get("/deals").text
    assert 'id="feed-subchips"' in html and "hidden" in html.split('id="feed-subchips"')[1].split(">")[0]


# ── no score, no top-deals card ──────────────────────────────────────────────

class _Stream:
    def __init__(self, sales):
        self.sales = sales

    def cursor(self):
        return self

    def stream(self, sql, params):
        return iter(self.sales)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_flip_top_never_scores_real_estate_even_before_the_backfill():
    land = "0.25 Acre Lot Near The Ozarks In Cherokee Village Arkansas"
    truck = "2015 Ford F-150 XL Pickup Truck"
    live = [
        # stored as `vehicles` (written before 2026-12-10): the native code still says real estate
        {"site": "govdeals", "title": land, "canonical_category": "vehicles", "native_category_id": "95F", "current_bid": 100.0},
        {"site": "govdeals", "title": land, "canonical_category": "real_estate", "native_category_id": "84", "current_bid": 100.0},
        {"site": "govdeals", "title": truck, "canonical_category": "vehicles", "native_category_id": "94A", "current_bid": 100.0},
    ]
    sales = [{"title": t, "canonical_category": "vehicles", "native_category_id": code, "final_bid": 3000.0 + i, "age_days": 3.0 + i}
             for t, code in ((land, "95F"), (truck, "94A")) for i in range(12)]
    results = flip_top.score_live(_Stream(sales), live)
    assert set(results) == {2}
    assert results[2].comp_count == 12                                     # the land sales were not comps for the truck
