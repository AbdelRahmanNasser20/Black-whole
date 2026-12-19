"""Sales › archive an inquiry or a freight quote: hide, never delete (automation/row_archive.py,
automation/web/archive_routes.py). No DB: the module's DB seams are faked. Every person here is invented."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import customers_store, freight_log, inventory, quote_groups as qg, row_archive as ra
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
CONTACTS = [
    {"thread_url": "https://www.facebook.com/messages/t/111", "phone": "(404) 555-0100", "email": None},
    {"thread_url": "sms:+16025550111", "phone": None, "email": None},
    {"thread_url": "mailto:omar@example.com", "phone": None, "email": None},
]


@pytest.fixture()
def store(monkeypatch):
    """Two tiny tables behind the module's seams, plus a log of every write."""
    t = {
        "inquiries": {
            1: {"id": 1, "status": "new", "phone": "+1 404-555-0100", "email": None, "thread_url": None,
                "kind": "buy", "created_at": "2026-12-01", "quantity_interested": 200, "zip_code": "30318", "lot_id": None},
            2: {"id": 2, "status": "contacted", "phone": "5005550007", "email": "nobody@example.com", "thread_url": None,
                "kind": "buy", "created_at": "2026-12-02", "quantity_interested": 50, "zip_code": "85001", "lot_id": None},
            3: {"id": 3, "status": "closed", "phone": None, "email": "OMAR@example.com", "thread_url": None,
                "kind": "sell", "created_at": "2026-12-03", "quantity_interested": None, "zip_code": None, "lot_id": None},
        },
        "quotes": {
            7: {"id": 7, "status": "answered", "phone": "6025550111", "email": None, "thread_url": None,
                "quoted_at": "2026-12-04", "quantity": 120, "origin_zip": "85001", "dest_zip": "30318", "lot_id": "L1"},
            8: {"id": 8, "status": "new", "phone": None, "email": None, "thread_url": None,
                "quoted_at": "2026-12-05", "quantity": 10, "origin_zip": "85001", "dest_zip": "10001", "lot_id": None},
            9: {"id": 9, "status": "new", "phone": None, "email": None,
                "thread_url": "https://www.facebook.com/messages/t/111",
                "quoted_at": "2026-12-06", "quantity": 30, "origin_zip": "85001", "dest_zip": "60601", "lot_id": None},
        },
        "writes": [], "ready": True,
    }

    def _set(kind, row_id, status):
        t["writes"].append((kind, row_id, status))
        t[kind][row_id]["status"] = status

    def _archive_many(kind, ids):
        for i in ids:
            _set(kind, i, ra.archived_value(t[kind][i]["status"]))
        return len(ids)

    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(freight_log, "schema_ready", lambda: t["ready"])
    monkeypatch.setattr(ra, "_status", lambda kind, i: t[kind][i]["status"] if i in t[kind] else None)
    monkeypatch.setattr(ra, "_set", _set)
    monkeypatch.setattr(ra, "_keys", lambda kind: [dict(r) for r in t[kind].values()])
    monkeypatch.setattr(ra, "_contacts", lambda: [dict(c) for c in CONTACTS])
    monkeypatch.setattr(ra, "_archive_many", _archive_many)
    monkeypatch.setattr(ra, "_archived_count",
                        lambda kind: sum(ra.is_archived(r["status"]) for r in t[kind].values()))
    monkeypatch.setattr(ra, "_person_inquiries", lambda: [dict(r) for r in t["inquiries"].values()])
    monkeypatch.setattr(ra, "_person_quotes", lambda: [dict(r) for r in t["quotes"].values()])
    monkeypatch.setattr(inventory, "list_inquiries", lambda status=None: [
        dict(r) for r in t["inquiries"].values() if not status or r["status"] == status])
    monkeypatch.setattr(inventory, "inquiry_photo_keys", lambda q: [])
    monkeypatch.setattr(inventory, "list_catalog_feed", lambda: [])
    monkeypatch.setattr(freight_log, "list_quotes", lambda status=None, limit=200: [
        dict(r, source="storefront", mode="ltl") for r in t["quotes"].values()
        if not status or r["status"] in (("new", "answered") if status == "open" else (status,))])
    yield t
    readcache.invalidate_all()
    auth_svc.reset_caches()


def _ids(resp):
    return sorted(r["id"] for r in resp.json()["items"])


# ───────── the module ─────────

