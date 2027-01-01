"""Meta lead-ad forms -> inquiry + CRM person (automation/meta_leads.py, /meta/leads). No network, no DB.
Every person and id here is invented."""
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from automation.web.app import app  # first: the app import order avoids a circular import in customers_store
from automation import customer_notes, customers_store, inventory, meta_leads as ml
from automation.web import rate_limit

SECRET = "app-secret-for-tests"


def lead(lead_id="1001", **fields):
    base = {"full_name": "Dana Example", "phone_number": "+1 (404) 555-0100", "email": "Dana@Example.com"}
    base.update(fields)
    return {"id": lead_id, "created_time": "2026-12-19T10:00:00+0000", "form_id": "77", "ad_id": "9",
            "ad_name": "Chairs ad", "campaign_name": "Winter", "platform": "ig",
            "field_data": [{"name": k, "values": [v]} for k, v in base.items() if v is not None]}


# ───────── parser ─────────

def test_parse_full_name_phone_email_and_source():
    p = ml.parse_lead(lead(), "Chair form")
    assert (p["name"], p["phone"], p["email"]) == ("Dana Example", "4045550100", "dana@example.com")
    assert (p["leadgen_id"], p["form_name"], p["platform"], p["ad_name"]) == ("1001", "Chair form", "Instagram", "Chairs ad")


def test_parse_first_and_last_name():
    assert ml.parse_lead(lead(full_name=None, first_name="Dana", last_name="Example"))["name"] == "Dana Example"


@pytest.mark.parametrize("raw,want", [("4045550100", "4045550100"), ("+14045550100", "4045550100"),
                                      ("404.555.0100", "4045550100"), ("1-404-555-0100", "4045550100"),
                                      ("555-0100", None), ("+44 20 7946 0958", None), ("", None)])
def test_phone_formats(raw, want):
    assert ml.phone10(raw) == want


def test_custom_questions_quantity_and_zip():
    p = ml.parse_lead(lead(zip_code="85004-1234", city="Phoenix", state="AZ",
                           how_many_chairs_do_you_need="about 250", event_type="Church"))
    assert (p["zip_code"], p["quantity"]) == ("85004", 250)
    assert p["answers"] == ["How many chairs do you need: about 250", "Event type: Church"]
    msg = ml.message_of({**p, "form_name": "Chair form"})
    assert msg.startswith("[FB LEAD FORM] Chair form\n") and "Place: Phoenix, AZ" in msg
    assert "Event type: Church" in msg and msg.endswith("\nleadgen:1001")


QUESTIONS = [                           # the live Columbus form: Meta keeps an option's OLD key when its text is edited
    {"key": "when_do_you_need_them?", "label": "When do you need them?", "type": "CUSTOM",
     "options": [{"key": "within_the_week", "value": "within the week"}, {"key": "within_a_week_", "value": "1 month+"}]},
    {"key": "how_many_chairs?_(e.g._200)", "label": "How many chairs? (e.g. 200)", "type": "CUSTOM"},
    {"key": "email", "label": "Email", "type": "EMAIL"}]


def test_answers_show_the_words_the_buyer_saw():
    p = ml.parse_lead(lead(**{"when_do_you_need_them?": "within_a_week_", "how_many_chairs?_(e.g._200)": "60"}),
                      "Columbus", QUESTIONS)
    assert p["answers"] == ["When do you need them?: 1 month+", "How many chairs? (e.g. 200): 60"]
    assert p["quantity"] == 60


def test_a_viewing_date_is_never_the_chair_count():
    p = ml.parse_lead(lead(**{"when_are_you_free_to_see_the_chairs?_(day_and_time,_after_january_4)": "Jan 5 at 3pm",
                              "phone_number_2": "4045550199", "how_many_chairs?_(e.g._200)": "235"}))
    assert p["quantity"] == 235


