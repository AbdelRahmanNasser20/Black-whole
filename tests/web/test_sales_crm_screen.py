"""Sales › Customers, the one screen: the customer list and the map of the SAME filtered people
(automation/sales_crm.py, GET /api/sales-crm, POST /api/people/stage, static/admin/crm.js).
No DB: every reader is faked."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import customer_notes as notes
from automation import sales_crm, sales_map
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
PLACES = {"85001": (33.45, -112.07), "30301": (33.75, -84.39), ("boise", "ID"): (43.61, -116.2)}


def _resolve(city, state, zip_code):
    if zip_code in PLACES:
        return (*PLACES[zip_code], "zip")
    hit = PLACES.get(((city or "").lower(), state))
    if hit:
        return (*hit, "city")
    return (39.0, -98.0, "state") if state else (None, None, None)


def _c(thread_url, account_id, platform="sms", *, sender="buyer", hours_ago=1, **kw):
    ts = NOW - timedelta(hours=hours_ago)
    return {"thread_url": thread_url, "platform": platform, "account_id": account_id, "buyer_name": None,
            "phone": None, "email": None, "city": None, "state": None, "zip": None, "lat": None, "lon": None,
            "geo_source": None, "geo_precision": None, "quantity": None, "summary": None, "pipeline_stage": None,
            "last_msg_at": ts, "msg_ts": ts, "msg_sender": sender, "msg_body": "hi", "listing_lot_id": None,
            "fb_listing_title": None, **kw}


def _contacts():
    return [
        _c("sms:+14805550101", "site_form", buyer_name="Ann Phoenix", phone="+14805550101", zip="85001",
           quantity=300, pipeline_stage="negotiating", summary="Journey: asked | Next: Send her a price."),
        _c("sms:+14045550100", "quo", buyer_name="Bo Atlanta", phone="+14045550100", zip="30301", quantity=80,
           pipeline_stage="qualifying", sender="seller", hours_ago=24 * 10),
        _c("ebay:conv/9", "ebay_main", "ebay", buyer_name="Cy Nowhere", email="cy@example.com", quantity=40,
           pipeline_stage="lost"),
        _c("https://www.facebook.com/messages/t/1", "fb_abdel", "facebook", buyer_name="Old Buyer", zip="30301"),
    ]


def _inquiries():
    return [
        # the same phone as Ann: she is drawn once, as the person
        {"id": 22, "kind": "buy", "name": "Ann", "phone": "(480) 555-0101", "email": None, "zip_code": "85001",
         "quantity_interested": 300, "status": "new", "message": "Need 300", "created_at": NOW, "lot_id": None},
        {"id": 23, "kind": "buy", "name": "New Lead", "phone": "(208) 555-0199", "email": None, "zip_code": "30301",
         "quantity_interested": 500, "status": "new", "message": "Need 500", "created_at": NOW, "lot_id": None},
    ]


def _subscribers():
    return [{"id": 5, "name": "Sub One", "email": "s1@example.com", "phone": None, "city": "Boise", "state": "ID",
             "zip_code": None, "quantity_wanted": 120, "status": "new", "source": "site", "created_at": NOW}]


def _lots():
    return [{"lot_id": "L1", "title": "Banquet chairs", "city": "Boise", "state": "ID", "zip_code": None,
             "quantity_remaining": 500, "price_per_chair": 12, "fake_sold_out": False,
             "storage_note": "GATE 4321 unit 9", "pickup_address": "1 Secret St"}]


def build(**kw):
    return sales_crm.build(_contacts(), _inquiries(), _subscribers(), _lots(), resolve=_resolve, **kw)


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    for name, fn in (("_contacts", _contacts), ("_inquiries", _inquiries), ("_subscribers", _subscribers),
                     ("_lots", _lots), ("_resolve", _resolve), ("_lot_data", lambda: ([], []))):
        monkeypatch.setattr(sales_map, name, fn)
    yield
    readcache.invalidate_all()
    auth_svc.reset_caches()


def _names(rows):
    return [r["name"] for r in rows]


# ───────── the builder (pure) ─────────

def test_one_answer_carries_the_list_and_the_pins_of_the_same_people():
    out = build()
    assert set(out) == {"total", "waiting_us", "located", "unknown", "people", "pins", "leads", "lots", "chips"}
    assert _names(out["people"]) == ["Ann Phoenix", "Cy Nowhere", "Bo Atlanta"]      # waiting on us first
    assert (out["total"], out["waiting_us"], out["located"], out["unknown"]) == (3, 2, 2, 1)
    assert sorted(p["key"] for p in out["pins"]) == ["4045550100", "4805550101"]     # no location = no pin
    assert {p["key"] for p in out["pins"]} <= {r["key"] for r in out["people"]}
    ann = out["people"][0]
    assert (ann["stage"], ann["next"], ann["waiting"], ann["chairs"]) == ("negotiating", "Send her a price.", True, 300)
    assert (ann["lat"], ann["lon"], ann["precision"]) == (33.45, -112.07, "zip")
    cy = next(r for r in out["people"] if r["name"] == "Cy Nowhere")
    assert cy["lat"] is None and cy["place"] is None                                 # listed, never dropped


def test_a_site_lead_who_is_already_a_person_is_drawn_once():
    leads = build()["leads"]
    assert [i["name"] for i in leads["inquiries"]] == ["New Lead"]                   # Ann's inquiry is Ann
    assert [i["name"] for i in leads["subscribers"]] == ["Sub One"]


def test_the_old_marketplace_is_off_until_asked_for():
    assert "Old Buyer" not in _names(build()["people"])
    assert _names(build(sources=["old_marketplace"])["people"]) == ["Old Buyer"]
    chips = {c["key"]: c for c in build()["chips"]["sources"]}
    assert chips["old_marketplace"]["on"] is False and chips["old_marketplace"]["count"] == 1


def test_stage_chips_count_and_filter():
    out = build()
    counts = {c["key"]: c["count"] for c in out["chips"]["stages"]}
    assert [c["key"] for c in out["chips"]["stages"]] == [*sales_crm.STAGES, "none"]
    assert "negotiating" in sales_crm.STAGES
    assert (counts["negotiating"], counts["qualifying"], counts["lost"], counts["new"]) == (1, 1, 1, 0)
    picked = build(stages=["negotiating", "lost"])
    assert _names(picked["people"]) == ["Ann Phoenix", "Cy Nowhere"]
    assert {c["key"] for c in picked["chips"]["stages"] if c["on"]} == {"negotiating", "lost"}
    assert {c["key"]: c["count"] for c in picked["chips"]["stages"]}["qualifying"] == 1   # counts ignore the pick
    assert picked["leads"] == {"inquiries": [], "subscribers": []}                   # a lead has no stage
    with pytest.raises(ValueError):
        build(stages=["bogus"])


def test_search_min_chairs_waiting_and_dates_filter_list_and_map_together():
    assert _names(build(q="nobody")["people"]) == [] and _names(build(q="bo atl")["people"]) == ["Bo Atlanta"]
    assert _names(build(q="480-555")["people"]) == ["Ann Phoenix"]
    big = build(min_chairs=100)
    assert _names(big["people"]) == ["Ann Phoenix"] and [p["key"] for p in big["pins"]] == ["4805550101"]
    assert [i["name"] for i in big["leads"]["inquiries"]] == ["New Lead"]
    assert _names(build(waiting=True)["people"]) == ["Ann Phoenix", "Cy Nowhere"]
    recent = build(since="2026-12-16")
    assert "Bo Atlanta" not in _names(recent["people"]) and recent["total"] == 2
    assert _names(build(until="2026-12-10")["people"]) == ["Bo Atlanta"]


def test_the_map_area_filters_the_list():
    phoenix = build(bbox="32,-114,35,-110")
    assert _names(phoenix["people"]) == ["Ann Phoenix"] and phoenix["unknown"] == 0  # no location = not in an area
    assert phoenix["leads"]["inquiries"] == []
    assert sales_crm.parse_bbox("") is None and sales_crm.parse_bbox("1,2,3,4") == (1.0, 2.0, 3.0, 4.0)
    for bad in ("1,2,3", "a,b,c,d", "50,0,40,1", "0,0,95,0"):
        with pytest.raises(ValueError):
            sales_crm.parse_bbox(bad)
    wrap = (10.0, 170.0, 20.0, -170.0)                                               # across the date line
    assert sales_crm.in_bbox(15, 175, wrap) and sales_crm.in_bbox(15, -175, wrap)
    assert not sales_crm.in_bbox(15, 0, wrap) and not sales_crm.in_bbox(None, 1, wrap)


def test_next_step_reads_the_summary():
    assert sales_crm.next_step("Journey: a -> b | Next: Call her now.") == "Call her now."
    assert sales_crm.next_step("no plan here") is None and sales_crm.next_step(None) is None


def test_the_list_is_capped_but_every_located_person_keeps_a_pin():
    out = build(limit=1)
    assert len(out["people"]) == 1 and out["total"] == 3 and len(out["pins"]) == 2


def test_no_storage_note_or_address_leaves_the_server():
    text = repr(build())
    for secret in ("GATE", "storage_note", "pickup_address", "Secret St", "thread_urls"):
        assert secret not in text
    src = Path("automation/sales_crm.py").read_text()
    assert "storage_note" not in src.replace("never the storage note", "")
    assert not re.search(r"\b(insert|update|delete)\s", src.lower())


# ───────── the endpoint ─────────

def test_api_answers_the_screen_and_takes_every_filter():
    c = TestClient(app)
    out = c.get("/api/sales-crm").json()
    assert out["total"] == 3 and len(out["pins"]) == 2 and len(out["lots"]) == 1
    assert set(out["lots"][0]) == {"lot_id", "title", "place", "quantity", "price_per_chair", "lat", "lon"}
    url = "/api/sales-crm?q=ann&stages=negotiating&min_chairs=100&waiting=1&since=2026-12-01&bbox=32,-114,35,-110"
    assert [r["name"] for r in c.get(url).json()["people"]] == ["Ann Phoenix"]
    for bad in ("stages=bogus", "sources=nope", "bbox=1,2", "since=yesterday"):
        assert c.get("/api/sales-crm?" + bad).status_code == 400, bad


def test_api_is_behind_the_admin_wall(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    c = TestClient(app)
    assert c.get("/api/sales-crm", follow_redirects=False).status_code in (302, 303, 307, 401, 403)
    r = c.post("/api/people/stage", json={"key": "4805550101", "stage": "won"}, follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401, 403)


# ───────── the stage write ─────────

@pytest.fixture()
def crm(monkeypatch):
    rows = {
        "fb:1": {"thread_url": "fb:1", "phone": "(480) 555-0101", "email": None, "notes": None,
                 "last_msg_at": 2, "pipeline_stage": "qualifying"},
        "sms:+14805550101": {"thread_url": "sms:+14805550101", "phone": "+14805550101", "email": None,
                             "notes": "older", "last_msg_at": 5, "pipeline_stage": None},
        "ebay:9": {"thread_url": "ebay:9", "phone": None, "email": "Cy@Example.com", "notes": None,
                   "last_msg_at": 1, "pipeline_stage": "lost"},
    }
    writes = []

    def match_many(phones, emails):
        return [dict(r) for r in rows.values()
                if notes.phone10(r["phone"]) in phones or (r["email"] or "").lower() in emails]

    def set_stage(urls, stage):
        writes.append((sorted(urls), stage))
        for u in urls:
            rows[u]["pipeline_stage"] = stage
        return len(urls)

    def append(url, line):
        rows[url]["notes"] = line if not rows[url]["notes"] else rows[url]["notes"] + "\n" + line
        return 1

    monkeypatch.setattr(notes, "_match_many", match_many)
    monkeypatch.setattr(notes, "_set_stage", set_stage)
    monkeypatch.setattr(notes, "_append", append)
    monkeypatch.setattr(notes, "_today", lambda: "2026-12-19")
    return rows, writes


def test_a_stage_change_moves_every_thread_of_the_person_and_leaves_a_note(crm):
    rows, writes = crm
    out = notes.set_stage(key="4805550101", stage="negotiating")
    assert out == {"key": "4805550101", "stage": "negotiating", "changed": True, "from": "qualifying"}
    assert writes == [(["fb:1", "sms:+14805550101"], "negotiating")]
    assert rows["ebay:9"]["pipeline_stage"] == "lost"                                # another person: untouched
    assert rows["sms:+14805550101"]["notes"] == "older\n2026-12-19 site: stage qualifying -> negotiating"
    again = notes.set_stage(key="4805550101", stage="negotiating")
    assert again["changed"] is False and len(writes) == 1                            # idempotent


def test_stage_by_email_unknown_person_and_bad_stage(crm):
    rows, writes = crm
    assert notes.set_stage(key="cy@example.com", stage="won")["from"] == "lost"
    with pytest.raises(LookupError):
        notes.set_stage(key="9999999999", stage="won")
    for bad in ("", None, "negotiation", "WON", "won; drop table"):
        with pytest.raises(ValueError):
            notes.set_stage(key="4805550101", stage=bad)
    assert len(writes) == 1
    assert tuple(sales_crm.STAGES) == notes.STAGES                                   # one stage list


def test_stage_api(crm):
    rows, _ = crm
    c = TestClient(app)
    assert c.post("/api/people/stage", json={"key": "4805550101", "stage": "closing"}).json()["changed"] is True
    assert rows["fb:1"]["pipeline_stage"] == "closing"
    assert c.post("/api/people/stage", json={"key": "4805550101", "stage": "bogus"}).status_code == 422
    assert c.post("/api/people/stage", json={"key": "0000000000", "stage": "won"}).status_code == 404


def test_the_stage_sql_is_parameterized_and_only_touches_the_stage():
    sql = notes._STAGE_SQL.lower()
    assert "pipeline_stage = %s" in sql and "thread_url = any(%s)" in sql
    assert "inventory" not in sql and "delete" not in sql and "{" not in sql


# ───────── the pane, the shell, the module ─────────

def test_sales_opens_on_the_customers_screen_and_old_links_still_resolve():
    html = TestClient(app).get("/admin").text
    shell = (ADMIN / "shell.js").read_text()
    assert 'data-tab="sales" href="?tab=crm"' in html
    assert "const SALES_VIEWS = ['crm', 'quotes', 'inquiries', 'deposits', 'subscribers', 'chats'];" in shell
    assert "const TAB_ALIAS = {people: 'crm', map: 'crm'};" in shell                 # ?tab=people and ?tab=map
    for old in ("quotes", "inquiries", "deposits", "subscribers", "chats"):
        assert f'data-sales-view="{old}" href="?tab={old}"' in html                  # the site inbox row
        assert f'data-pane="{old}"' in html
    assert 'data-sales-view="people"' not in html and 'data-sales-view="map"' not in html
    assert "KeyP: 'crm'" in shell and "KeyM: 'crm'" in shell


def test_the_pane_ships_the_list_the_map_and_the_person_panel():
    html = TestClient(app).get("/admin").text
    pane = re.search(r'<section class="panel crm-pane" data-pane="crm" hidden>(.*?)</section>', html, re.S)
    assert pane, "the Customers screen pane is missing"
    body = pane.group(1)
    for needle in ('id="crm-search"', 'id="crm-sources"', 'id="crm-lots"', 'id="crm-stages"', 'id="crm-since"',
                   'id="crm-until"', 'id="crm-min"', 'id="crm-waiting"', 'id="crm-area"', 'id="crm-list"',
                   'id="crm-map"', 'id="crm-person"', 'id="crm-layers"', 'id="crm-count"', 'id="crm-views"',
                   'id="crm-more"', 'data-crm-view="list"', 'data-crm-view="map"', 'data-crm-view="person"'):
        assert needle in body, needle
    assert "send" not in body.lower()            # no send control in the page: the composer is reply.js (two steps)
    assert "/static/admin/reply.css" in body


def test_the_module_keeps_state_in_the_url_and_syncs_list_and_map():
    js = (ADMIN / "crm.js").read_text()
    assert "'/api/sales-crm'" in js and "'/api/people/stage'" in js and "window.AdminMap.mount" in js
    for key in ("cq", "cs", "cf", "ct", "cc", "cw", "ca", "ck", "co"):               # one URL key per control
        assert re.search(rf"\b{key}:", js), key
    assert "readSources" in js and "readLots" in js                                  # the shared choices
    assert "export function selectKey" in js and "export function stageOptions" in js
    assert "e.code ===" in js and "e.key ===" not in js                              # physical keys
    assert "maplibre" not in js.lower() and "innerHTML = p." not in js
    assert "sms:" not in js and "send-message" not in js


def test_crm_css_uses_tokens_only():
    css = (ADMIN / "crm.css").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "use a token"
    assert "@media (max-width: 900px)" in css