def test_archive_keeps_the_old_status_and_unarchive_puts_it_back(store):
    assert ra.archive("inquiries", 2) == {"id": 2, "archived": True, "changed": True}
    assert store["inquiries"][2]["status"] == "archived:contacted"
    assert ra.unarchive("inquiries", 2) == {"id": 2, "archived": False, "changed": True, "status": "contacted"}
    assert store["inquiries"][2]["status"] == "contacted"


def test_archive_twice_and_unarchive_twice_write_once(store):
    ra.archive("quotes", 7), ra.archive("quotes", 7)
    ra.unarchive("quotes", 7), ra.unarchive("quotes", 7)
    assert store["writes"] == [("quotes", 7, "archived:answered"), ("quotes", 7, "answered")]


def test_an_unknown_old_status_falls_back_to_a_handled_one():
    assert ra.previous_status("inquiries", "archived") == "contacted"
    assert ra.previous_status("quotes", "archived:bogus") == "answered"
    assert ra.previous_status("quotes", "archived:won") == "won"


def test_a_missing_row_is_none_and_a_bad_kind_raises(store):
    assert ra.archive("inquiries", 99) is None and ra.unarchive("quotes", 99) is None
    with pytest.raises(ValueError):
        ra.archive("deposits", 1)


def test_linked_means_phone_email_or_crm_thread(store):
    assert ra.linked_counts() == {"inquiries": 2, "quotes": 2}
    assert ra.linked_ids(ra._keys("inquiries"), CONTACTS) == [1, 3]      # 2 has a phone and email nobody knows
    assert ra.linked_ids(ra._keys("quotes"), CONTACTS) == [7, 9]         # 8 has no contact details at all


def test_bulk_archives_only_linked_rows_and_skips_archived_ones(store):
    ra.archive("inquiries", 1)
    assert ra.archive_linked("inquiries") == {"kind": "inquiries", "archived": 1}
    assert {i: r["status"] for i, r in store["inquiries"].items()} == {
        1: "archived:new", 2: "contacted", 3: "archived:closed"}
    assert ra.archive_linked("inquiries")["archived"] == 0


def test_the_sql_never_touches_contacts_inventory_or_raw_response():
    src = Path("automation/row_archive.py").read_text()
    code = src.split('"""', 2)[2]
    assert "raw_response" not in code and "storage_note" not in code and "inventory" not in code
    assert "UPDATE contacts" not in code and "pipeline_stage" not in code
    assert "DELETE" not in code


# ───────── the API ─────────

def test_default_lists_hide_archived_rows_and_the_toggle_shows_them(store):
    c = TestClient(app)
    assert c.post("/api/inquiries/1/archive").json()["changed"] is True
    assert c.post("/api/freight-quotes/7/archive").status_code == 200
    r = c.get("/api/inquiries")
    assert _ids(r) == [2, 3] and r.json()["archived_count"] == 1
    assert _ids(c.get("/api/inquiries?status=new")) == []
    shown = c.get("/api/inquiries?archived=1").json()["items"]
    assert [(q["id"], q["status"], q["archived"]) for q in shown] == [(1, "archived", True)]
    q = c.get("/api/freight-quotes")
    assert _ids(q) == [8, 9] and q.json()["archived_count"] == 1
    assert _ids(c.get("/api/freight-quotes?status=open")) == [8, 9]
    assert _ids(c.get("/api/freight-quotes?archived=1")) == [7]


def test_unarchive_brings_the_row_back(store):
    c = TestClient(app)
    c.post("/api/inquiries/3/archive")
    assert c.post("/api/inquiries/3/unarchive").json() == {
        "id": 3, "archived": False, "changed": True, "status": "closed"}
    assert _ids(c.get("/api/inquiries")) == [1, 2, 3]


def test_archive_is_idempotent_and_an_unknown_id_is_404(store):
    c = TestClient(app)
    assert c.post("/api/freight-quotes/8/archive").json()["changed"] is True
    assert c.post("/api/freight-quotes/8/archive").json() == {"id": 8, "archived": True, "changed": False}
    for path in ("/api/inquiries/99/archive", "/api/inquiries/99/unarchive",
                 "/api/freight-quotes/99/archive", "/api/freight-quotes/99/unarchive"):
        assert c.post(path).status_code == 404