def test_poll_and_webhook_use_the_form_questions(store, monkeypatch):
    raw = lead("1003", **{"when_do_you_need_them?": "within_a_week_"})

    def get(path, **kw):
        form = {"id": "77", "name": "Columbus", "questions": QUESTIONS}
        if path == "me/leadgen_forms":
            return {"data": [form]}
        return form if path == "77" else raw if path == "1003" else {"data": [raw]}

    monkeypatch.setattr(ml, "_get", get)
    assert ml.fetch_and_ingest("1003")["stored"] is True
    store["inquiries"].clear()
    assert ml.poll_once()["stored"] == 1
    assert "When do you need them?: 1 month+" in store["inquiries"][0]["message"]


def test_missing_zip_and_bad_phone_are_kept_visible():
    p = ml.parse_lead(lead(phone_number="12345"))
    assert p["zip_code"] is None and p["phone"] is None
    assert "Phone as typed: 12345" in ml.message_of(p)


def test_no_zip_lead_passes_the_inquiry_zip_rule(monkeypatch):
    seen = {}

    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def commit(self): pass
        def execute(self, sql, vals):
            seen["vals"] = vals
            return type("C", (), {"fetchone": lambda s: {"id": 5}})()

    monkeypatch.setattr(inventory, "connect", lambda: Conn())
    monkeypatch.setattr(inventory, "get_inquiry", lambda i: {"id": i})
    monkeypatch.setattr(inventory, "inquiries_have_zip_column", lambda: True)
    assert inventory.create_inquiry(kind="buy", name="Dana", phone="4045550100",
                                    message=ml.message_of(ml.parse_lead(lead()))) == {"id": 5}
    with pytest.raises(ValueError):
        inventory.create_inquiry(kind="buy", name="Dana", phone="4045550100", message="hello [FB LEAD FORM]")


def test_source_chip():
    assert customers_store.SOURCES["fb_lead"] == "FB Lead Form" and "fb_lead" in customers_store.DEFAULT_SOURCES
    assert customers_store.source_of({"account_id": "fb_lead", "platform": "sms"}) == "fb_lead"


# ───────── ingest ─────────

@pytest.fixture()
def store(monkeypatch):
    s = {"inquiries": [], "alerts": [], "notes": []}

    def create_inquiry(**kw):
        row = {"id": len(s["inquiries"]) + 1, "zip_code": kw.get("zip_code"),
               "quantity_interested": kw.get("quantity_interested"), **kw}
        s["inquiries"].append(row)
        return row

    monkeypatch.setattr(inventory, "create_inquiry", create_inquiry)
    monkeypatch.setattr(ml, "_already", lambda i: any(q["message"].endswith(ml.marker(i)) for q in s["inquiries"]))
    monkeypatch.setattr(ml, "_other_way_in", lambda i, phone: any(
        q["phone"] == phone and ("leadgen:fbmsg" in q["message"]) != i.startswith("fbmsg") for q in s["inquiries"]))
    monkeypatch.setattr(ml, "_alert", lambda row, lead: s["alerts"].append(row["id"]))
    monkeypatch.setattr(customer_notes, "add_note", lambda **kw: s["notes"].append(kw))
    monkeypatch.setattr(ml, "_cursor", {})
    monkeypatch.setattr(ml, "_forms", {}, raising=False)
    monkeypatch.setattr(ml, "_last_perm_log", 0.0)
    return s


def test_duplicate_lead_is_one_inquiry_one_alert(store):
    p = ml.parse_lead(lead(), "Chair form")
    assert ml.ingest(p) == {"stored": True, "inquiry_id": 1}
    assert ml.ingest(p) == {"stored": False, "reason": "duplicate"}
    assert len(store["inquiries"]) == 1 and store["alerts"] == [1]
    assert store["inquiries"][0]["kind"] == "buy" and store["inquiries"][0]["phone"] == "4045550100"
    assert len(store["notes"]) == 1 and store["notes"][0]["account_id"] == "fb_lead"


def test_lead_with_no_contact_is_not_stored(store):
    assert ml.ingest(ml.parse_lead(lead(phone_number="12", email="nope")))["reason"] == "no_contact"
    assert store["inquiries"] == []


def test_failed_note_or_alert_keeps_the_lead(store, monkeypatch):
    monkeypatch.setattr(customer_notes, "add_note", lambda **kw: 1 / 0)
    assert ml.ingest(ml.parse_lead(lead()))["stored"] is True and store["alerts"] == [1]


