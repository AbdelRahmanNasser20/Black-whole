"""Sales › Map: inquiries, subscribers and CRM people as pins, our lots as a fixed layer
(automation/sales_map.py, GET /api/sales-map, static/admin/salesmap.js). No DB: every reader is faked."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import sales_map
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
PLACES = {"85001": (33.45, -112.07), "30301": (33.75, -84.39), ("boise", "ID"): (43.61, -116.2)}


def _resolve(city, state, zip_code):
    """Fake geo ladder: ZIP, then city. A state alone answers a state centroid, like the real one."""
    if zip_code in PLACES:
        return (*PLACES[zip_code], "zip")
    hit = PLACES.get(((city or "").lower(), state))
    if hit:
        return (*hit, "city")
    return (39.0, -98.0, "state") if state else (None, None, None)


def _c(thread_url, account_id, platform="facebook", *, sender="buyer", hours_ago=1, **kw):
    ts = NOW - timedelta(hours=hours_ago)
    return {"thread_url": thread_url, "platform": platform, "account_id": account_id, "buyer_name": None,
            "phone": None, "email": None, "city": None, "state": None, "zip": None, "lat": None, "lon": None,
            "geo_source": None, "geo_precision": None, "quantity": None, "summary": None, "pipeline_stage": None,
            "last_msg_at": ts, "msg_ts": ts, "msg_sender": sender, "msg_body": "hi", **kw}


def _contacts():
    return [
        # Old Marketplace, a real ZIP: hidden until the operator turns that source on.
        _c("https://www.facebook.com/messages/t/1", "fb_abdel", buyer_name="Old Buyer", zip="30301", quantity=40),
        # Mohamed's account, a trusted point written by the chat gazetteer. We answered last.
        _c("https://www.facebook.com/messages/t/2", "fb_mohamed", buyer_name="Muse Buyer", sender="seller",
           lat=40.0, lon=-75.0, geo_source="chat_gazetteer", geo_precision="city", city="Philadelphia", state="PA",
           quantity=6000, hours_ago=30),
        # A legacy pair with no geo_source = a state centroid: never trusted. State only -> unknown.
        _c("sms:+16025550111", "quo", "sms", buyer_name="Text Buyer", phone="+16025550111", state="AZ",
           lat=34.0, lon=-111.0, quantity=200),
        # eBay, city + state resolve through the table.
        _c("ebay:conv/9", "ebay_main", "ebay", buyer_name="ebayer", email="e@example.com", city="Boise", state="ID",
           hours_ago=24 * 40),
    ]


def _inquiries():
    return [
        {"id": 22, "kind": "buy", "name": "Inq One", "phone": "(480) 555-0101", "email": None, "zip_code": "85001",
         "quantity_interested": 300, "status": "new", "message": "Need 300 chairs", "created_at": NOW,
         "lot_id": "L1", "photo_keys": ["k"], "attr_referrer": "x"},
        {"id": 23, "kind": "buy", "name": "No Zip", "phone": None, "email": "nz@example.com", "zip_code": None,
         "quantity_interested": None, "status": "contacted", "message": "hello", "created_at": NOW},
        {"id": 24, "kind": "buy", "name": "Platform", "phone": None, "email": "p@example.com", "zip_code": None,
         "quantity_interested": None, "status": "new", "message": "[PLATFORM PAGE] access", "created_at": NOW},
    ]


def _subscribers():
    return [
        {"id": 5, "name": "Sub One", "email": "s1@example.com", "phone": None, "city": None, "state": None,
         "zip_code": "30301", "quantity_wanted": 120, "status": "new", "source": "site_listings",
         "created_at": NOW - timedelta(days=3), "notes": "private"},
        {"id": 6, "name": "Gone", "email": "g@example.com", "phone": None, "city": None, "state": None,
         "zip_code": "30301", "quantity_wanted": 10, "status": "unsubscribed", "source": "site_updates",
         "created_at": NOW},
    ]


def _lots():
    return [
        {"lot_id": "L1", "title": "Banquet chairs", "city": "Boise", "state": "ID", "zip_code": None,
         "quantity_remaining": 500, "price_per_chair": 12, "fake_sold_out": False,
         "storage_note": "GATE 4321 unit 9", "pickup_address": "1 Secret St"},
        {"lot_id": "L2", "title": "Hidden", "city": "Boise", "state": "ID", "zip_code": None,
         "quantity_remaining": 90, "fake_sold_out": True, "storage_note": "GATE 9999"},
    ]


def build(**kw):
    return sales_map.build(_contacts(), _inquiries(), _subscribers(), _lots(), resolve=_resolve, **kw)


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(sales_map, "_contacts", _contacts)
    monkeypatch.setattr(sales_map, "_inquiries", _inquiries)
    monkeypatch.setattr(sales_map, "_subscribers", _subscribers)
    monkeypatch.setattr(sales_map, "_lots", _lots)
    monkeypatch.setattr(sales_map, "_resolve", _resolve)
    yield
    readcache.invalidate_all()
    auth_svc.reset_caches()


def _names(items):
    return sorted(i["name"] for i in items)


# ───────── the builder (pure) ─────────

def test_sources_map_from_the_account():
    src = sales_map.source_of
    assert src({"account_id": "fb_abdel", "platform": "facebook"}) == "old_marketplace"
    assert src({"account_id": "fb_mohamed", "platform": "sms"}) == "fb_mohamed"
    assert src({"account_id": "fb_page", "platform": "facebook"}) == "fb_page"
    assert src({"account_id": "quo", "platform": "sms"}) == src({"account_id": "gv_inbound", "platform": "sms"}) == "text"
    assert src({"account_id": "site_form", "platform": "email"}) == "site"
    assert src({"account_id": "ebay_main", "platform": "ebay"}) == "ebay"
    assert src({"account_id": None, "platform": "email"}) == src({"account_id": "smartlead", "platform": "sms"}) == "email"
    assert src({"account_id": None, "platform": "facebook"}) == "old_marketplace"
    assert src({"account_id": "craigslist_main", "platform": "sms"}) == "craigslist"
    assert src({"account_id": "new_thing", "platform": "sms"}) == "other"


def test_payload_shape_and_three_layers():
    out = build()
    assert set(out) == {"layers", "lots", "unknown", "counts", "sources", "lot_chips"}
    assert set(out["layers"]) == {"inquiries", "subscribers", "buyers"}
    assert _names(out["layers"]["inquiries"]) == ["Inq One"]
    assert _names(out["layers"]["subscribers"]) == ["Sub One"]          # an unsubscribed person is not a pin
    assert _names(out["layers"]["buyers"]) == ["Muse Buyer", "ebayer"]
    pin = out["layers"]["inquiries"][0]
    assert set(pin) == {"layer", "key", "id", "name", "phone", "email", "place", "chairs", "sources", "last_at",
                        "waiting", "status", "detail", "lat", "lon", "precision", "lots"}
    assert (pin["lat"], pin["lon"], pin["precision"], pin["chairs"], pin["waiting"]) == (33.45, -112.07, "zip", 300, True)
    assert [s["key"] for s in out["sources"]] == list(sales_map.SOURCES)
    assert {s["key"]: s["default"] for s in out["sources"]}["old_marketplace"] is False


def test_old_marketplace_is_off_by_default_and_on_when_asked():
    assert "Old Buyer" not in json.dumps(build(), default=str)
    out = build(sources=["old_marketplace"])
    assert _names(out["layers"]["buyers"]) == ["Old Buyer"]
    assert out["layers"]["inquiries"] == [] and out["layers"]["subscribers"] == []      # they are `site`
    counts = {s["key"]: s["count"] for s in build()["sources"]}
    assert counts["old_marketplace"] == 1 and counts["site"] == 3                       # counted even when off


def test_a_point_is_trusted_only_with_a_geo_source():
    out = build()
    muse = next(i for i in out["layers"]["buyers"] if i["name"] == "Muse Buyer")
    assert (muse["lat"], muse["lon"], muse["precision"]) == (40.0, -75.0, "city")
    # `Text Buyer` has a lat/lon pair with no geo_source and only a state: not a pin.
    assert "Text Buyer" not in _names(out["layers"]["buyers"])
    assert next(u for u in out["unknown"] if u["name"] == "Text Buyer")["place"] == "AZ"


def test_people_without_a_location_are_listed_never_dropped():
    out = build()
    assert _names(out["unknown"]) == ["No Zip", "Text Buyer"]
    assert all(u["lat"] is None and u["lon"] is None for u in out["unknown"])
    assert out["counts"] == {"on_map": 4, "unknown": 2, "inquiries": 1, "subscribers": 1, "buyers": 2, "lots": 1}


def test_filters_min_chairs_waiting_and_dates():
    assert _names(build(min_chairs=250)["layers"]["buyers"]) == ["Muse Buyer"]
    assert build(min_chairs=250)["unknown"] == []                         # no chair count = below any minimum
    waiting = build(waiting=True)
    assert _names(waiting["layers"]["buyers"]) == ["ebayer"]              # we answered Muse Buyer last
    assert _names(waiting["layers"]["inquiries"]) == ["Inq One"] and _names(waiting["unknown"]) == ["Text Buyer"]
    recent = build(since="2026-12-10")
    assert _names(recent["layers"]["buyers"]) == ["Muse Buyer"] and recent["layers"]["subscribers"] != []
    assert _names(build(until="2026-11-30")["layers"]["buyers"]) == ["ebayer"]
    assert _names(build(sources=["ebay", "fb_mohamed"])["unknown"]) == []


def test_lots_are_catalog_lots_through_an_allow_list():
    lots = build()["lots"]
    assert [l["lot_id"] for l in lots] == ["L1"]                          # fake_sold_out is not stock
    assert set(lots[0]) == {"lot_id", "title", "place", "quantity", "price_per_chair", "lat", "lon"}
    blob = json.dumps(build(sources=list(sales_map.SOURCES)), default=str)
    for secret in ("storage_note", "GATE", "4321", "Secret St", "pickup_address", "photo_keys", "attr_referrer", "private"):
        assert secret not in blob, secret


def test_the_module_reads_no_storage_note_and_writes_nothing():
    src = Path("automation/sales_map.py").read_text()
    code = re.sub(r"#.*", "", re.sub(r'""".*?"""', "", src, flags=re.S))
    assert "storage_note" not in code and "pickup_address" not in code
    for verb in ("INSERT", "UPDATE", "DELETE", "psycopg"):
        assert verb not in code, verb
    assert "list_catalog_feed" in code                                    # no second sellable-lots query


# ───────── the API ─────────

def test_api_answers_the_default_view_and_takes_the_filters():
    c = TestClient(app)
    out = c.get("/api/sales-map").json()
    assert out["counts"]["on_map"] == 4 and out["counts"]["unknown"] == 2
    assert "Old Buyer" not in json.dumps(out)
    out = c.get("/api/sales-map", params={"sources": "old_marketplace,ebay", "min_chairs": 10}).json()
    assert _names(out["layers"]["buyers"]) == ["Old Buyer"]
    assert c.get("/api/sales-map", params={"waiting": 1, "since": "2026-12-10"}).json()["counts"]["buyers"] == 0
    assert c.get("/api/sales-map", params={"sources": "nope"}).status_code == 400
    assert c.get("/api/sales-map", params={"since": "yesterday"}).status_code == 400


def test_api_is_behind_the_admin_wall(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    r = TestClient(app).get("/api/sales-map", follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401, 403)


# ───────── the pane ─────────

def test_map_pane_ships_layers_filters_count_and_unknown_list():
    html = TestClient(app).get("/admin").text
    m = re.search(r'<section class="panel" data-pane="map"[^>]*>(.*?)</section>', html, re.S)
    assert m, "map pane missing"
    pane = m.group(1)
    assert "/static/admin/salesmap.css" in pane and 'class="controls' in pane
    assert re.findall(r'data-layer="([a-z]+)"', pane) == ["inquiries", "subscribers", "buyers", "lots"]
    for el in ("smap-map", "smap-sources", "smap-since", "smap-until", "smap-min", "smap-waiting", "smap-count",
               "smap-unknown", "smap-drawer"):
        assert f'id="{el}"' in pane, el
    assert "storage_note" not in pane
    assert 'data-tab="map"' not in html, "Map is a Sales view, not a rail tab"


def test_map_css_and_js_follow_the_admin_rules():
    c = TestClient(app)
    assert c.get("/static/admin/salesmap.css").status_code == 200
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "salesmap.css").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "salesmap.css: use a token"
    js = (ADMIN / "salesmap.js").read_text()
    assert "fetch(" not in js and "apiFetch" not in js
    assert "from '../ui/state.js'" in js and "./shell.js" not in js
    assert "AdminMap.mount" in js and "maplibre" not in js.lower()        # the admin maps are Leaflet
    assert "from './sales_ui.js'" in js                                    # the same row + notes pattern
