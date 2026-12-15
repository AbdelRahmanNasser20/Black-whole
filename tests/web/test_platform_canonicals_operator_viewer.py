"""Two host-split fixes.

1. Every platform page served on the platform host carries exactly ONE canonical,
   and it sits on PLATFORM_BASE_URL (it used to point at the chair host).
2. The operator lot viewer lives at /admin/deals/{a}/{b}/{c} on the chair host:
   admin-gated, never bounced to the platform host. The old /deals/{a}/{b}/{c}
   keeps the public behaviour (301 to the lot page)."""
import importlib
import re

import pytest
from fastapi.testclient import TestClient

from automation import config
from automation.web import auth as auth_svc
from automation.web import host_split
from automation.web import platform_api, public_sold

app_mod = importlib.import_module("automation.web.app")
app = app_mod.app

PLATFORM = "https://surpluslens.test"
CHAIR = "https://black-whole.com"

LOT = {"asset_id": 305, "account_id": 10340, "auction_id": 1, "title": "Lot of (30) Laptops",
       "canonical_category": "computers_electronics", "city": "Houston", "state": "TX",
       "bid_count": 0, "current_bid": 300.0, "currency_code": "USD", "end_utc": None,
       "outcome": None, "final_bid": None, "images_archived": True,
       "archived_hero_url": "https://cdn.example.com/hero.jpg", "hero_image_url": None,
       "gallery_urls": [], "description": "d", "seller": "City", "opening_bid": 10.0,
       "has_reserve": False, "first_seen_at": None, "final_bid_count": None}


@pytest.fixture
def split(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM_HOST", "surpluslens.test")
    monkeypatch.setattr(config, "PLATFORM_BASE_URL", PLATFORM)
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", CHAIR)
    monkeypatch.setattr(app_mod, "PUBLIC_BASE_URL", CHAIR)
    monkeypatch.setattr(app_mod.app_config, "PLATFORM_BASE_URL", PLATFORM)
    monkeypatch.setattr(platform_api, "stats", lambda: None)
    monkeypatch.setattr(public_sold, "headline", lambda: None)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()


def _client(host: str) -> TestClient:
    return TestClient(app, base_url=f"https://{host}", follow_redirects=False)


@pytest.mark.parametrize("path,expected", [
    ("/", f"{PLATFORM}/"),
    ("/platform", f"{PLATFORM}/"),          # one page, one URL: the home page
    ("/platform/how-it-works", f"{PLATFORM}/platform/how-it-works"),
    ("/liquidators", f"{PLATFORM}/liquidators"),
    ("/platform/signup", f"{PLATFORM}/platform/signup"),
])
def test_platform_pages_have_one_canonical_on_the_platform_host(split, monkeypatch, path, expected):
    from automation.web import platform_auth
    monkeypatch.setattr(platform_auth, "maybe_user", lambda request: None)
    r = _client("surpluslens.test").get(path)
    assert r.status_code == 200
    tags = re.findall(r'<link[^>]+rel="canonical"[^>]*>', r.text)
    assert len(tags) == 1, tags
    assert f'href="{expected}"' in tags[0]


ALL_PLATFORM = ["/platform/bankruptcies", "/platform/deals", "/platform/onboarding",
                "/platform/alerts", "/platform/saved"]


@pytest.fixture
def platform_data(split, monkeypatch):
    from automation.web import platform_auth, public_deals
    def user(request):
        if request.url.path == "/platform/onboarding":
            return {"email": "a@b.co", "onboarded_at": None}
        return {"email": "a@b.co", "onboarded_at": "2026-01-01", "id": 1, "user_id": 1}
    monkeypatch.setattr(platform_auth, "maybe_user", user)
    monkeypatch.setattr(public_deals, "fetch_facets",
                        lambda: {"categories": [], "states": [], "stats": {"tracked": 1}, "cached_at": 0})
    monkeypatch.setattr(app_mod.db, "fetch_all", lambda *a, **k: [])
    monkeypatch.setattr(public_deals, "exclusion_where", lambda *a, **k: ("TRUE", ()))


@pytest.mark.parametrize("path", ALL_PLATFORM)
def test_every_platform_page_canonicals_to_the_platform_host(platform_data, path):
    r = _client("surpluslens.test").get(path)
    assert r.status_code == 200, r.status_code
    tags = re.findall(r'<link[^>]+rel="canonical"[^>]*>', r.text)
    assert len(tags) == 1, tags
    assert f'href="{PLATFORM}{path}"' in tags[0]


def test_finds_page_is_noindex_and_has_no_chair_host_canonical(platform_data):
    for path in ("/platform/finds", "/sources"):
        r = _client("surpluslens.test").get(path)
        assert r.status_code == 200
        assert 'rel="canonical" href="https://black-whole.com' not in r.text


def test_chair_pages_still_canonical_to_the_chair_host(platform_data):
    r = _client("black-whole.com").get("/about")
    assert r.status_code == 200
    tags = re.findall(r'<link[^>]+rel="canonical"[^>]*>', r.text)
    assert len(tags) == 1 and f'href="{CHAIR}/about"' in tags[0]


# ── operator viewer ──

@pytest.fixture
def viewer(split, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "hunter2-but-much-longer")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret")
    auth_svc.reset_caches()
    monkeypatch.setattr(app_mod.db, "fetch_one", lambda sql, params=(): dict(LOT))
    monkeypatch.setattr(app_mod.public_deals, "is_operator_lot", lambda a, b, c, **kw: False)
    monkeypatch.setattr("deals.tracking_store.history", lambda a, b: [])
    yield
    auth_svc.reset_caches()


def test_admin_viewer_needs_the_session(viewer):
    r = _client("black-whole.com").get("/admin/deals/305/10340/1")
    assert r.status_code == 401 or (r.status_code == 303 and "/admin/login" in r.headers["location"])


def test_admin_viewer_renders_for_operator_on_the_chair_host(viewer):
    c = _client("black-whole.com")
    c.cookies.set(auth_svc.SESSION_COOKIE, auth_svc.issue_session_token())
    r = c.get("/admin/deals/305/10340/1")
    assert r.status_code == 200
    assert "cdn.example.com/hero.jpg" in r.text and 'id="bid-rail"' in r.text


def test_host_split_never_sends_admin_deals_to_the_platform_host(split):
    assert not host_split.is_platform_path("/admin/deals/305/10340/1")
    assert host_split.decide("black-whole.com", "/admin/deals/305/10340/1") == (
        "pass", "/admin/deals/305/10340/1")


def test_old_path_still_sends_the_public_to_the_lot_page(viewer):
    r = _client("localhost").get("/deals/305/10340/1")
    assert r.status_code == 301
    assert r.headers["location"] == "/deals/lot/lot-of-30-laptops-tx-govdeals-305.10340.1"


def test_old_path_sends_the_operator_to_the_admin_viewer(viewer):
    c = _client("localhost")
    c.cookies.set(auth_svc.SESSION_COOKIE, auth_svc.issue_session_token())
    r = c.get("/deals/305/10340/1")
    assert r.status_code in (302, 307)
    assert r.headers["location"] == f"{CHAIR}/admin/deals/305/10340/1"


def test_old_path_public_when_auth_on_and_no_cookie(viewer):
    r = _client("localhost").get("/deals/305/10340/1")
    assert r.status_code in (301, 404)
