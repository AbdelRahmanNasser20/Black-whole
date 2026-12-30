"""DB-free tests for the public /deals surface: routes are open without a
session, private fields never appear, excluded lots 404 for the public but
render (with photos) for the operator."""
import importlib

import pytest
from fastapi.testclient import TestClient

from automation.web import auth as auth_svc
from automation.web import public_deals as pd

# `automation.web.__init__` re-exports the FastAPI instance as `app`, shadowing
# the submodule on attribute access — go through importlib for the module.
app_mod = importlib.import_module("automation.web.app")
app = app_mod.app

PAGE = {"rows": [{"asset_id": 305, "account_id": 10340, "auction_id": 1, "title": "Lot of (30) Laptops",
                  "canonical_category": "computers_electronics", "city": "Houston", "state": "TX",
                  "bid_count": 0, "current_bid": 300.0, "end_utc": None, "outcome_complete": False,
                  "quantity": 30, "unit_bid": 10.0, "unit_landed": 11.25, "landed_cost": 337.5,
                  "govdeals_url": "https://www.govdeals.com/en/asset/305/10340",
                  "viewer_url": "/deals/305/10340/1"}],
        "total": 1, "page": 1, "per_page": 25, "pages": 1}
LOT = {"asset_id": 305, "account_id": 10340, "auction_id": 1, "title": "Lot of (30) Laptops",
       "canonical_category": "computers_electronics", "city": "Houston", "state": "TX",
       "bid_count": 0, "current_bid": 300.0, "currency_code": "USD", "end_utc": None,
       "outcome": None, "final_bid": None, "images_archived": True,
       "archived_hero_url": "https://cdn.example.com/hero.jpg", "hero_image_url": None,
       "gallery_urls": ["https://cdn.example.com/1.jpg"], "description": "d",
       "native_category_id": "29", "native_category_name": "Computers", "seller": "City",
       "opening_bid": 10.0, "has_reserve": False, "first_seen_at": None, "final_bid_count": None}


@pytest.fixture(autouse=True)
def _auth_on(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "hunter2-but-much-longer")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret")
    auth_svc.reset_caches()
    yield
    auth_svc.reset_caches()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(pd, "fetch_page", lambda **kw: dict(PAGE, echo=kw))
    monkeypatch.setattr(pd, "fetch_pins", lambda **kw: {"points": [], "capped": False})
    monkeypatch.setattr(pd, "fetch_facets", lambda: {"categories": [], "states": [], "stats": {"tracked": 210932}, "cached_at": 0})
    monkeypatch.setattr(pd, "is_operator_lot", lambda a, b, c, **kw: False)
    monkeypatch.setattr(app_mod.db, "fetch_one", lambda sql, params=(): dict(LOT))
    monkeypatch.setattr("deals.tracking_store.history", lambda a, b: [])
    return TestClient(app, base_url="https://testserver")


def test_public_endpoints_need_no_session(client):
    assert client.get("/deals/api/lots?page=2&per_page=50&sort=bid").status_code == 200
    assert client.get("/deals/api/pins").status_code == 200
    assert client.get("/deals/api/facets").json()["stats"]["tracked"] == 210932
    assert client.get("/deals").status_code == 200
    assert client.get("/api/deals").status_code == 401  # admin feed still gated


def test_lots_passes_paging_and_rejects_bad_status(client):
    body = client.get("/deals/api/lots?page=2&per_page=50&sort=bid&dir=asc").json()
    assert body["echo"]["page"] == 2 and body["echo"]["per_page"] == 50 and body["echo"]["sort"] == "bid"
    assert body["rows"][0]["unit_bid"] == 10.0
    assert client.get("/deals/api/lots?status=bogus").status_code == 400