def test_new_contact_row_carries_the_fb_lead_account(monkeypatch):
    made = []
    monkeypatch.setattr(customer_notes, "_matches", lambda p, e: [])
    monkeypatch.setattr(customer_notes, "_append", lambda url, line: 1)
    monkeypatch.setattr(customer_notes.db, "execute", lambda sql, params: made.append(params))
    customer_notes.add_note(phone="4045550100", email=None, name="Dana", text="x", account_id="fb_lead")
    customer_notes.add_note(phone="4045550101", email=None, name="Omar", text="x")
    assert made[0][0] == "sms:+14045550100" and made[0][-1] == "fb_lead" and made[1][-1] == "site_form"


# ───────── Graph errors + poll ─────────

def test_fetch_permission_error_is_handled(store, monkeypatch):
    def refuse(path, **kw):
        raise ml.GraphError(403, 200, "(#200) Requires pages_manage_ads permission")
    monkeypatch.setattr(ml, "_get", refuse)
    assert ml.fetch_and_ingest("1001") == {"stored": False, "reason": "graph"}
    assert ml.poll_once() == {"forms": 0, "seen": 0, "stored": 0, "error": "permission"}


def test_permission_error_logs_once_an_hour(store, monkeypatch, caplog):
    monkeypatch.setattr(ml, "_get", lambda path, **kw: (_ for _ in ()).throw(ml.GraphError(400, 200, "no")))
    with caplog.at_level("WARNING"):
        ml.poll_once(); ml.poll_once(); ml.poll_once()
    assert len([r for r in caplog.records if "leads_retrieval" in r.getMessage()]) == 1


def test_poll_cursor_moves_and_bounds_pages(store, monkeypatch):
    calls = []

    def get(path, **kw):
        if path == "me/leadgen_forms":
            return {"data": [{"id": "77", "name": "Chair form"}]}
        since = json.loads(kw["filtering"])[0]["value"]
        calls.append(since)
        fresh = [lead("1001"), lead("1002", phone_number="4045550102")] if len(calls) == 1 else []
        return {"data": fresh, "paging": {"cursors": {"after": "x"}, "next": "more"}}

    monkeypatch.setattr(ml, "_get", get)
    t0 = ml._unix("2026-12-19T10:00:00+0000") + 100
    first = ml.poll_once(now=t0)
    assert (first["forms"], first["stored"]) == (1, 2) and len(calls) == ml.MAX_PAGES
    assert calls[0] == t0 - ml.lookback_seconds()
    assert ml._cursor["77"] == ml._unix("2026-12-19T10:00:00+0000")
    calls.clear()
    assert ml.poll_once(now=t0 + 300)["stored"] == 0 and calls[0] == ml._cursor["77"]
    assert store["inquiries"][0]["message"].startswith("[FB LEAD FORM] Chair form")


# ───────── the Messenger copy of a form ─────────

FORM = ("Hello! I filled out your form and would like to know more about your business.\n"
        "When are you free to see the chairs? (day and time, after January 4): Friday 2pm\n"
        "Full name: Dana Example\nWhen do you need them?: 3 month\nPhone number: (404) 555-0100\n"
        "How many chairs? (e.g. 200): 500\nEmail: dana@example.com\nZip code: 43229\n"
        "What are they for?: Restaurant / hospitality")


def _inbox(monkeypatch, *msgs):
    monkeypatch.setattr(ml, "_get", lambda path, **kw: {"id": "PAGE"} if path == "me" else
                        {"data": [{"id": "t_1", "messages": {"data": list(msgs)}}]})


def _msg(mid="m_1", text=FORM, sender="BUYER", at="2026-12-19T10:00:00+0000"):
    return {"id": mid, "message": text, "from": {"id": sender}, "created_time": at}


NOW = ml._unix("2026-12-19T11:00:00+0000")


def test_form_message_is_parsed():
    p = ml.parse_form_message(_msg())
    assert (p["name"], p["phone"], p["email"], p["zip_code"], p["quantity"]) == (
        "Dana Example", "4045550100", "dana@example.com", "43229", 500)     # "Friday 2pm" is not 2 chairs
    assert "What are they for?: Restaurant / hospitality" in p["answers"]
    assert ml.parse_form_message(_msg(text="are the chairs available? Phone number: 4045550100")) is None


