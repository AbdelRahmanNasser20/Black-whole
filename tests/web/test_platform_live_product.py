"""The /platform "live product" window (operator ask 2026-12-11).

  Deals          = the real /deals page, embedded (/deals?embed=1): same filters, cards/table/map,
                   same policy, same renderers — no third copy of the feed.
  Great deals    = comps-scored lots from /platform/api/great-deals: a teaser for everyone,
                   the full list for a Standard account (tests/platform/test_great_deals.py).
  Saved searches = preset templates (finds_store.STARTERS + the Chairs-feed shaped preset) and the
                   visitor's own searches (finds_store, the one store). One click opens it in Deals.
  Marketplace CRM = the redacted snapshot: buyer list + lot↔buyer map + listings. No buyer
                   names, phones, emails, message text or exact addresses.
"""
import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation.web import platform_api, public_deals, public_sold
from automation.web import auth as auth_svc
from automation.web.app import app

app_module = sys.modules["automation.web.app"]
WEB = Path("automation/web")
PF = WEB / "static/site/platform"
TEMPLATE = (WEB / "templates/platform.html").read_text()
SHELL_JS = (WEB / "static/site/platform.js").read_text()
WINDOW_JS = (PF / "window.js").read_text()
FEED_JS = (WEB / "static/deals/feed.js").read_text()
SECTIONS = ("deals", "great", "searches", "buyers", "sites")


