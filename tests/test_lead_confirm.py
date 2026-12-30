"""Confirmation text to a new buyer (automation/lead_confirm.py). No DB, no Quo, no Telegram: all faked.
Every person here is invented."""
from datetime import datetime, timedelta, timezone

import pytest

import automation.web.app  # noqa: F401 - customers_store imports web, so the app must load first
from automation import customer_notes, lead_confirm as lc, sales_send as ss

DAY = datetime(2026, 12, 28, 18, 0, tzinfo=timezone.utc)      # 1 PM Eastern
NIGHT = datetime(2026, 12, 28, 8, 0, tzinfo=timezone.utc)     # 3 AM Eastern
PHONE = "+14045550100"
CHAT = "[SITE CHAT] chairs: 37201 | type: Church chairs | qty: 100 | pay: Cash App | date: Tuesday"


def lead(**kw):
    return {"id": "7", "kind": "buy", "name": "ann test", "phone": "(404) 555-0100", "email": None, "zip_code": "30303",
            "quantity_interested": 100, "message": CHAT, "created_at": DAY, "lot_title": None, **kw}


class World:
    def __init__(self):
        self.leads, self.messages, self.sends = [lead()], {}, []
        self.texts, self.contacts, self.pings, self.live = [], [], [], []
        self.quo_phones, self.fail, self.unsub, self.rows = set(), False, False, []
        self.caps = {"n": 0, "last": None}

    def fetch_all(self, sql, params=()):
        return [x for x in self.leads if f"lead-confirm:{x['id']}" not in self.messages]

    def fetch_one(self, sql, params=()):
        if sql is lc._CAPS_SQL:
            return self.caps
        if sql is lc._UNSUB_SQL:
            return {"x": 1} if self.unsub else None
        return {"x": 1} if any(m["thread"] == params[0] and m["sender"] == "seller"
                               for m in self.messages.values()) else None

    def execute(self, sql, params=()):
        if sql is lc._LOCK_SQL:
            if params[3] in self.messages:
                return 0
            self.messages[params[3]] = {"thread": params[0], "sender": "bot", "body": params[2]}
        elif sql is lc._SENT_SQL:
            self.sends.append(params)
        elif sql.startswith("DELETE"):
            self.messages.pop(params[0])
        elif sql.startswith("UPDATE messages"):
            self.messages[params[1]]["body"] = params[0]
        return 1

    def store(self, thread, ts, body, message_id, channel):
        self.messages[message_id] = {"thread": thread, "sender": "seller", "body": body}

    def send(self, to, body):
        self.texts.append((to, body))
        if self.fail:
            raise ss.SendError("provider", detail="Quo said 500")
        return {"id": f"AC{len(self.texts)}", "ts": None}

    def quo(self, method, path, *, params=None, body=None):
        if path == "/contacts" and method == "GET":
            return {"data": [{"defaultFields": {"phoneNumbers": [{"value": p}]}} for p in self.quo_phones]}
        if path == "/contacts":
            self.contacts.append(body["defaultFields"])
            self.quo_phones.add(body["defaultFields"]["phoneNumbers"][0]["value"])
            return {}
        if path == "/phone-numbers":
            return {"data": [{"id": "PN1", "number": ss.from_number()}]}
        return {"data": self.live}


