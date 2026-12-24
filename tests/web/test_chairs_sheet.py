"""GET /chairs.md: the public fact sheet of owned chairs. DB-free."""
import pytest
from fastapi.testclient import TestClient

from automation import inventory
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app


def _lot(**over):
    row = {
        "lot_id": "31225-atl", "slug": "1200-brown-chairs-atlanta-ga",
        "title": "Brown MTS Banquet Chairs — Atlanta, GA", "subtitle": "Chrome frames.",
        "description": "Used, good condition.", "price_per_chair": 25.0,
        "quantity_remaining": 1200, "status": "owned", "city": "Atlanta", "state": "GA",
        "storage_note": "GATE-4417", "pickup_address": "12 Secret St",
        "contact_phone": "555-0100", "govdeals_url": "https://www.govdeals.com/x",
        "govdeals_password": "hunter2", "seller_id": "SELLER-9",
    }
    row.update(over)
    return row


@pytest.fixture
def get(monkeypatch):
    # The admin wall is ON: the page must still be public.
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()

    def _get(*rows):
        readcache.invalidate_all()
        monkeypatch.setattr(inventory, "list_catalog_feed", lambda: list(rows))
        return TestClient(app, base_url="https://testserver").get("/chairs.md", follow_redirects=False)

    yield _get
    readcache.invalidate_all()
    auth_svc.reset_caches()


def test_public_page_shows_the_facts(get):
    r = get(_lot())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    for fact in ("Atlanta, GA", "1,200", "$25", "Used, good condition.",
                 "/listings/1200-brown-chairs-atlanta-ga"):
        assert fact in r.text


def test_private_fields_never_leave(get):
    text = get(_lot()).text
    for private in ("GATE-4417", "12 Secret St", "555-0100", "govdeals", "hunter2", "SELLER-9", "31225-atl"):
        assert private not in text


def test_unwon_lot_is_never_shown_as_stock(get):
    text = get(_lot(), _lot(title="Bid Lot", status="active_bid"),
               _lot(title="Hidden Lot", fake_sold_out=True)).text
    stock, coming = text.split("# Not in stock yet")
    assert "In stock: 1,200 chairs, lots: 1" in stock
    assert "Bid Lot" not in stock and "Bid Lot" in coming
    assert "Hidden Lot" not in text


def test_missing_fact_is_marked(get):
    assert "- Weight per chair: not recorded" in get(_lot()).text


def test_special_handling_comes_from_the_description(get):
    text = get(_lot(description="Good chairs.\nPlease note: pickup starts after January 4, 2027.")).text
    assert "- Special handling: pickup starts after January 4, 2027." in text
    assert "- Special handling: none" in get(_lot()).text


def test_listing_text_uses_the_usual_template(get):
    text = get(_lot()).text
    assert "Quantity available: 1,200" in text and "To get a quote, please reply with:" in text