def test_id_url_sends_the_public_to_the_lot_page_and_is_the_operator_view(client):
    r = client.get("/deals/305/10340/1", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/deals/lot/lot-of-30-laptops-tx-govdeals-305.10340.1"
    client.cookies.set(auth_svc.SESSION_COOKIE, auth_svc.issue_session_token())
    html = client.get("/deals/305/10340/1").text
    assert "cdn.example.com/hero.jpg" in html                 # archived copies: operator session only
    assert 'id="bid-rail"' in html and "storage_note" not in html


def test_viewer_404s_excluded_lot_for_public_only(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_DEALS_HIDE_SEATING", "1")   # the old chair-buyer isolation, still a switch
    monkeypatch.setattr(app_mod.db, "fetch_one",
                        lambda sql, params=(): dict(LOT, canonical_category="seating_furniture"))
    assert client.get("/deals/305/10340/1").status_code == 404
    client.cookies.set(auth_svc.SESSION_COOKIE, auth_svc.issue_session_token())
    assert client.get("/deals/305/10340/1").status_code == 200


def test_robots_closes_the_feed_json_not_the_pages(client):
    lines = client.get("/robots.txt").text.splitlines()
    assert "Disallow: /deals/api/" in lines and "Disallow: /deals" not in lines


# ───────────────────────── every recorder source (deals_sources) ─────────────────────────

def test_site_filter_passes_through_and_unknown_site_is_400(client, monkeypatch):
    pins = {}
    monkeypatch.setattr(pd, "fetch_pins", lambda **kw: pins.update(kw) or {"points": [], "capped": False})
    body = client.get("/deals/api/lots?site=GSA").json()
    assert body["echo"]["site"] == "gsa"                 # normalised, every known source key is accepted
    assert client.get("/deals/api/lots").json()["echo"]["site"] is None
    assert client.get("/deals/api/pins?site=purple_wave").status_code == 200 and pins["site"] == "purple_wave"
    assert client.get("/deals/api/lots?site=ebay").status_code == 400
    assert client.get("/deals/api/pins?site=ebay").status_code == 400
    for key in ("govdeals", "allsurplus", "gsa", "purple_wave", "public_surplus", "municibid", "mibid"):
        assert client.get(f"/deals/api/lots?site={key}").status_code == 200, key


def test_rows_from_any_source_share_one_shape(client, monkeypatch):
    gsa = {"asset_id": None, "account_id": None, "auction_id": None, "source": "gsa", "source_name": "GSA Auctions",
           "title": "2016 Ford F-250", "canonical_category": None, "city": "Woodward", "state": "OK",
           "bid_count": 1, "current_bid": 15000.0, "end_utc": None, "outcome_complete": False,
           "quantity": 1, "unit_bid": 15000.0, "landed_cost": None,
           "url": "https://www.gsaauctions.gov/auctions/preview/379244", "viewer_url": None}
    page = dict(PAGE, rows=[dict(PAGE["rows"][0], source="govdeals", source_name="GovDeals",
                                 url=PAGE["rows"][0]["govdeals_url"]), gsa], total=2)
    monkeypatch.setattr(pd, "fetch_page", lambda **kw: page)
    rows = client.get("/deals/api/lots").json()["rows"]
    assert [r["source"] for r in rows] == ["govdeals", "gsa"]
    assert rows[0]["viewer_url"] == "/deals/305/10340/1" and rows[0]["url"] == rows[0]["govdeals_url"]
    assert rows[1]["viewer_url"] is None and rows[1]["url"].startswith("https://www.gsaauctions.gov/")
    assert "raw" not in rows[1] and "coEmail" not in rows[1]


def test_facets_carry_a_sites_facet(client, monkeypatch):
    monkeypatch.setattr(pd, "fetch_facets", lambda: {
        "categories": [], "states": [], "stats": {"tracked": 1},
        "sites": [{"value": "govdeals", "name": "GovDeals", "count": 8801}, {"value": "gsa", "name": "GSA Auctions", "count": 72}],
        "cached_at": 0})
    sites = client.get("/deals/api/facets").json()["sites"]
    assert [s["value"] for s in sites] == ["govdeals", "gsa"] and sites[1]["name"] == "GSA Auctions"


def test_deals_page_has_the_site_control(client):
    html = client.get("/deals").text
    assert 'id="feed-site"' in html and 'value="">All sites' in html


def test_feed_route_leaves_the_default_sort_to_the_reader(client):
    assert client.get("/deals/api/lots?q=chairs").json()["echo"]["sort"] is None      # fetch_page picks qty
    assert client.get("/deals/api/lots?q=chairs&sort=ends").json()["echo"]["sort"] == "ends"
    assert client.get("/deals/api/lots?sort=qty").json()["echo"]["sort"] == "qty"


def test_public_keyword_is_capped_at_80_characters(client):
    for path in ("/deals/api/lots", "/deals/api/pins"):
        assert client.get(f"{path}?q={'x' * 80}").status_code == 200
        assert client.get(f"{path}?q={'x' * 81}").status_code == 422
