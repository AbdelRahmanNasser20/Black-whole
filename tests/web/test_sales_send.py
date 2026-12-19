"""Reply from the page (automation/sales_send.py, /api/people/compose|send|draft). No DB and no provider:
every DB call and both senders are faked. Every person here is invented. Nothing real is ever sent."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app
from automation import customer_notes, sales_send as ss  # noqa: E402 - after the app: customers_store imports web

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
SMS = "sms:+14045550100"
FB = "https://www.facebook.com/messages/t/111"
ADMIN = Path("automation/web/static/admin")


class World:
    def __init__(self):
        self.contacts = [
            {"thread_url": SMS, "platform": "sms", "account_id": "quo", "buyer_name": "Ann Test",
             "phone": "+14045550100", "email": "ann@example.com", "notes": None, "tags": None,
             "red_flags": None, "last_msg_at": NOW - timedelta(hours=3)},
            {"thread_url": FB, "platform": "facebook", "account_id": "fb_page", "buyer_name": "Ann Test",
             "phone": "(404) 555-0100", "email": None, "notes": None, "tags": None, "red_flags": None,
             "last_msg_at": NOW - timedelta(days=2)},
        ]
        self.messages = [{"thread_url": SMS, "ts": NOW - timedelta(hours=3), "sender": "buyer",
                          "body": "Do you still have 100 chairs?", "message_id": "quo:AC_old"}]
        self.bumped = []
        self.provider_calls = []
        self.fail = False
        self.sent = {"day": 0, "last": None}

    def rows(self, key):
        return [dict(r) for r in self.contacts
                if customer_notes.phone10(r["phone"]) == key or (r["email"] or "") == key or r["thread_url"] == key]

    def recent(self, urls, limit=40):
        ms = [m for m in self.messages if m["thread_url"] in urls]
        return sorted(ms, key=lambda m: m["ts"], reverse=True)[:limit]

    def store(self, thread_url, ts, body, message_id, channel):
        if any(m["message_id"] == message_id for m in self.messages):
            n = 0                                   # ON CONFLICT (message_id) DO NOTHING
        else:
            self.messages.append({"thread_url": thread_url, "ts": ts, "sender": "seller", "body": body,
                                  "message_id": message_id})
            n = 1
        self.bumped.append((thread_url, ts, channel))
        return n

    def send_text(self, to, body):
        self.provider_calls.append(("text", to, body))
        if self.fail:
            raise ss.SendError("provider", detail="Quo said 500")
        return {"id": "AC_new1", "ts": None}

    def send_email(self, to, subject, body):
        self.provider_calls.append(("email", to, subject, body))
        if self.fail:
            raise ss.SendError("provider", detail="refused")
        return {"id": "re_1", "ts": None}


@pytest.fixture()
def w(monkeypatch):
    world = World()
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    for name in ("SALES_MAX_SENDS_PER_DAY", "SALES_MIN_SECONDS_BETWEEN_SENDS", "QUO_FROM_NUMBER", "SALES_EMAIL_FROM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SALES_SEND_ENABLED", "1")
    monkeypatch.setenv("QUO_API_KEY", "test-key")
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(ss, "_rows", world.rows)
    monkeypatch.setattr(ss, "_recent", world.recent)
    monkeypatch.setattr(ss, "_sent", lambda: world.sent)
    monkeypatch.setattr(ss, "_store", world.store)
    monkeypatch.setattr(ss, "_ensure_sms", lambda *a: None)
    monkeypatch.setattr(ss, "_send_text", world.send_text)
    monkeypatch.setattr(ss, "_send_email", world.send_email)
    monkeypatch.setattr(ss, "_person_lot_ids", lambda key: ["L1"])
    monkeypatch.setattr(ss, "_lots", lambda ids: [
        {"lot_id": "L1", "title": "Mauve banquet chairs", "city": "Boise", "state": "ID", "status": "owned",
         "price_per_chair": 12, "pickup_address": "100 Main St, Boise, ID", "fulfillment": None}])
    monkeypatch.setattr(ss, "_now", lambda: NOW)
    yield world
    readcache.invalidate_all()
    auth_svc.reset_caches()


def post(path="/api/people/send", **body):
    return TestClient(app).post(path, json=body)


def code(r):
    return (r.json().get("detail") or {}).get("error")


# ───────── the wall ─────────

def test_the_three_routes_are_behind_the_admin_wall(w, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    auth_svc.reset_caches()
    c = TestClient(app)
    walled = (302, 303, 307, 401, 403)
    assert c.get("/api/people/compose?key=4045550100", follow_redirects=False).status_code in walled
    assert c.post("/api/people/send", json={"key": "4045550100", "channel": "text", "body": "hi"},
                  follow_redirects=False).status_code in walled
    assert c.post("/api/people/draft", json={"key": "4045550100", "body": "hi"},
                  follow_redirects=False).status_code in walled
    assert w.provider_calls == []


# ───────── the gate ─────────

def test_gate_off_is_503_and_calls_no_provider(w, monkeypatch):
    monkeypatch.delenv("SALES_SEND_ENABLED")
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (503, "send_off")
    assert w.provider_calls == [] and len(w.messages) == 1 and w.bumped == []


def test_gate_on_without_the_provider_key_is_still_off(w, monkeypatch):
    monkeypatch.delenv("QUO_API_KEY")
    assert post(key="4045550100", channel="text", body="hi").status_code == 503
    assert w.provider_calls == []
    out = TestClient(app).get("/api/people/compose?key=4045550100").json()
    assert {c["key"]: c["can_send"] for c in out["channels"]} == {"text": False, "email": True}


def test_the_gate_is_off_by_default(monkeypatch):
    monkeypatch.delenv("SALES_SEND_ENABLED", raising=False)
    monkeypatch.setenv("QUO_API_KEY", "k")
    assert ss.enabled() is False and ss.can_send("text") is False


# ───────── a send ─────────

def test_a_text_goes_to_the_number_on_the_crm_row_not_the_one_from_the_browser(w):
    r = post(key="4045550100", channel="text", body="Yes, 100 in stock.", to="+19995550000", phone="+19995550000")
    assert r.status_code == 200, r.text
    assert w.provider_calls == [("text", "+14045550100", "Yes, 100 in stock.")]
    assert r.json()["to"] == "+14045550100"


def test_success_stores_exactly_one_outgoing_row_and_bumps_the_dates(w):
    r = post(key="4045550100", channel="text", body="Yes, 100 in stock.")
    new = [m for m in w.messages if m["sender"] == "seller"]
    assert len(new) == 1
    assert (new[0]["thread_url"], new[0]["body"], new[0]["message_id"]) == (SMS, "Yes, 100 in stock.", "quo:AC_new1")
    assert w.bumped == [(SMS, NOW, "sms")]
    assert r.json() == {"ok": True, "channel": "text", "to": "+14045550100", "message_id": "quo:AC_new1", "saved": True}


def test_the_stored_id_is_the_one_the_quo_sync_uses_so_the_sync_never_adds_it_twice(w):
    post(key="4045550100", channel="text", body="Yes, 100 in stock.")
    assert w.store(SMS, NOW, "Yes, 100 in stock.", "quo:AC_new1", "sms") == 0     # the sync finds it there
    assert sum(m["message_id"] == "quo:AC_new1" for m in w.messages) == 1
    assert "ON CONFLICT (message_id)" in ss._INSERT_SQL and "DO NOTHING" in ss._INSERT_SQL


def test_a_provider_failure_stores_nothing(w):
    w.fail = True
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (502, "provider")
    assert len(w.messages) == 1 and w.bumped == []


def test_an_email_needs_a_subject_and_goes_to_the_email_on_the_row(w):
    assert code(post(key="4045550100", channel="email", body="Hello")) == "no_subject"
    r = post(key="4045550100", channel="email", body="Hello", subject="Your chairs", email="x@evil.example")
    assert r.status_code == 200, r.text
    assert w.provider_calls == [("email", "ann@example.com", "Your chairs", "Hello")]
    assert w.messages[-1]["message_id"] == "site-email:re_1"


def test_a_channel_the_person_does_not_have_is_refused(w):
    w.contacts[0]["email"] = None
    r = post(key="4045550100", channel="email", body="Hello", subject="s")
    assert (r.status_code, code(r)) == (422, "no_destination")
    assert code(post(key="4045550100", channel="facebook", body="x")) == "bad_channel"
    assert post(key="9995550000", channel="text", body="x").status_code == 404
    assert w.provider_calls == []


# ───────── the caps ─────────

def test_the_day_cap_refuses_the_next_send(w, monkeypatch):
    monkeypatch.setenv("SALES_MAX_SENDS_PER_DAY", "2")
    w.sent = {"day": 2, "last": NOW - timedelta(hours=1)}
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (429, "day_cap")
    assert w.provider_calls == []


def test_two_sends_need_the_gap_between_them(w):
    w.sent = {"day": 1, "last": NOW - timedelta(seconds=5)}
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (429, "too_soon")
    assert r.json()["detail"]["wait_s"] == 15 and w.provider_calls == []
    w.sent = {"day": 1, "last": NOW - timedelta(seconds=21)}
    assert post(key="4045550100", channel="text", body="hi").status_code == 200


def test_the_defaults_are_40_a_day_and_20_seconds(w):
    assert (ss.max_per_day(), ss.min_gap_seconds()) == (40, 20)
    assert "24 hours" in ss._SENT_SQL and "FROM messages" in ss._SENT_SQL     # counted from stored rows


# ───────── who must not get a message ─────────

@pytest.mark.parametrize("word", ["STOP", "stop.", "Unsubscribe", " Stop texting me", "opt out please", "REMOVE ME"])
def test_a_person_who_answered_stop_gets_nothing(w, word):
    w.messages.append({"thread_url": SMS, "ts": NOW - timedelta(minutes=5), "sender": "buyer", "body": word,
                       "message_id": "quo:AC_stop"})
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (409, "opted_out")
    assert w.provider_calls == []


def test_stop_inside_a_normal_sentence_is_not_an_opt_out(w):
    w.messages.append({"thread_url": SMS, "ts": NOW - timedelta(minutes=5), "sender": "buyer",
                       "body": "I can stop by on Friday", "message_id": "quo:AC_x"})
    assert post(key="4045550100", channel="text", body="hi").status_code == 200


@pytest.mark.parametrize("field,value", [("notes", "2026-12-01 site: FRAUD, typosquat"), ("tags", "{do_not_contact}"),
                                         ("red_flags", '["scam"]')])
def test_a_fraud_or_do_not_contact_person_gets_nothing(w, field, value):
    w.contacts[1][field] = value
    r = post(key="4045550100", channel="text", body="hi")
    assert (r.status_code, code(r)) == (409, "do_not_contact")
    assert w.provider_calls == []


# ───────── what must never go out ─────────

@pytest.mark.parametrize("body", ["Gate code is 4321", "the gate is 4321#", "entry code: 9911", "dock door 12 code 5512",
                                  "keypad 0042", "Use code 7788 at the door", "lockbox combo 1234", "4321 is the code"])
def test_a_text_with_a_gate_entry_or_dock_code_is_refused(w, body):
    r = post(key="4045550100", channel="text", body=body)
    assert (r.status_code, code(r)) == (422, "secret")
    assert w.provider_calls == []
    assert code(post("/api/people/draft", key="4045550100", body=body)) == "secret"


@pytest.mark.parametrize("body", ["100 Main St, Unit 4, Boise", "We have 250 chairs at $12 each", "Call (240) 453-4716",
                                  "Pickup is 9 AM to 5 PM, ZIP 83702"])
def test_an_address_a_price_or_a_phone_is_not_a_code(body):
    assert ss.has_secret(body) is False


def test_empty_and_too_long_are_refused(w):
    assert code(post(key="4045550100", channel="text", body="   ")) == "empty"
    assert code(post(key="4045550100", channel="text", body="x" * 1601)) == "too_long"
    assert w.provider_calls == []


# ───────── the composer payload ─────────

def test_compose_gives_channels_the_last_three_messages_and_the_limits(w):
    for i in range(4):
        w.messages.append({"thread_url": FB, "ts": NOW - timedelta(minutes=50 - i), "sender": "seller",
                           "body": f"m{i}", "message_id": f"fb:{i}"})
    w.sent = {"day": 3, "last": NOW - timedelta(seconds=8)}
    out = TestClient(app).get("/api/people/compose?key=4045550100").json()
    assert [(c["key"], c["to"], c["can_send"], c["blocked"]) for c in out["channels"]] == [
        ("text", "+14045550100", True, None), ("email", "ann@example.com", True, None)]
    assert [m["body"] for m in out["recent"]] == ["m1", "m2", "m3"]
    assert out["limits"]["left"] == 37 and out["limits"]["wait_s"] == 12 and out["limits"]["per_day"] == 40
    assert out["suggested"] is None                       # the drafting hook answers nothing yet
    assert TestClient(app).get("/api/people/compose?key=9995550000").status_code == 404


def test_quick_inserts_are_an_allow_list_and_never_the_storage_note(w):
    assert ss.lot_inserts([{"title": "Mauve banquet chairs", "city": "Boise", "state": "ID", "status": "owned",
                            "price_per_chair": 12, "pickup_address": "100 Main St, Boise, ID",
                            "storage_note": "GATE 4321 unit 9"}]) == [
        {"label": "Lot name", "text": "Mauve banquet chairs"}, {"label": "Price per chair", "text": "$12 per chair"},
        {"label": "Lot city", "text": "Boise, ID"}, {"label": "Pickup address", "text": "100 Main St, Boise, ID"}]
    assert "storage_note" not in ss._LOTS_SQL
    assert "4321" not in TestClient(app).get("/api/people/compose?key=4045550100").text


@pytest.mark.parametrize("lot", [{"status": "listed"}, {"status": "active_bid"}, {"status": "owned", "fulfillment": "dropship"},
                                 {"status": "owned", "pickup_address": "100 Main St gate 4321"}])
def test_the_street_address_is_only_for_a_lot_we_hold(lot):
    row = {"title": "Chairs", "city": "Boise", "state": "ID", "pickup_address": "100 Main St", **lot}
    assert "Pickup address" not in [i["label"] for i in ss.lot_inserts([row])]


# ───────── drafts ─────────

def test_save_draft_is_a_dated_note_on_the_person_and_sends_nothing(w, monkeypatch):
    seen = {}
    monkeypatch.setattr(customer_notes, "_match_many", lambda phones, emails: [dict(w.contacts[0])])
    monkeypatch.setattr(customer_notes, "_append", lambda url, line: seen.update(url=url, line=line) or 1)
    monkeypatch.setattr(customer_notes, "_today", lambda: "2026-12-19")
    r = post("/api/people/draft", key="4045550100", body="Yes, 100 in stock.")
    assert r.status_code == 200, r.text
    assert seen == {"url": SMS, "line": "2026-12-19 site draft: Yes, 100 in stock."}
    assert w.provider_calls == [] and len(w.messages) == 1


def test_the_plain_note_line_is_unchanged():
    assert customer_notes.note_line("hi", "2026-12-19") == "2026-12-19 site: hi"


# ───────── code rules ─────────

def test_the_sql_is_parameterized_and_handlers_are_plain_def():
    import inspect
    from automation.web import customers_routes as routes
    src = Path("automation/sales_send.py").read_text()
    assert "psycopg" not in src and ".format(" not in src
    for fn in (routes.people_compose, routes.people_send, routes.people_draft):
        assert not inspect.iscoroutinefunction(fn)


def test_no_model_is_called_in_this_path():
    src = Path("automation/sales_send.py").read_text().lower()
    assert not any(w in src for w in ("anthropic", "openai", "gemini", "groq", "ollama"))
    assert ss.draft_hook({}, []) is None


def test_the_composer_asks_twice_and_never_uses_a_browser_dialog():
    js = (ADMIN / "reply.js").read_text()
    assert "confirm(" not in js and "alert(" not in js and "prompt(" not in js
    assert "data-reply-confirm" in js and "/api/people/send" in js and "/api/people/draft" in js
    assert "innerHTML" not in js.split("function showConfirm")[1].split("\n}\n")[0]      # names go in as text
    crm = (ADMIN / "crm.js").read_text()
    assert "replySlot" in crm and "wireReply" in crm
    css = (ADMIN / "reply.css").read_text()
    import re
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)                                   # tokens only