@pytest.fixture()
def w(monkeypatch):
    world = World()
    for name in ("MAX_SENDS_PER_DAY", "MIN_SECONDS_BETWEEN_SENDS", "QUO_FROM_NUMBER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(lc.db, "fetch_all", world.fetch_all)
    monkeypatch.setattr(lc.db, "fetch_one", world.fetch_one)
    monkeypatch.setattr(lc.db, "execute", world.execute)
    monkeypatch.setattr(lc, "_quo", world.quo)
    monkeypatch.setattr(lc, "_place", lambda z: "Atlanta GA")
    monkeypatch.setattr(lc, "_ping", world.pings.append)
    monkeypatch.setattr(lc, "_saved", set())
    monkeypatch.setattr(lc, "_skipped", set())
    monkeypatch.setattr(ss, "_send_text", world.send)
    monkeypatch.setattr(ss, "_store", world.store)
    monkeypatch.setattr(ss, "_rows", lambda key: world.rows)
    monkeypatch.setattr(ss, "_recent", lambda urls, limit=40: [])
    monkeypatch.setattr(customer_notes, "_create", lambda *a, **k: None)
    return world


def test_the_text_says_who_we_are_and_what_they_asked_for():
    assert lc.body_for(lead()) == (
        "Hi Ann, this is Abdel with Black Whole. I got your request on black-whole.com for 100 church chairs. "
        "I saved your contact and will get back to you shortly.")
    assert "for 100 chairs (Brown, Banquet Chairs)." in lc.body_for(
        lead(message=None, lot_title="Brown – Banquet_Chairs"))
    assert "for 100 chairs (Burgundy Stacking Chairs)." in lc.body_for(
        lead(message=None, lot_title="120 Burgundy Stacking Chairs (Nashville, TN)"))
    fb = lc.body_for(lead(name="Facebook lead", message="[FB LEAD FORM] form", quantity_interested=None))
    assert fb.startswith("Hi, this is Abdel") and "request on Facebook for chairs." in fb


@pytest.mark.parametrize("answer,want", [
    ("Friday", "You said Friday works to come see the chairs. What date and time are best for you?"),
    ("tuesday afternoon", "You said Tuesday afternoon works to come see the chairs. What date and time are best for you?"),
    ("Flexible", "What day and time are you free to come see the chairs?"),
    ("Monday or Friday", "What day and time are you free to come see the chairs?"),
    ("call 900 now http://evil.example", "What day and time are you free to come see the chairs?")])
def test_a_facebook_lead_is_asked_when_they_can_see_the_chairs(answer, want):
    msg = ("[FB LEAD FORM] Messenger form\n"
           f"When are you free to see the chairs? (day and time, after january 4): {answer}\nleadgen:1")
    assert lc.body_for(lead(message=msg, quantity_interested=500)) == (
        f"Hi Ann, this is Abdel with Black Whole. I got your request on Facebook for 500 chairs. {want}")


def test_a_seller_and_a_freight_quote_get_their_own_words():
    sell = lc.body_for(lead(kind="sell", message="Gold chairs"))
    assert "I got your request on black-whole.com to sell your chairs." in sell
    freight = lead(kind="freight", id="f9", name=None, message=None, quantity_interested=200, lot_title="Mauve Chairs")
    assert lc.body_for(freight).startswith("Hi, this is Abdel with Black Whole. I got your freight quote request "
                                           "on black-whole.com for 200 chairs (Mauve Chairs).")
    assert lc.contact_for(lead(kind="sell"), PHONE, "")["defaultFields"]["role"].startswith("Seller")
    assert "Buyer" in lc.contact_for(freight, PHONE, "")["defaultFields"]["firstName"]


def test_what_a_stranger_typed_is_never_copied_into_the_text():
    body = lc.body_for(lead(name="http://evil.example win", message="[SITE CHAT] type: x | type: call 900 now | qty: 5"))
    assert "evil" not in body and "900" not in body and "//" not in body


def test_a_day_lead_gets_one_contact_and_one_text(w):
    assert lc.run_once(DAY)["texted"] == 1
    assert w.texts[0][0] == PHONE
    assert w.contacts[0]["firstName"] == "🪑 ann test — 100ch Atlanta GA (site)"
    assert list(w.messages) == ["quo:AC1"] and len(w.sends) == 1
    lc.run_once(DAY + timedelta(minutes=5))
    assert len(w.texts) == 1 and len(w.contacts) == 1


def test_a_night_lead_is_saved_now_and_texted_in_the_morning(w):
    lc.run_once(NIGHT)
    assert len(w.contacts) == 1 and not w.texts
    lc.run_once(DAY)
    assert len(w.contacts) == 1 and len(w.texts) == 1


def test_an_existing_quo_contact_is_left_alone(w):
    w.quo_phones.add(PHONE)
    lc.run_once(DAY)
    assert not w.contacts and len(w.texts) == 1


def test_no_text_when_we_already_wrote_from_the_quo_app(w):
    w.live = [{"direction": "outgoing", "text": "hey", "createdAt": "2026-12-27T18:00:00.000Z"}]
    lc.run_once(DAY)
    assert not w.texts


@pytest.mark.parametrize("block", ["stop", "unsub", "dnc"])
def test_no_text_to_a_person_who_must_not_get_one(w, block):
    if block == "stop":
        w.live = [{"direction": "incoming", "text": "STOP", "createdAt": "2026-10-01T18:00:00.000Z"}]
    elif block == "unsub":
        w.unsub = True
    else:
        w.rows = [{"tags": "do_not_contact"}]
    lc.run_once(DAY)
    assert not w.texts


def test_the_caps_hold_the_text_for_later(w):
    w.caps = {"n": 30, "last": DAY - timedelta(hours=1)}
    lc.run_once(DAY)
    w.caps = {"n": 1, "last": DAY - timedelta(seconds=30)}
    lc.run_once(DAY)
    assert not w.texts
    w.caps = {"n": 1, "last": DAY - timedelta(seconds=91)}
    lc.run_once(DAY)
    assert len(w.texts) == 1


def test_one_text_a_pass(w):
    w.leads.append(lead(id="8", phone="4045550101"))
    lc.run_once(DAY)
    assert len(w.texts) == 1 and len(w.contacts) == 2


def test_a_failed_send_is_reported_and_never_tried_again(w):
    w.fail = True
    lc.run_once(DAY)
    lc.run_once(DAY)
    assert len(w.texts) == 1 and "failed" in w.pings[0] and len(w.pings) == 1


def test_dark_until_both_settings_are_there(monkeypatch):
    monkeypatch.delenv("LEAD_CONFIRM_ENABLED", raising=False)
    monkeypatch.setenv("QUO_API_KEY", "k")
    assert lc.start() is False
    monkeypatch.setenv("LEAD_CONFIRM_ENABLED", "1")
    monkeypatch.delenv("QUO_API_KEY")
    assert lc.start() is False