def test_quotes_before_migration_021_answer_409(store):
    store["ready"] = False
    c = TestClient(app)
    assert c.post("/api/freight-quotes/7/archive").status_code == 409
    assert c.post("/api/sales/archive-linked", json={"kind": "quotes"}).status_code == 409
    assert c.get("/api/sales/archive-linked").json() == {"inquiries": 2, "quotes": 0}


def test_bulk_api_shows_the_count_first_then_archives(store):
    c = TestClient(app)
    assert c.get("/api/sales/archive-linked").json() == {"inquiries": 2, "quotes": 2}
    assert c.post("/api/sales/archive-linked", json={"kind": "quotes"}).json() == {"kind": "quotes", "archived": 2}
    assert _ids(c.get("/api/freight-quotes")) == [8]
    assert c.get("/api/sales/archive-linked").json() == {"inquiries": 2, "quotes": 0}
    assert c.post("/api/sales/archive-linked", json={"kind": "deposits"}).status_code == 400
    assert c.post("/api/sales/archive-linked", json={}).status_code == 400


def test_badge_counts_leave_archived_rows_out(store, monkeypatch):
    from automation import site_settings
    monkeypatch.setattr(site_settings, "get_all", lambda: {"sales_seen_quotes": 0, "sales_seen_inquiries": 0})
    monkeypatch.setattr(freight_log, "new_rows", lambda after_id=0: [])
    c = TestClient(app)
    assert c.get("/api/sales/counts").json()["inquiries_new"] == 1
    c.post("/api/inquiries/1/archive")
    assert c.get("/api/sales/counts").json()["inquiries_new"] == 0
    assert "status = 'new'" in Path("automation/freight_log.py").read_text()   # the quotes badge: exact match


def test_archive_routes_are_behind_the_admin_wall(store, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "x" * 12)
    auth_svc.reset_caches()
    c = TestClient(app)
    for method, path in (("post", "/api/inquiries/1/archive"), ("post", "/api/freight-quotes/7/unarchive"),
                         ("get", "/api/sales/archive-linked"), ("post", "/api/sales/archive-linked")):
        assert getattr(c, method)(path).status_code in (401, 403), path
    assert store["writes"] == []


# ───────── the person view ─────────

def test_the_person_view_still_lists_archived_rows_marked_archived(store, monkeypatch):
    monkeypatch.setattr(customers_store, "_rows", lambda: [{
        "thread_url": "https://www.facebook.com/messages/t/111", "platform": "facebook", "buyer_name": "Dana Lee",
        "phone": "(404) 555-0100", "email": None, "city": None, "state": None, "quantity": None, "summary": None,
        "pipeline_stage": "qualifying", "last_msg_at": None, "msg_ts": None, "msg_sender": None, "msg_body": None}])
    monkeypatch.setattr(customers_store, "_messages", lambda urls: [])
    c = TestClient(app)
    c.post("/api/inquiries/1/archive")
    p = c.get("/api/people/person?key=4045550100").json()
    assert p["stage"] == "qualifying"                                   # archiving never moves the stage
    assert [(q["id"], q["status"], q["archived"]) for q in p["site_rows"]["inquiries"]] == [(1, "archived", True)]
    assert p["site_rows"]["quotes"] == []
    assert "phone" not in p["site_rows"]["inquiries"][0]


def test_site_rows_match_by_phone_or_email_and_fail_soft(store, monkeypatch):
    assert [q["id"] for q in ra.site_rows("602-555-0111", None)["quotes"]] == [7]
    assert [q["id"] for q in ra.site_rows(None, "omar@example.com")["inquiries"]] == [3]
    assert ra.site_rows(None, None) == {"inquiries": [], "quotes": []}
    monkeypatch.setattr(ra, "_person_inquiries", lambda: 1 / 0)
    assert ra.site_rows("6025550111", None) == {"inquiries": [], "quotes": []}


# ───────── the front end ─────────

@pytest.mark.parametrize("name,base", [("inquiries.js", "/api/inquiries"), ("quotes.js", "/api/freight-quotes")])
def test_views_have_archive_undo_toggle_and_bulk(name, base):
    js = (ADMIN / name).read_text()
    assert "archiveControls" in js and "wireArchive" in js
    assert "archived=1" in js
    ui = (ADMIN / "sales_ui.js").read_text()
    for needle in ("Show archived", "Archive all linked", "Undo", "Unarchive", "/api/sales/archive-linked"):
        assert needle in ui, needle
    assert "confirm(" in ui                                             # the bulk action asks once, with the count


