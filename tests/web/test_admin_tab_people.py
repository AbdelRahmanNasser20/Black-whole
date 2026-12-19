"""Sales › Customers: one row per person over the CRM `contacts` + `messages` tables
(automation/customers_store.py, /api/people, static/admin/people.js). No DB: the two readers are faked."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import customers_store as store
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
FB = "https://www.facebook.com/messages/t/111"


def _row(thread_url, platform, *, sender=None, hours_ago=0, body="hi", **kw):
    ts = NOW - timedelta(hours=hours_ago) if sender else None
    return {"thread_url": thread_url, "platform": platform, "buyer_name": None, "phone": None, "email": None,
            "city": None, "state": None, "quantity": None, "summary": None, "pipeline_stage": None,
            "last_msg_at": ts, "msg_ts": ts, "msg_sender": sender, "msg_body": body if sender else None, **kw}


def _rows():
    return [
        # Dana: two threads, one phone written two ways. Her newest message is OURS (the text).
        _row(FB, "facebook", sender="buyer", hours_ago=5, body="Do you still have the chairs?",
             buyer_name="Dana Lee", phone="(404) 555-0100", city="Atlanta", state="GA", quantity=200,
             pipeline_stage="qualifying", summary="Church, wants 200"),
        _row("sms:+14045550100", "sms", sender="seller", hours_ago=1, body="Yes, 200 are here.", quantity=350),
        # Omar: one eBay thread, HTML body, he wrote last.
        _row("ebay:conv/omar1", "ebay", sender="buyer", hours_ago=30, buyer_name="omar77", email="Omar@Example.com",
             body="<html><head><style>p{color:red}</style></head><body><p>Is pickup&nbsp;OK &amp; when?</p></body></html>"),
        # Only a phone, no message: still a person. A shell with nothing is not.
        _row("manual:phx-2", "facebook", buyer_name="Phone Only", phone="16025550111", account_id="fb_page"),
        _row("fb_page:t_9", "facebook"),
    ]


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(store, "_rows", _rows)
    monkeypatch.setattr(store, "_messages", lambda urls: [
        {"thread_url": "sms:+14045550100", "ts": NOW - timedelta(hours=1), "sender": "seller",
         "body": "Yes, 200 are here.", "media_count": 0},
        {"thread_url": FB, "ts": NOW - timedelta(hours=5), "sender": "buyer",
         "body": "<div>Do you still have the <b>chairs</b>?</div>" + "x" * 5000, "media_count": 2},
    ])
    yield
    readcache.invalidate_all()
    auth_svc.reset_caches()


# ───────── the store (pure) ─────────

def test_two_threads_with_one_phone_are_one_person():
    people = {p["key"]: p for p in store.group_people(_rows())}
    assert set(people) == {"4045550100", "omar@example.com", "6025550111"}       # the empty shell is skipped
    dana = people["4045550100"]
    assert dana["name"] == "Dana Lee" and dana["threads"] == 2 and dana["channels"] == ["facebook", "sms"]
    assert dana["chairs"] == 350 and dana["city"] == "Atlanta" and dana["stage"] == "qualifying"
    assert dana["last_snippet"] == "Yes, 200 are here." and dana["last_at"] == NOW - timedelta(hours=1)


def test_waiting_on_follows_the_newest_message_across_threads():
    people = store.group_people(_rows())
    assert [(p["key"], p["waiting_on"]) for p in people] == [
        ("omar@example.com", "us"),          # waiting on us sorts first, even though it is older
        ("4045550100", "them"),              # she wrote on Facebook, we answered by text afterwards
        ("6025550111", "them"),              # no message at all
    ]


def test_html_bodies_become_text_and_snippets_are_short():
    omar = store.group_people(_rows())[0]
    assert omar["last_snippet"] == "Is pickup OK & when?"
    assert store.to_text("plain 5 < 6 text") == "plain 5 < 6 text"
    long_row = _row("cl:1", "craigslist", sender="buyer", body="word " * 200)
    assert len(store.group_people([long_row])[0]["last_snippet"]) <= store.SNIPPET_CHARS


def test_search_and_filters():
    people = store.group_people(_rows())
    keys = lambda **kw: [p["key"] for p in store.filter_people(people, **kw)]  # noqa: E731
    assert keys(q="dana") == ["4045550100"] and keys(q="atlanta ga") == ["4045550100"]
    assert keys(q="404-555") == ["4045550100"] and keys(q="OMAR@example") == ["omar@example.com"]
    assert keys(q="nobody") == []
    assert keys(waiting="us") == ["omar@example.com"] and len(keys(waiting="them")) == 2
    assert keys(channel="sms") == ["4045550100"]


def test_open_url_only_for_real_links():
    assert store.open_url(FB) == FB
    assert store.open_url("sms:+14045550100") == "https://voice.google.com/u/0/messages?itemId=t.%2B14045550100"
    for none in ("ebay:conv/omar1", "fb_page:t_9", "email:a@b.co", "javascript:alert(1)", "http://www.facebook.com/x"):
        assert store.open_url(none) is None, none


def test_the_queries_hide_hidden_rows_and_never_touch_inventory():
    sql = (store._ROWS_SQL + store._MESSAGES_SQL).lower()
    assert "not coalesce(c.is_hidden, false)" in sql
    assert "inventory" not in sql and "storage_note" not in sql
    assert not re.search(r"\b(insert|update|delete)\b", sql)


# ───────── the endpoints ─────────

def test_people_api_lists_filters_and_pages():
    c = TestClient(app)
    data = c.get("/api/people").json()
    assert data["total"] == 3 and [p["name"] for p in data["items"]] == ["omar77", "Dana Lee", "Phone Only"]
    assert "thread_urls" not in data["items"][0]
    assert c.get("/api/people?waiting=us").json()["total"] == 1
    assert c.get("/api/people?q=dana&channel=sms").json()["items"][0]["key"] == "4045550100"
    page = c.get("/api/people?limit=1&offset=1").json()
    assert page["total"] == 3 and [p["name"] for p in page["items"]] == ["Dana Lee"]
    assert c.get("/api/people?waiting=bogus").status_code == 400


def test_people_stats():
    out = TestClient(app).get("/api/people/stats").json()
    assert (out["people"], out["waiting_us"], out["by_channel"]) == (3, 1, {"facebook": 2, "ebay": 1, "sms": 1})


# ───────── the source filter (shared with Sales › Map) ─────────

def _with_old(monkeypatch):
    """The fixture people + two people who only ever wrote on the old Marketplace account."""
    extra = [_row("https://www.facebook.com/messages/t/901", "facebook", account_id="fb_abdel", sender="buyer",
                  hours_ago=2, buyer_name="Old One"),
             _row("https://www.facebook.com/messages/t/902", "facebook", sender="seller", hours_ago=3,
                  buyer_name="Old Two")]                                   # facebook + no account = old Marketplace
    monkeypatch.setattr(store, "_rows", lambda: _rows() + extra)


def test_source_of_reads_the_account_then_the_platform():
    src = store.source_of
    assert src({"account_id": "site_form", "platform": "sms"}) == "site"
    assert src({"account_id": "quo"}) == src({"account_id": "gv_inbound"}) == src({"platform": "sms"}) == "text"
    assert src({"account_id": "fb_page", "platform": "facebook"}) == "fb_page"
    assert src({"account_id": "fb_mohamed", "platform": "facebook"}) == "fb_mohamed"
    assert src({"account_id": "fb_abdel", "platform": "sms"}) == src({"platform": "facebook"}) == "old_marketplace"
    assert src({"account_id": "ebay_main"}) == "ebay" and src({"account_id": "craigslist_main"}) == "craigslist"
    assert src({"account_id": "usedpews"}) == "usedpews"
    assert src({"account_id": "smartlead"}) == src({"platform": "email"}) == "email"
    assert src({"account_id": "new_thing"}) == src({}) == "other"
    assert list(store.SOURCES)[-1] == "old_marketplace" and "old_marketplace" not in store.DEFAULT_SOURCES


def test_default_hides_people_who_are_only_on_the_old_marketplace(monkeypatch):
    _with_old(monkeypatch)
    c = TestClient(app)
    names = lambda url: sorted(p["name"] for p in c.get(url).json()["items"])  # noqa: E731
    assert names("/api/people") == ["Dana Lee", "Phone Only", "omar77"]
    # Dana has an old Marketplace thread AND a text thread: any source that is on keeps her visible.
    dana = next(p for p in c.get("/api/people").json()["items"] if p["name"] == "Dana Lee")
    assert dana["sources"] == ["old_marketplace", "text"]
    assert names("/api/people?sources=text") == ["Dana Lee"]
    assert names("/api/people?sources=old_marketplace") == ["Dana Lee", "Old One", "Old Two"]
    assert names("/api/people?sources=old_marketplace,ebay&waiting=us") == ["Old One", "omar77"]
    assert c.get("/api/people?sources=ebay,fb_page").json()["total"] == 2
    assert c.get("/api/people?sources=nope").status_code == 400
    assert c.get("/api/people/stats?sources=nope").status_code == 400


def test_chip_counts_and_totals_follow_the_active_sources(monkeypatch):
    _with_old(monkeypatch)
    c = TestClient(app)
    out = c.get("/api/people/stats").json()
    chips = {s["key"]: s for s in out["sources"]}
    assert [s["key"] for s in out["sources"]] == list(store.SOURCES)
    assert {k: s["count"] for k, s in chips.items() if s["count"]} == {
        "text": 1, "fb_page": 1, "ebay": 1, "old_marketplace": 3}            # a chip that is off still counts
    assert chips["old_marketplace"]["on"] is False and chips["old_marketplace"]["default"] is False
    assert chips["old_marketplace"]["label"] == "Old Marketplace (Abdel)" and chips["text"]["on"] is True
    assert (out["people"], out["waiting_us"]) == (3, 1)
    every = c.get("/api/people/stats", params={"sources": ",".join(store.SOURCES)}).json()
    assert (every["people"], every["waiting_us"]) == (5, 2)
    assert {s["key"] for s in every["sources"] if s["on"]} == set(store.SOURCES)
    old = c.get("/api/people/stats?sources=old_marketplace").json()
    assert (old["people"], old["waiting_us"], old["by_channel"]) == (3, 1, {"facebook": 3, "sms": 1})


def test_the_filter_is_server_side_and_the_choice_lives_in_the_url():
    js = (ADMIN / "people.js").read_text()
    ui = (ADMIN / "sales_ui.js").read_text()
    smap = (ADMIN / "salesmap.js").read_text()
    for view in (js, smap):                                   # one implementation, used by both views
        assert "readSources, writeSources, sourceChips, toggleSource} from './sales_ui.js'" in view
        assert "filter.sources = readSources();" in view and "writeSources(filter.sources);" in view
    assert "sp.set('sources', filter.sources.join(','))" in js and "'/api/people/stats' + (filter.sources" in js
    assert "getParams().src" in ui and "setParams({src: value})" in ui and "localStorage" in ui
    assert "row.hidden" not in js and "applySearch" not in js, "rows are filtered by the server, not hidden"
    html = TestClient(app).get("/admin").text
    assert 'id="ppl-sources"' in html and 'id="smap-sources"' in html


def test_person_api_merges_the_timeline_oldest_first():
    c = TestClient(app)
    p = c.get("/api/people/person", params={"key": "4045550100"}).json()
    assert p["name"] == "Dana Lee" and p["waiting_on"] == "them"
    assert [(t["platform"], t["open_url"] is not None) for t in p["thread_list"]] == [("sms", True), ("facebook", True)]
    first, last = p["timeline"]
    assert (first["from"], first["platform"], first["media"]) == ("them", "facebook", 2)
    assert first["body"].startswith("Do you still have the chairs ?") and len(first["body"]) == store.BODY_CHARS
    assert (last["from"], last["platform"], last["body"]) == ("us", "sms", "Yes, 200 are here.")
    assert c.get("/api/people/person", params={"key": "nobody"}).status_code == 404


def test_people_api_is_behind_the_admin_wall(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    for path in ("/api/people", "/api/people/stats", "/api/people/person?key=4045550100"):
        r = TestClient(app).get(path, follow_redirects=False)
        assert r.status_code in (302, 303, 307, 401, 403), path


# ───────── the pane ─────────

def test_people_pane_ships_skeleton_filters_and_own_css():
    html = TestClient(app).get("/admin").text
    m = re.search(r'<section class="panel" data-pane="people"[^>]*>(.*?)</section>', html, re.S)
    assert m, "people pane missing"
    pane = m.group(1)
    assert "/static/admin/people.css" in pane and 'class="controls' in pane
    assert re.search(r'<div[^>]*id="ppl-list"[^>]*data-state="loading"', pane) and "Loading" not in pane
    assert re.findall(r'class="seg-btn(?: is-active)?" data-value="([a-z]*)"', pane) == ["us", "them", ""]
    assert 'id="ppl-search"' in pane and 'id="ppl-channel"' in pane and 'id="ppl-drawer"' in pane
    assert "storage_note" not in pane
    assert 'data-tab="people"' not in html, "Customers is a Sales view, not a rail tab"


def test_people_css_and_js_follow_the_admin_rules():
    c = TestClient(app)
    assert c.get("/static/admin/people.css").status_code == 200
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "people.css").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "people.css: use a token"
    for legacy in ("--ink", "--line", "--bg-elev", "--ok)", "--err)"):
        assert legacy not in css, legacy
    js = (ADMIN / "people.js").read_text()
    assert "fetch(" not in js and "apiFetch" not in js and "withButtonLoading" not in js
    assert "from '../ui/state.js'" in js and "./shell.js" not in js
    # every stored value goes through an escape helper before it reaches innerHTML
    for needle in ("escapeHtml(m.body)", "escapeHtml(p.last_snippet", "escapeHtml(nameOf(p))", "escapeHtml(p.summary)"):
        assert needle in js, needle
    assert "e.key ===" not in js                # physical keys, like the shell
    assert "/^https:\\/\\//.test(t.open_url" in js
