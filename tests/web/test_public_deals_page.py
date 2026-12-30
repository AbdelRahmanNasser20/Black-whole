"""Public /deals feed shell (plan §6): the ids Workstream D's map builds against, the shared-shell assets,
the server-shipped skeleton, and the hard rules (noindex, no <img>, no storefront chrome, no storage_note)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation.web import auth as auth_svc
from automation.web.app import app


@pytest.fixture(autouse=True)
def _no_auth(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    yield
    auth_svc.reset_caches()


def test_deals_page_shell():
    html = TestClient(app).get("/deals").text
    from automation.config import PLATFORM_BRAND
    assert f"<title>{PLATFORM_BRAND} — live government surplus lots" in html
    # §6 "Produces" contract — D's map.js queries these ids
    for el_id in ("feed-q", "feed-chips", "feed-controls", "feed-sort", "feed-state", "feed-view-toggle",
                  "feed-count", "feed-filters", "feed-grid", "feed-more", "feed-rail", "feed-map", "feed-map-panel"):
        assert f'id="{el_id}"' in html, el_id
    # the plain page is indexed since 2026-11-15 (filter / page / view variants are not)
    assert 'name="robots" content="index,follow"' in html
    assert "/static/deals/feed.js" in html and "/static/ui/state.js" in html
    assert "/static/deals_public.js" not in html and "/static/deals_public.css" not in html
    # server-shipped skeleton so the first paint is the grid's twin, not an empty box
    assert 'class="sk-card"' in html
    assert 'id="feed-grid" class="grid feed-grid" data-state="loading"' in html
    # the "what this is" block moved to the platform landing (2026-12-10)
    assert 'id="feed-about"' not in html
    # hard rules: no chair-storefront chrome, no photos, no private fields, no "Loading…" text
    assert "Sell Your Chairs" not in html and "<img" not in html
    assert "storage_note" not in html
    assert "Loading…" not in html


def test_deals_feed_assets_are_served():
    c = TestClient(app)
    assert c.get("/static/deals/feed.js").status_code == 200
    assert c.get("/static/deals/feed.css").status_code == 200
    assert c.get("/static/deals_public.js").status_code == 404
    assert c.get("/static/deals_public.css").status_code == 404


def test_deals_page_offers_biggest_lots_first_and_the_minus_word_hint():
    html = TestClient(app).get("/deals").text
    assert '<option value="qty">Biggest lots first</option>' in html
    assert html.count("-cover") >= 2                     # both search boxes show the "-word" syntax
    js = (Path(auth_svc.__file__).parent / "static" / "deals" / "feed.js").read_text()
    assert "sort: 'ends'" not in js                      # no client default: the server picks (qty for a keyword)
    assert "body.sort" in js or "lastBody.sort" in js    # the control shows the sort that ran
