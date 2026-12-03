"""Sales › Customers: current CRM contacts + subscribers, one row per person (static/admin/customers.js)."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import lead_funnel
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    yield
    readcache.invalidate_all()
    auth_svc.reset_caches()


def test_customers_pane_and_sales_nav():
    html = TestClient(app).get("/admin").text
    m = re.search(r'<section class="panel" data-pane="customers"[^>]*>(.*?)</section>', html, re.S)
    assert m, "customers pane missing"
    pane = m.group(1)
    assert "/static/admin/customers.css" in pane and 'id="cust-map"' in pane
    assert re.search(r'<div[^>]*id="cust-list"[^>]*data-state="loading"', pane)
    assert re.findall(r'class="seg-btn(?: is-active)?" data-value="([a-z]+)"', pane) == ["all", "subscribers", "crm", "nomap"]
    assert 'data-sales-view="customers"' in html and "storage_note" not in pane


def test_customers_js_css_follow_the_admin_rules():
    c = TestClient(app)
    assert c.get("/static/admin/customers.css").status_code == 200
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "customers.css").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "customers.css: use a token"
    js = (ADMIN / "customers.js").read_text()
    assert "fetch(" not in js and "from '../ui/state.js'" in js and "./shell.js" not in js
    assert "escapeHtml(c.name" in js and "escapeHtml(c.email)" in js and "escapeHtml(c.source" in js
    shell = (ADMIN / "shell.js").read_text()
    assert "'chats', 'customers']" in shell and "KeyU: 'customers'" in shell


def test_customers_api_returns_the_merged_list(monkeypatch):
    rows = [{"id": "p:9512033185", "name": "James", "in_crm": True, "subscriber": "active", "lat": 34.5, "lon": -117.2}]
    monkeypatch.setattr(lead_funnel, "customers", lambda: rows)
    r = TestClient(app).get("/api/customers")
    assert r.status_code == 200 and r.json() == {"items": rows}


def test_old_facebook_marketplace_contacts_are_left_out(monkeypatch):
    seen = []
    monkeypatch.setattr(lead_funnel.db, "fetch_all", lambda sql, params=None: seen.append(sql) or [])
    assert lead_funnel.customers() == []
    assert "platform = 'facebook' AND coalesce(account_id, '') <> 'fb_page'" in seen[0]


def test_buyer_forms_carry_the_consent_box_and_privacy_says_so():
    c = TestClient(app)
    for path in ("/about", "/privacy"):
        assert c.get(path).status_code == 200
    assert 'name="sms_consent"' in c.get("/about").text
    assert "Reply STOP" in c.get("/privacy").text
    tpl = Path("automation/web/templates")
    assert (tpl / "listing_detail.html").read_text().count('include "_sms_consent.html"') == 2
    assert 'include "_sms_consent.html"' in (tpl / "landing.html").read_text()
    assert "sms_consent" not in (tpl / "sell.html").read_text()
