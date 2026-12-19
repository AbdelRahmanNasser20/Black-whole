"""Sales notes: a note written on any Sales row belongs to the PERSON and is appended to the CRM
`contacts.notes` (automation/customer_notes.py, /api/people/notes). No DB: the three DB calls are faked.
Every person here is invented."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import customer_notes as notes
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
FB = "https://www.facebook.com/messages/t/111"


@pytest.fixture()
def crm(monkeypatch):
    """A tiny in-memory `contacts` table behind the module's three DB calls."""
    rows = {
        FB: {"thread_url": FB, "phone": "(404) 555-0100", "email": None, "notes": "older note", "last_msg_at": 2},
        "ebay:conv/omar1": {"thread_url": "ebay:conv/omar1", "phone": None, "email": "Omar@Example.com",
                            "notes": None, "last_msg_at": 1},
    }

    def match_many(phones, emails):
        out = []
        for r in rows.values():
            url = r["thread_url"]
            if notes.phone10(r["phone"]) in phones or (url.startswith("sms:+1") and url[6:] in phones):
                out.append(dict(r))
            elif (r["email"] or "").lower() in emails or (url.startswith("mailto:") and url[7:] in emails):
                out.append(dict(r))
        return out

    def create(thread_url, platform, name, phone, email):
        rows[thread_url] = {"thread_url": thread_url, "platform": platform, "buyer_name": name, "phone": phone,
                            "email": email, "notes": None, "last_msg_at": 0}

    def append(thread_url, line):
        r = rows[thread_url]
        r["notes"] = line if not r["notes"] else r["notes"] + "\n" + line
        return 1

    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(notes, "_match_many", match_many)
    monkeypatch.setattr(notes, "_create", create)
    monkeypatch.setattr(notes, "_append", append)
    monkeypatch.setattr(notes, "_today", lambda: "2026-12-19")
    yield rows
    readcache.invalidate_all()
    auth_svc.reset_caches()


# ───────── the module ─────────

def test_a_note_goes_to_the_person_found_by_phone_in_any_format(crm):
    out = notes.add_note(phone="+1 404-555-0100", email=None, name="Dana Lee", text="  called,\n wants pickup ")
    assert out == {"key": "4045550100", "added": True,
                   "notes": ["older note", "2026-12-19 site: called, wants pickup"]}
    assert crm[FB]["notes"] == "older note\n2026-12-19 site: called, wants pickup"


def test_email_is_used_when_there_is_no_phone(crm):
    out = notes.add_note(phone="", email="OMAR@example.com", name=None, text="asked for photos")
    assert out["key"] == "omar@example.com" and out["added"]
    assert crm["ebay:conv/omar1"]["notes"] == "2026-12-19 site: asked for photos"


def test_a_person_the_crm_does_not_know_gets_a_contact_row(crm):
    notes.add_note(phone="5005550007", email="new@example.com", name="ZZ New", text="first note")
    row = crm["sms:+15005550007"]
    assert (row["platform"], row["buyer_name"], row["phone"], row["email"]) == (
        "sms", "ZZ New", "+15005550007", "new@example.com")
    assert row["notes"] == "2026-12-19 site: first note"
    notes.add_note(phone=None, email="Only@Example.com", name=None, text="email only")
    assert crm["mailto:only@example.com"]["platform"] == "email"


def test_the_same_note_twice_is_stored_once(crm):
    first = notes.add_note(phone="4045550100", email=None, name=None, text="called")
    again = notes.add_note(phone="4045550100", email=None, name=None, text="called")
    assert first["added"] and not again["added"]
    assert crm[FB]["notes"].count("site: called") == 1
    assert again["notes"] == first["notes"]


def test_bad_input_is_refused(crm):
    with pytest.raises(ValueError, match="empty"):
        notes.add_note(phone="4045550100", email=None, name=None, text="   ")
    with pytest.raises(ValueError, match="no_person"):
        notes.add_note(phone="123", email="", name=None, text="x")
    with pytest.raises(ValueError, match="no_person"):
        notes.add_note(phone=None, email="not-an-email", name=None, text="x")
    long = notes.add_note(phone="4045550100", email=None, name=None, text="y" * 900)
    assert len(long["notes"][-1]) == len("2026-12-19 site: ") + notes.NOTE_CHARS
    crm[FB]["notes"] = "z" * notes.NOTES_CHARS
    with pytest.raises(ValueError, match="full"):
        notes.add_note(phone="4045550100", email=None, name=None, text="one more")


def test_notes_for_answers_by_key(crm):
    crm[FB]["notes"] = "a\n\nb"
    assert notes.notes_for(["4045550100", "omar@example.com", "nobody@example.com", "junk"]) == {
        "4045550100": ["a", "b"]}


def test_the_sql_is_parameterized_and_never_touches_inventory():
    sql = (notes._MATCH_SQL + notes._CREATE_SQL + notes._APPEND_SQL).lower()
    assert "inventory" not in sql and "storage_note" not in sql
    assert "%s" in sql and "{" not in sql and "delete" not in sql


# ───────── the endpoints ─────────

def test_notes_api_reads_and_writes(crm):
    c = TestClient(app)
    r = c.post("/api/people/notes", json={"phone": "(404) 555-0100", "text": "left a voicemail"})
    assert r.status_code == 200 and r.json()["notes"][-1] == "2026-12-19 site: left a voicemail"
    got = c.get("/api/people/notes", params={"keys": "4045550100,omar@example.com"}).json()
    assert got == {"notes": {"4045550100": ["older note", "2026-12-19 site: left a voicemail"]}}
    assert c.post("/api/people/notes", json={"phone": "4045550100", "text": ""}).status_code == 422
    bad = c.post("/api/people/notes", json={"text": "nobody"})
    assert bad.status_code == 422 and bad.json()["detail"]["error"] == "no_person"


def test_notes_api_is_behind_the_admin_wall(crm, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    c = TestClient(app)
    assert c.get("/api/people/notes?keys=4045550100", follow_redirects=False).status_code in (302, 303, 307, 401, 403)
    r = c.post("/api/people/notes", json={"phone": "4045550100", "text": "x"}, follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401, 403)
    assert "site: x" not in (crm[FB]["notes"] or "")


# ───────── the panes ─────────

def test_every_sales_view_has_the_shared_bar_and_notes():
    html = TestClient(app).get("/admin").text
    assert "/static/admin/sales.css" in html
    for pane, search in (("quotes", "quo-search"), ("inquiries", "inq-search"), ("subscribers", "sub-search"),
                         ("chats", "chat-search"), ("deposits", "dep-search")):
        m = re.search(rf'<section class="panel" data-pane="{pane}"[^>]*>(.*?)</section>', html, re.S)
        assert m, pane
        assert f'id="{search}"' in m.group(1), pane
        assert "hero-eyebrow" not in m.group(1), f"{pane}: the tall intro block is gone"
    for name in ("quotes", "inquiries", "subscribers", "chats", "deposits", "people"):
        js = (ADMIN / f"{name}.js").read_text()
        assert "from './sales_ui.js'" in js, name
        assert "noteSlot(" in js, name


def test_sales_css_and_js_follow_the_admin_rules():
    c = TestClient(app)
    assert c.get("/static/admin/sales.css").status_code == 200
    assert c.get("/static/admin/sales_ui.js").status_code == 200
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "sales.css").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "sales.css: use a token"
    js = (ADMIN / "sales_ui.js").read_text()
    assert "fetch(" not in js and "from '../ui/state.js'" in js and "./shell.js" not in js
    assert "innerHTML" not in js.split("export function fillNotes")[1].split("\n}\n")[0], "note text is set as text"
