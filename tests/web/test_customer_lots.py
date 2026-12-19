"""Sales › Customers + Map: filter by the lot a person is after (automation/customer_lots.py).
No DB: the readers are faked."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import customer_lots as cl
from automation import customers_store as store
from automation import sales_map
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _c(thread_url, account_id, platform="sms", **kw):
    ts = NOW - timedelta(hours=1)
    return {"thread_url": thread_url, "platform": platform, "account_id": account_id, "buyer_name": None,
            "phone": None, "email": None, "city": None, "state": None, "zip": None, "lat": None, "lon": None,
            "geo_source": None, "geo_precision": None, "quantity": None, "summary": None, "pipeline_stage": None,
            "listing_lot_id": None, "fb_listing_title": None,
            "last_msg_at": ts, "msg_ts": ts, "msg_sender": "buyer", "msg_body": "hi", **kw}


def _rows():
    return [
        _c("sms:+14045550100", "quo", buyer_name="Explicit", phone="+14045550100", listing_lot_id="PHX"),
        _c("fb_page:t_1", "fb_page", "facebook", buyer_name="Listed", email="listed@example.com"),
        _c("sms:+16025550111", "site_form", buyer_name="Quoted", phone="(602) 555-0111"),
        _c("ebay:conv/1", "ebay_main", "ebay", buyer_name="Titled", email="t@example.com",
           fb_listing_title="Mauve  banquet chairs!"),
        _c("ebay:conv/2", "ebay_main", "ebay", buyer_name="Ambiguous", email="a@example.com",
           fb_listing_title="Blue Banquet Chairs"),
        _c("sms:+15035550122", "quo", buyer_name="Nobody", phone="+15035550122"),
        _c("https://www.facebook.com/messages/t/9", "fb_abdel", "facebook", buyer_name="Old", phone="+13125550133",
           listing_lot_id="PHX"),
        # an explicit tie wins: this title equals COL's, the list says GONE
        _c("fb_page:t_2", "fb_page", "facebook", buyer_name="Both", email="both@example.com",
           fb_listing_title="Oval back chairs"),
    ]


def _lots():
    return [
        {"lot_id": "PHX", "title": "Mauve Banquet Chairs", "city": "Phoenix", "state": "AZ", "status": "owned",
         "fake_sold_out": False},
        {"lot_id": "COL", "title": "Oval back chairs — US-made Classico (Columbus, OH)", "city": "Columbus",
         "state": "OH", "status": "active_bid", "fake_sold_out": False},
        {"lot_id": "COL2", "title": "Oval back chairs", "city": "Columbus", "state": "OH", "status": "lost",
         "fake_sold_out": False},
        {"lot_id": "ATL", "title": "Blue Banquet Chairs", "city": "Atlanta", "state": "GA", "status": "owned",
         "fake_sold_out": False},
        {"lot_id": "MD", "title": "Blue banquet chairs", "city": "Baltimore", "state": "MD", "status": "sold_out",
         "fake_sold_out": False},
        {"lot_id": "GONE", "title": "Tan Chairs", "city": "Orlando", "state": "FL", "status": "lost_sold_out",
         "fake_sold_out": True},
        {"lot_id": "EMPTY", "title": "Nobody wants these", "city": "Boise", "state": "ID", "status": "lost",
         "fake_sold_out": False},
    ]


def _links():
    return [
        {"thread_url": "fb_page:t_1", "phone": None, "email": None, "lot_id": "COL"},          # list membership
        {"thread_url": "fb_page:t_2", "phone": None, "email": None, "lot_id": "GONE"},
        {"thread_url": None, "phone": "6025550111", "email": None, "lot_id": "ATL"},           # a site quote
        {"thread_url": None, "phone": None, "email": "Listed@Example.com", "lot_id": "PHX"},    # a deposit
        {"thread_url": None, "phone": None, "email": "stranger@example.com", "lot_id": "NOPE"},
    ]


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(store, "_rows", _rows)
    monkeypatch.setattr(store, "_messages", lambda urls: [])
    monkeypatch.setattr(store, "_lot_data", lambda: (_links(), _lots()))
    monkeypatch.setattr(sales_map, "_contacts", _rows)
    monkeypatch.setattr(sales_map, "_inquiries", lambda: [
        {"id": 7, "kind": "buy", "name": "Site Lead", "phone": None, "email": "lead@example.com", "zip_code": "85001",
         "quantity_interested": 90, "status": "new", "message": "hi", "created_at": NOW, "lot_id": "COL"}])
    monkeypatch.setattr(sales_map, "_subscribers", lambda: [
        {"id": 5, "name": "Sub", "email": "sub@example.com", "phone": None, "city": None, "state": None,
         "zip_code": "85001", "quantity_wanted": 10, "status": "new", "created_at": NOW}])
    monkeypatch.setattr(sales_map, "_lots", lambda: [])
    monkeypatch.setattr(sales_map, "_resolve", lambda city, state, z: (33.4, -112.0, "zip") if z else (None, None, None))
    monkeypatch.setattr(sales_map, "_lot_data", lambda: (_links(), _lots()))
    yield
    readcache.invalidate_all()
    auth_svc.reset_caches()


def _people():
    people = cl.attach(store.group_people(_rows()), _rows(), _links(), _lots())
    return {p["name"]: [c["key"] for c in p["lots"]] for p in people}


# ───────── the resolver (pure) ─────────

def test_explicit_link_list_membership_and_site_rows():
    lots = _people()
    assert lots["Explicit"] == ["PHX"]                     # contacts.listing_lot_id
    assert sorted(lots["Listed"]) == ["COL", "PHX"]         # a buyer list + a deposit with the same email
    assert lots["Quoted"] == ["ATL"]                       # a freight quote with the same phone


def test_title_match_only_when_one_lot_has_that_title():
    lots = _people()
    assert lots["Titled"] == ["PHX"]                       # case, spaces and punctuation do not matter
    assert lots["Ambiguous"] == []                         # two lots are "Blue Banquet Chairs": no guess
    assert lots["Both"] == ["GONE"]                        # an explicit tie stops the title match
    assert lots["Nobody"] == []


def test_labels_are_short_and_say_if_the_lot_is_live():
    by_id = {l["lot_id"]: l for l in _lots()}
    assert cl.label("COL", by_id["COL"]) == "Columbus · Oval back chairs"
    assert cl.label("X9", None) == "Lot X9"
    assert len(cl.label("L", {"title": "A" * 90, "city": ""})) <= cl.LABEL_CHARS
    assert cl.is_live(by_id["PHX"]) and not cl.is_live(by_id["GONE"]) and not cl.is_live(by_id["MD"])
    assert not cl.is_live({"status": "owned", "fake_sold_out": True}) and not cl.is_live(None)


def test_chips_live_lots_first_then_history_then_no_lot_yet():
    people = store.filter_people(cl.attach(store.group_people(_rows()), _rows(), _links(), _lots()))
    chips = cl.chips(people, _lots(), {"PHX"})
    by_key = {c["key"]: c for c in chips}
    assert chips[-1] == {"key": "none", "label": "No lot yet", "count": 2, "on": False, "live": True}
    assert by_key["PHX"]["count"] == 3 and by_key["PHX"]["on"] and by_key["PHX"]["live"]   # "Old" is not counted
    assert by_key["GONE"] == {"key": "GONE", "label": "Orlando · Tan Chairs", "count": 1, "on": False, "live": False}
    assert "EMPTY" not in by_key and "MD" not in by_key and "COL2" not in by_key   # an ended lot nobody wants: no chip
    assert "ATL" in by_key                                  # a catalog lot always has a chip
    lives = [c["live"] for c in chips[:-1]]
    assert lives == sorted(lives, reverse=True)


def test_a_key_seen_twice_counts_once():
    twice = [{"key": "k", "lots": [{"key": "PHX"}]}, {"key": "k", "lots": []}]
    assert {c["key"]: c["count"] for c in cl.chips(twice, _lots(), None)}["PHX"] == 1
    assert cl.chips(twice, _lots(), None)[-1]["count"] == 0


# ───────── the list filter ─────────

def _names(lots=None, **kw):
    return sorted(p["name"] for p in store.list_people(lots=lots, **kw)["items"])


def test_filter_by_lot_and_no_lot_yet():
    assert _names() == ["Ambiguous", "Both", "Explicit", "Listed", "Nobody", "Quoted", "Titled"]
    assert _names(["PHX"]) == ["Explicit", "Listed", "Titled"]
    assert _names(["ATL", "GONE"]) == ["Both", "Quoted"]
    assert _names(["none"]) == ["Ambiguous", "Nobody"]
    assert _names(["none", "ATL"]) == ["Ambiguous", "Nobody", "Quoted"]
    assert _names(["not-a-lot"]) == []                      # a stale id matches nobody, it is not an error
    assert _names([]) == _names()


def test_lot_filter_works_with_the_source_filter():
    assert _names(["PHX"], sources=["old_marketplace"]) == ["Old"]
    assert _names(["PHX"], sources=["ebay"]) == ["Titled"]
    assert _names(["PHX"], waiting="them") == []


def test_stats_follow_the_lot_filter_and_carry_the_chips():
    s = store.stats(None, ["PHX"])
    assert s["people"] == 3 and s["waiting_us"] == 3
    chips = {c["key"]: c for c in s["lots"]}
    assert chips["PHX"]["on"] and chips["PHX"]["count"] == 3 and chips["none"]["count"] == 2
    assert {c["key"]: c["count"] for c in store.stats(["old_marketplace"])["lots"]}["PHX"] == 1


def test_a_failed_lot_read_leaves_the_list_working(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(store, "_rows", _rows)
    monkeypatch.setattr(cl, "load", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    out = store.list_people()
    assert out["total"] == 7                                 # only the contact's own column is left
    assert {p["name"]: p["lots"] for p in out["items"]}["Explicit"] == [{"key": "PHX", "label": "Lot PHX", "live": False}]
    assert {p["name"]: p["lots"] for p in out["items"]}["Listed"] == []


# ───────── the API ─────────

def test_people_api_takes_lots_and_shows_them_on_each_person():
    c = TestClient(app)
    out = c.get("/api/people", params={"lots": "PHX"}).json()
    assert sorted(p["name"] for p in out["items"]) == ["Explicit", "Listed", "Titled"]
    listed = next(p for p in out["items"] if p["name"] == "Listed")
    assert listed["lots"] == [{"key": "COL", "label": "Columbus · Oval back chairs", "live": True},
                              {"key": "PHX", "label": "Phoenix · Mauve Banquet Chairs", "live": True}]
    assert c.get("/api/people", params={"lots": "none", "sources": "text"}).json()["total"] == 1
    assert c.get("/api/people/stats", params={"lots": "PHX"}).json()["people"] == 3
    person = c.get("/api/people/person", params={"key": "4045550100"}).json()
    assert [l["key"] for l in person["lots"]] == ["PHX"]


def test_map_api_filters_pins_and_site_leads_by_lot():
    c = TestClient(app)
    out = c.get("/api/sales-map").json()
    chips = {x["key"]: x for x in out["lot_chips"]}
    assert chips["COL"]["count"] == 2                       # the list member + the site inquiry that names the lot
    assert chips["none"]["count"] == 3                      # Ambiguous, Nobody and the subscriber
    out = c.get("/api/sales-map", params={"lots": "COL"}).json()
    assert [i["name"] for i in out["layers"]["inquiries"]] == ["Site Lead"]
    assert out["layers"]["subscribers"] == [] and [i["name"] for i in out["unknown"]] == ["Listed"]
    assert out["layers"]["inquiries"][0]["lots"][0]["label"] == "Columbus · Oval back chairs"
    out = c.get("/api/sales-map", params={"lots": "none"}).json()
    assert [i["name"] for i in out["layers"]["subscribers"]] == ["Sub"]
    out = c.get("/api/sales-map", params={"lots": "PHX", "sources": "old_marketplace"}).json()
    assert [i["name"] for i in out["unknown"]] == ["Old"]


def test_lot_endpoints_are_behind_the_admin_wall(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    for path in ("/api/people?lots=PHX", "/api/people/stats?lots=PHX", "/api/sales-map?lots=PHX"):
        assert TestClient(app).get(path, follow_redirects=False).status_code in (302, 303, 307, 401, 403), path


def test_no_storage_note_and_no_write():
    src = Path("automation/customer_lots.py").read_text()
    code = re.sub(r"#.*", "", re.sub(r'""".*?"""', "", src, flags=re.S))
    assert "storage_note" not in src and "pickup_address" not in src and "SELECT *" not in src
    for verb in ("INSERT", "UPDATE", "DELETE", "psycopg"):
        assert verb not in code, verb
    assert "%" not in cl._LINKS_SQL + cl._LOTS_SQL          # db.fetch_all passes () as params: a % would be parsed
    blob = json.dumps(TestClient(app).get("/api/sales-map").json()) + json.dumps(
        TestClient(app).get("/api/people/stats").json())
    assert "storage_note" not in blob and "fake_sold_out" not in blob and '"status": "owned"' not in blob


# ───────── the front end ─────────

def test_panes_ship_the_lot_chips_next_to_the_source_chips():
    html = TestClient(app).get("/admin").text
    for pane_name, ids in (("people", ("ppl-sources", "ppl-lots")), ("map", ("smap-sources", "smap-lots"))):
        pane = re.search(rf'<section class="panel" data-pane="{pane_name}"[^>]*>(.*?)</section>', html, re.S).group(1)
        assert pane.index(f'id="{ids[0]}"') < pane.index(f'id="{ids[1]}"'), pane_name


def test_one_lot_chip_implementation_for_both_views():
    ui = (ADMIN / "sales_ui.js").read_text()
    for name in ("readLots", "writeLots", "lotChips", "toggleLot", "wireLots", "renderLots", "lotTags"):
        assert f"export function {name}" in ui, name
    assert "getParams().lot" in ui and "'sales.lots'" in ui and "setParams({lot:" in ui     # URL first, then the store
    for view in ("people.js", "salesmap.js"):
        js = (ADMIN / view).read_text()
        assert "readLots" in js and "writeLots" in js and "wireLots" in js and "renderLots" in js, view
        assert "lotTags" in js, view
        assert "sp.set('lots'" in js, view
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "sales.css").read_text(), flags=re.S)
    assert ".lot-chips" in css and not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