@pytest.fixture(autouse=True)
def _no_auth(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    monkeypatch.setattr(platform_api, "stats", lambda: None)
    monkeypatch.setattr(public_sold, "headline", lambda: None)
    yield
    auth_svc.reset_caches()


def _client():
    return TestClient(app, base_url="https://testserver")


def _page() -> str:
    r = _client().get("/platform")
    assert r.status_code == 200
    return r.text


def _pane(html, name):
    return html.split(f'id="pf-pane-{name}"', 1)[1].split('role="tabpanel"', 1)[0]


# ───────────────────────── the window ─────────────────────────

def test_window_has_the_five_sections_in_order():
    html = _page()
    side = html.split('class="pf-side-nav"', 1)[1].split("</aside>", 1)[0]
    assert re.findall(r'data-tab="(\w+)"', side) == list(SECTIONS)
    for name in SECTIONS:
        pane = html.split(f'id="pf-pane-{name}"', 1)[1].split(">", 1)[0]
        assert ("hidden" in pane) == (name != "deals"), name


def test_deals_is_the_real_deals_page_embedded():
    pane = _pane(_page(), "deals")
    m = re.search(r'<iframe[^>]*id="pf-deals-frame"[^>]*>', pane)
    assert m, "the Deals section embeds the real page"
    tag = m.group(0)
    assert 'src="/deals?embed=1"' in tag and 'loading="lazy"' in tag and "title=" in tag
    assert 'href="/deals"' in pane, "a way out to the full page"
    # the window owns no second copy of the feed: no lots renderer of its own
    for src in (SHELL_JS, WINDOW_JS):
        assert "renderCards" not in src and "renderTable" not in src and "/deals/api/lots" not in src


def test_embed_mode_of_deals():
    c = _client()
    plain = c.get("/deals").text
    assert "<base " not in plain and "is-embed" not in plain
    embed = c.get("/deals?embed=1").text
    assert '<base target="_top">' in embed, "a lot link leaves the frame"
    assert "is-embed" in embed.split("<body", 1)[1].split(">", 1)[0]
    assert '<meta name="robots" content="noindex,follow">' in embed
    # the URL keeps embed=1 across the feed's own history rewrites
    keys = FEED_JS.split("const KEYS = [", 1)[1].split("]", 1)[0]
    assert "'embed'" in keys
    assert "'embed'" not in FEED_JS.split("const FILTER_KEYS = [", 1)[1].split("]", 1)[0], "never sent to the API"


def test_embed_can_only_be_framed_by_our_own_hosts(monkeypatch):
    from automation import config
    c = _client()
    r = c.get("/deals?embed=1")
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["content-security-policy"] == "frame-ancestors 'self'"
    # host split on: the landing frame works on both hosts
    monkeypatch.setattr(config, "PLATFORM_HOST", "surpluslens.com")
    monkeypatch.setattr(config, "PLATFORM_BASE_URL", "https://surpluslens.com")
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://black-whole.com")
    r = c.get("/deals?embed=1")
    assert r.headers["content-security-policy"] == \
        "frame-ancestors 'self' https://surpluslens.com https://black-whole.com"
    assert r.headers["x-frame-options"] == "SAMEORIGIN"


def test_great_deals_pane_is_a_teaser_with_an_honest_upgrade():
    html = _page()
    pane = _pane(html, "great")
    for slot in ("pf-gd-list", "pf-gd-lock", "pf-gd-count"):
        assert f'id="{slot}"' in pane, slot
    assert 'href="/platform#pricing"' in pane or 'href="#pricing"' in pane
    assert "/platform/api/great-deals" in WINDOW_JS
    # no invented number: the count slots are empty in the HTML, filled from the endpoint
    assert TEMPLATE.split('id="pf-gd-count"', 1)[1].split("</span>", 1)[0].split(">", 1)[1].strip() == ""
    # the locked rows are placeholders: no real lot text is ever sent to be blurred
    lock = WINDOW_JS.split("function lockedRows(", 1)[1].split("\n}\n", 1)[0]
    assert "title" not in lock and "url" not in lock


def test_saved_searches_reuse_the_one_store():
    pane = _pane(_page(), "searches")
    assert 'id="pf-ss-presets"' in pane and 'id="pf-ss-mine"' in pane and 'id="pf-ss-save"' in pane
    imp = WINDOW_JS.split("from './finds_store.js'", 1)[0].rsplit("import", 1)[1]
    for name in ("STARTERS", "readPending", "addPending", "removePending", "toQuery", "fromParams", "describe"):
        assert name in imp, name
    assert "localStorage" not in WINDOW_JS, "the store module owns storage"
    # the Chairs-feed shaped preset: seating, ranked by bid, in the table view
    assert "seating_furniture" in WINDOW_JS and "view: 'table'" in WINDOW_JS


def test_window_scripts_write_nothing_and_skip_the_admin_api():
    for src in (SHELL_JS, WINDOW_JS):
        assert not re.search(r"['\"`]/api/", src)
        assert "POST" not in src and "method:" not in src
        for verb in ("PATCH", "PUT", "DELETE"):
            assert verb not in src
        assert "storage_note" not in src


# ───────────────────────── the CRM snapshot ─────────────────────────

CRM = json.loads((PF / "crm.sample.json").read_text())
PII_KEYS = {"name", "first_name", "last_name", "phone", "email", "address", "street", "zip", "text",
            "profile", "profile_url", "fb_id", "handle"}


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def test_crm_snapshot_has_no_pii_keys():
    assert not (set(_keys(CRM)) & PII_KEYS), set(_keys(CRM)) & PII_KEYS


def test_crm_snapshot_carries_no_message_text_or_names():
    for b in CRM["buyers"]:
        assert set(b) <= {"id", "label", "about", "channel", "lot_id", "wants", "quantity_wanted",
                          "stage", "next_action", "thread", "draft"}, b["id"]
        assert re.fullmatch(r"Buyer \d+", b["label"]), b["label"]
        for m in b["thread"]:
            assert set(m) <= {"from", "mins_ago"}, m
        if "draft" in b:
            assert set(b["draft"]) == {"held_for"}, b["id"]
    raw = (PF / "crm.sample.json").read_text()
    for gone in ("Jacqui", "Terry", "Alieu", "Donald", "Magda", "Esther", "Wayne", "How much for 50"):
        assert gone not in raw, gone


def test_crm_pane_shows_buyers_map_and_listings():
    pane = _pane(_page(), "buyers")
    assert 'id="pf-crm-list"' in pane and 'id="pf-map-shell"' in pane and 'id="pf-inv-rows"' in pane
    assert "Snapshot" in pane.split('class="pf-pane-head"', 1)[1].split("</div>", 1)[0]
    assert "names and message text removed" in pane


def test_crm_scripts_never_render_a_name_or_message_text():
    map_js = (PF / "map.js").read_text()
    for src in (SHELL_JS, map_js):
        assert "b.name" not in src and ".text)" not in src.replace("textContent", ""), "label only"


def test_storage_note_never_reaches_the_window():
    html = _page()
    assert "storage_note" not in html
    for f in PF.glob("*.json"):
        assert "storage_note" not in f.read_text().replace(json.loads(f.read_text()).get("_note", ""), ""), f