def test_people_view_renders_site_rows():
    js = (ADMIN / "people.js").read_text()
    assert "site_rows" in js and "archived" in js


# ───────── Quotes: one card per customer (automation/quote_groups.py) ─────────

def _q(i, phone=None, email=None, status="new", at="2026-12-0"):
    return {"id": i, "buyer_phone": phone, "buyer_email": email, "status": status, "quoted_at": f"{at}{i}"}


PEOPLE = qg.people_index([
    {"thread_url": "sms:+14045550100", "phone": None, "email": None, "buyer_name": None, "pipeline_stage": "lost"},
    {"thread_url": "https://www.facebook.com/messages/t/111", "phone": "(404) 555-0100", "email": None,
     "buyer_name": "Dana Lee", "pipeline_stage": "qualifying"},
])


def test_two_quotes_with_one_phone_are_one_group_with_the_crm_name_and_stage():
    groups = qg.group([_q(9, "+1 (404) 555-0100"), _q(8, "4045550100", "d@example.com", status="answered")], PEOPLE)
    assert len(groups) == 1
    g = groups[0]
    assert (g["key"], g["count"], g["ids"], g["newest_at"]) == ("4045550100", 2, [9, 8], "2026-12-09")
    assert (g["name"], g["stage"], g["known"], g["unhandled"]) == ("Dana Lee", "lost", True, True)   # newest CRM row wins


def test_no_phone_and_one_email_is_one_group_and_no_contact_details_stay_apart():
    groups = qg.group([_q(5, None, "Omar@Example.com"), _q(4, "", " omar@example.com "), _q(3), _q(2)], PEOPLE)
    assert [(g["key"], g["count"]) for g in groups] == [("omar@example.com", 2), ("quote:3", 1), ("quote:2", 1)]
    assert groups[0]["known"] is False and groups[0]["stage"] is None


def test_the_badge_counts_customers_not_rows():
    rows = [_q(1, "4045550100"), _q(2, "404-555-0100"), _q(3, None, "a@example.com"), _q(4), _q(5)]
    assert qg.count_groups(rows) == 4


def test_a_crm_failure_still_lists_the_quotes(monkeypatch):
    monkeypatch.setattr(qg, "_people_rows", lambda: 1 / 0)
    assert qg.known_people() == {}
    assert qg.group([_q(1, "4045550100")], qg.known_people())[0]["name"] is None


def test_quotes_api_returns_groups_and_a_group_archive_hits_every_quote(store, monkeypatch):
    store["quotes"][8].update(phone="602-555-0111")                    # 7 and 8: one customer now
    orig = freight_log.list_quotes
    monkeypatch.setattr(freight_log, "list_quotes", lambda status=None, limit=200: [
        dict(r, buyer_phone=r["phone"], buyer_email=r["email"]) for r in orig(status, limit)])
    monkeypatch.setattr(qg, "_people_rows", lambda: [
        {"thread_url": "sms:+16025550111", "phone": None, "email": None, "buyer_name": "ZZ Buyer",
         "pipeline_stage": "lost"}])
    c = TestClient(app)
    groups = c.get("/api/freight-quotes").json()["groups"]
    assert [(g["count"], g["name"], g["stage"]) for g in groups] == [(2, "ZZ Buyer", "lost"), (1, None, None)]
    for qid in groups[0]["ids"]:                                       # what the group's Archive button posts
        assert c.post(f"/api/freight-quotes/{qid}/archive").status_code == 200
    assert _ids(c.get("/api/freight-quotes")) == [9]
    assert [g["ids"] for g in c.get("/api/freight-quotes?archived=1").json()["groups"]] == [[7, 8]]


def test_sales_badge_counts_quote_groups(store, monkeypatch):
    from automation import site_settings
    monkeypatch.setattr(site_settings, "get_all", lambda: {"sales_seen_quotes": 0, "sales_seen_inquiries": 0})
    monkeypatch.setattr(freight_log, "new_rows", lambda after_id=0: [
        _q(1, "4045550100"), _q(2, "4045550100"), _q(3, "4045550100"), _q(4, None, "b@example.com")])
    assert TestClient(app).get("/api/sales/counts").json()["quotes_new"] == 2


def test_quotes_view_renders_groups():
    js = (ADMIN / "quotes.js").read_text()
    for needle in ("data.groups", "groupCard", "older quote", "is-lost", "ids: g.ids"):
        assert needle in js, needle
