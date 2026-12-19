"""Sales > Inquiries: each row says where the ZIP is and how far the nearest
in-stock lot is. Pure helper (automation/lead_location.py) + the endpoint + the card."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import inventory, lead_location
from automation.web import auth as auth_svc, readcache
from automation.web.app import app

JS = Path("automation/web/static/admin/inquiries.js")

ZIPS = {"79930": ("El Paso", "TX", 31.8, -106.4), "85353": ("Tolleson", "AZ", 33.4, -112.2),
        "43215": ("Columbus", "OH", 39.9, -83.0)}


def zip_place(z):
    hit = ZIPS.get(z or "")
    return (hit[0], hit[1]) if hit else (None, None)


def resolve(city, state, z):
    hit = ZIPS.get(z or "")
    return (hit[2], hit[3], "zip") if hit else (None, None, None)


def flat(lat1, lon1, lat2, lon2):          # fake distance: 100 "miles" per degree of longitude
    return abs(lon1 - lon2) * 100


LOTS = [
    {"lot_id": "9006", "city": "Tolleson", "state": "AZ", "zip_code": "85353", "quantity_remaining": 300},
    {"lot_id": "col", "city": "Columbus", "state": "OH", "zip_code": "43215", "quantity_remaining": 6500},
    {"lot_id": "gone", "city": "El Paso", "state": "TX", "zip_code": "79930", "quantity_remaining": 0},
    {"lot_id": "fake", "city": "El Paso", "state": "TX", "zip_code": "79930", "quantity_remaining": 9,
     "fake_sold_out": True, "storage_note": "gate 1234"},
]


def annotate(items):
    return lead_location.annotate(items, LOTS, zip_place=zip_place, resolve=resolve, distance=flat)


def test_row_gets_city_state_and_the_nearest_in_stock_lot():
    q = annotate([{"id": 23, "zip_code": "79930"}])[0]
    assert q["place"] == "El Paso, TX"
    assert q["nearest"] == {"lot_id": "9006", "place": "Tolleson, AZ", "miles": 580}


def test_sold_out_and_fake_sold_out_lots_are_never_the_nearest():
    q = annotate([{"id": 1, "zip_code": "79930"}])[0]
    assert q["nearest"]["lot_id"] not in ("gone", "fake")
    assert "gate" not in repr(q)


def test_unknown_or_missing_zip_adds_nothing_and_never_raises():
    out = annotate([{"id": 1, "zip_code": "00000"}, {"id": 2, "zip_code": None}, {"id": 3}])
    assert all(q["place"] is None and q["nearest"] is None for q in out)

    def boom(*a):
        raise RuntimeError("pgeocode down")
    out = lead_location.annotate([{"id": 4, "zip_code": "79930"}], LOTS,
                                 zip_place=boom, resolve=boom, distance=flat)
    assert out[0]["place"] is None and out[0]["nearest"] is None


def test_endpoint_adds_place_and_nearest(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(inventory, "list_inquiries", lambda status=None: [
        {"id": 23, "kind": "buy", "status": "new", "name": "M", "zip_code": "79930"}])
    monkeypatch.setattr(inventory, "list_catalog_feed", lambda: LOTS)
    from automation.alerts import geo
    monkeypatch.setattr(geo, "zip_city_state", zip_place)
    monkeypatch.setattr(geo, "resolve_place", resolve)
    monkeypatch.setattr(geo, "haversine_miles", flat)
    item = TestClient(app).get("/api/inquiries").json()["items"][0]
    readcache.invalidate_all()
    assert item["place"] == "El Paso, TX"
    assert item["nearest"]["lot_id"] == "9006" and item["nearest"]["miles"] == 580


def test_card_shows_the_inquiry_number_the_place_and_the_distance():
    js = JS.read_text()
    assert "#${escapeHtml(q.id)}" in js
    assert "q.place" in js and "q.nearest" in js