def test_inbox_lead_is_stored_once(store, monkeypatch):
    _inbox(monkeypatch, _msg(), _msg("m_2", "ok thanks"), _msg("m_3", sender="PAGE"))
    assert ml.poll_inbox_once(NOW) == {"seen": 1, "stored": 1, "error": None}
    assert ml.poll_inbox_once(NOW)["stored"] == 0 and len(store["inquiries"]) == 1


def test_old_inbox_lead_is_left_alone(store, monkeypatch):
    _inbox(monkeypatch, _msg())
    assert ml.poll_inbox_once(NOW + 86400) == {"seen": 0, "stored": 0, "error": None}


def test_a_lead_that_came_in_both_ways_is_one_lead(store, monkeypatch):
    ml.ingest(ml.parse_lead(lead()))
    _inbox(monkeypatch, _msg())
    assert ml.poll_inbox_once(NOW)["stored"] == 0 and len(store["inquiries"]) == 1


def test_inbox_error_never_raises(store, monkeypatch):
    monkeypatch.setattr(ml, "_get", lambda path, **kw: (_ for _ in ()).throw(ml.GraphError(400, 190, "expired")))
    assert ml.poll_inbox_once(NOW)["error"] == "permission"


# ───────── webhook ─────────

@pytest.fixture()
def hook(monkeypatch):
    rate_limit.reset()
    monkeypatch.setenv("META_PAGE_TOKEN", "t")
    monkeypatch.setenv("META_APP_SECRET", SECRET)
    monkeypatch.setenv("META_LEADS_VERIFY_TOKEN", "verify-me")
    sent = []
    monkeypatch.setattr(ml, "fetch_async", lambda lead_id, form_id=None: sent.append((lead_id, form_id)))
    return TestClient(app), sent


def _signed(body: bytes, secret=SECRET):
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "Content-Type": "application/json"}


EVENT = json.dumps({"object": "page", "entry": [{"id": "1", "changes": [
    {"field": "leadgen", "value": {"leadgen_id": "1001", "form_id": "77", "page_id": "1"}},
    {"field": "feed", "value": {"leadgen_id": "5"}}]}]}).encode()


def test_gate_off_is_404(monkeypatch):
    monkeypatch.delenv("META_PAGE_TOKEN", raising=False)
    c = TestClient(app)
    assert c.get("/meta/leads", params={"hub.mode": "subscribe"}).status_code == 404
    assert c.post("/meta/leads", content=EVENT, headers=_signed(EVENT)).status_code == 404
    assert ml.start() is False


def test_post_needs_the_app_secret(hook, monkeypatch):
    monkeypatch.delenv("META_APP_SECRET")
    assert hook[0].post("/meta/leads", content=EVENT, headers=_signed(EVENT)).status_code == 404


def test_verify_handshake(hook):
    c, _ = hook
    ok = c.get("/meta/leads", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "4242"})
    assert ok.status_code == 200 and ok.text == "4242"
    assert c.get("/meta/leads", params={"hub.mode": "subscribe", "hub.verify_token": "wrong",
                                        "hub.challenge": "4242"}).status_code == 403


def test_signature_good_bad_missing(hook):
    c, sent = hook
    assert c.post("/meta/leads", content=EVENT, headers=_signed(EVENT, "other")).status_code == 403
    assert c.post("/meta/leads", content=EVENT, headers={"Content-Type": "application/json"}).status_code == 403
    assert sent == []
    r = c.post("/meta/leads", content=EVENT, headers=_signed(EVENT))
    assert r.status_code == 200 and r.json() == {"ok": True, "leads": 1} and sent == [("1001", "77")]


def test_signature_helper():
    good = _signed(b"{}")["X-Hub-Signature-256"]
    assert ml.signature_ok(SECRET, b"{}", good)
    assert not ml.signature_ok(SECRET, b"{ }", good) and not ml.signature_ok("", b"{}", good)
    assert not ml.signature_ok(SECRET, b"{}", None) and not ml.signature_ok(SECRET, b"{}", good[7:])
