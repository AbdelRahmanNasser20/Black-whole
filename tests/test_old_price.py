"""The crossed-out old price (automation/old_price.py). No DB."""
import sys

import pytest
from fastapi.testclient import TestClient

from automation import inventory, site_chat
from automation.old_price import old_price, pct_off
from automation.web import public_map, readcache
from automation.web.app import app

web = sys.modules["automation.web.app"]     # `automation.web.app` the name is the FastAPI object

LOT = {"lot_id": "9006", "title": "Mauve Banquet Chairs", "price_per_chair": 20, "quantity_remaining": 5,
       "status": "owned", "city": "Phoenix", "state": "AZ"}


def test_a_lowered_lot_has_an_old_price_and_a_percent():
    assert (old_price(LOT), pct_off(LOT)) == (28, 29)
    atl = {"lot_id": "31225-atl", "price_per_chair": 20}
    ohio = {"lot_id": "folder:Classico_Ovalback_Columbus_6500", "price_per_chair": 15}
    assert (old_price(atl), pct_off(atl), old_price(ohio), pct_off(ohio)) == (25, 20, 20, 25)


@pytest.mark.parametrize("change", [{"price_per_chair": 28}, {"price_per_chair": 30}, {"price_per_chair": None},
                                    {"lot_id": "other"}])
def test_no_false_discount(change):
    assert old_price({**LOT, **change}) is None and pct_off({**LOT, **change}) is None


def test_the_chat_card_carries_it():
    offer = site_chat.lot_cards([LOT], None, resolve=lambda *a: (None, None, None), distance=lambda *a: 0,
                                hero=lambda r: None, url=lambda r: "/x", unit=lambda r: "chair")
    assert offer["cards"][0]["old_price"] == "$28"


@pytest.mark.parametrize("path", ["/", "/listings", "/listings/9006"])
def test_the_pages_show_the_old_price_and_the_percent(path, monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    row = {**LOT, "subtitle": None, "zip_code": None, "chair_type": "Banquet Chairs", "quantity_original": 5,
           "locations": None, "hero_image_url": None, "image_urls": [], "folder_name": None, "hero_image": None,
           "description": None, "dimensions": None, "facebook_url": None, "ebay_url": None}
    readcache.invalidate_all()
    monkeypatch.setattr(inventory, "list_public", lambda: [row])
    monkeypatch.setattr(web, "_landing_data", lambda: {"counts": {"lots": 1, "chairs": 5, "cities": 1, "moved": 0},
                                                       "featured": [row]})
    monkeypatch.setattr(inventory, "list_sold_showcase", lambda *a, **k: [])
    monkeypatch.setattr(inventory, "get_by_slug_or_id", lambda *a, **k: row, raising=False)
    monkeypatch.setattr(inventory, "get", lambda lot_id: row)
    monkeypatch.setattr(public_map, "nearby", lambda lot_id, **k: {"origin": None, "items": []})
    html = TestClient(app).get(path).text
    assert '<s class="price-was">$28</s> $20' in html and "29% OFF" in html
