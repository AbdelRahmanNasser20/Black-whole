"""Reply watcher: referral found -> draft -> operator sends. No network, no DB: both are faked."""
import base64
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from automation import reply_watcher as rw
from automation import sales_send
from automation.web import auth as auth_svc
from automation.web import reply_routes
from automation.web.app import app

INBOX = "abdel.nasser@black-whole.com"
OURS = {"messageId": "m1", "threadId": "t1", "sender": f"Abdel Nasser <{INBOX}>", "labelIds": ["SENT"],
        "messageTimestamp": "2026-12-08T15:45:00Z",
        "messageText": "When you rotate out banquet chairs, I buy the whole lot."}
REPLY = {"messageId": "m2", "threadId": "t1", "sender": "Lee Moss <lee@venue.example>",
         "to": f"Abdel Nasser <{INBOX}>, Kit Brody <brodyk@venue.example>", "labelIds": ["INBOX"],
         "subject": "Re: Your banquet chairs", "messageTimestamp": "2026-12-08T16:03:49Z",
         "messageText": "Hi\r\nPlease reach out to\r\nKit Brody - added to this email.\r\n\r\nLee Moss\r\n\r\n"
                        f"On Tue, Dec 8, 2026 at 8:45 AM Abdel Nasser <{INBOX}>\r\nwrote:\r\n\r\n"
                        "> write to old@elsewhere.example\r\n"}
ANSWER = {"kind": "referral", "org_type": "venue", "org": "The Barn", "we_are": "buying",
          "target_name": "Kit Brody", "target_email": "brodyk@venue.example", "summary": "Ask Kit."}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("REPLY_INBOXES", f"{INBOX}=ca_1, second@bwliquidation.com=ca_2")
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()


@pytest.fixture
def world(monkeypatch):
    """Fake mailbox, model and store."""
    w = {"thread": [OURS, REPLY], "answer": dict(ANSWER), "stored": [], "calls": [], "wrote": False}

    def call(tool, account, args):
        w["calls"].append((tool, account, args))
        if tool == "GMAIL_FETCH_MESSAGE_BY_THREAD_ID":
            return {"messages": w["thread"]}
        if tool == "GMAIL_FETCH_EMAILS":
            return {"messages": [{"messageId": "x"}] if w["wrote"] else []}
        return {"id": "sent1"}

    from deals import llm_provider
    monkeypatch.setattr(rw, "call", call)
    monkeypatch.setattr(llm_provider, "chat", lambda prompt, **k: json.dumps(w["answer"]))
    monkeypatch.setattr(rw, "_store", lambda row: w["stored"].append(row) or row)
    monkeypatch.setattr(rw, "blocked", lambda email: False)
    return w


# ── reading ──

def test_new_text_drops_the_quoted_mail_even_when_the_wrote_line_wraps():
    text = rw.new_text(REPLY["messageText"])
    assert text.endswith("Lee Moss") and "elsewhere" not in text


def test_candidates_are_the_other_people_only():
    assert rw.candidates(REPLY, rw.new_text(REPLY["messageText"])) == {"brodyk@venue.example": "Kit Brody"}


def test_an_address_the_model_made_up_is_dropped():
    found = rw.parse_answer(json.dumps({**ANSWER, "target_email": "kit@guess.example"}), {"brodyk@venue.example": ""})
    assert found["target_email"] == ""


def test_a_link_in_a_name_never_reaches_the_draft():
    found = rw.parse_answer(json.dumps({**ANSWER, "org": "Win at https://bad.example"}), {})
    assert found["org"] == ""


@pytest.mark.parametrize("text", ["", "sorry", "{not json}", '{"kind": "party"}', "[1]"])
def test_a_useless_model_answer_is_an_error_not_a_result(text):
    with pytest.raises(rw.WatchError):
        rw.parse_answer(text, {})


# ── one mail ──

def test_referral_becomes_a_draft_to_the_new_person(world):
    row = rw.handle(REPLY, INBOX, "ca_1")
    assert (row["status"], row["draft_to"], row["in_thread"]) == ("drafted", "brodyk@venue.example", False)
    assert row["draft_body"].startswith("Hi Kit,\n\nLee Moss at The Barn said you are the right person")
    assert "I buy the whole lot" in row["draft_body"] and INBOX in row["draft_body"]
    assert "better rates than other liquidation companies" in row["draft_body"]
    assert "up to 7,000 chairs, and more" in row["draft_body"] and "500" not in row["draft_body"]
    assert "before removal" not in row["draft_body"] and "my crew" not in row["draft_body"]   # operator, 2026-12-22
    assert "\u2014" not in row["draft_body"] and "\u2013" not in row["draft_body"]
    assert not [c for c in world["calls"] if "SEND" in c[0] or "REPLY" in c[0]]


def test_no_address_asks_the_sender_in_the_same_thread(world):
    world["answer"]["target_email"] = ""
    row = rw.handle(REPLY, INBOX, "ca_1")
    assert (row["draft_to"], row["in_thread"]) == ("lee@venue.example", True)
    assert "best email for Kit Brody" in row["draft_body"]


def test_a_mail_that_does_not_answer_us_is_stored_without_content(world):
    world["thread"] = [REPLY]
    assert rw.handle(REPLY, INBOX, "ca_1") is None
    row = world["stored"][0]
    assert row["status"] == "ignored" and "reply_text" not in row and "from_email" not in row


def test_our_later_mail_does_not_make_theirs_a_reply(world):
    world["thread"] = [REPLY, {**OURS, "messageTimestamp": "2026-12-09T00:00:00Z"}]
    assert rw.handle(REPLY, INBOX, "ca_1") is None


def test_out_of_office_gets_no_draft(world):
    world["answer"]["kind"] = "auto"
    row = rw.handle(REPLY, INBOX, "ca_1")
    assert row["status"] == "logged" and "draft_to" not in row


def test_out_of_office_that_names_a_stand_in_is_not_a_referral(world):
    mail = {**REPLY, "messageText": "I am out of the office until Jan 4. For urgent matters contact Kit."}
    assert rw.handle(mail, INBOX, "ca_1")["kind"] == "auto"


@pytest.mark.parametrize("ours,want", [
    ("When you rotate out chairs, I buy the whole lot in one pickup.", "buying"),
    ("We have 1,200 used banquet chairs near you at $17 each.", "selling"),
    ("Hello there.", "unknown")])
def test_our_own_words_decide_who_buys(ours, want):
    assert rw.we_are(ours, "unknown") == want


def test_greeting_keeps_a_title_with_the_name():
    assert (rw.first_name("Pastor Dan Hill"), rw.first_name("Kit Brody")) == ("Pastor Dan Hill", "Kit")


def test_a_person_who_said_no_gets_no_sendable_draft(world, monkeypatch):
    monkeypatch.setattr(rw, "blocked", lambda email: True)
    row = rw.handle(REPLY, INBOX, "ca_1")
    assert row["status"] == "logged" and "said no" in row["warning"]


def test_already_emailed_is_a_warning(world):
    world["wrote"] = True
    assert "already emailed" in rw.handle(REPLY, INBOX, "ca_1")["warning"]


# ── sending ──

@pytest.fixture
def lead(world, monkeypatch):
    row = {"id": 7, "status": "drafted", "inbox": INBOX, "thread_id": "t1", "draft_to": "brodyk@venue.example",
           "in_thread": False, "from_name": "Lee Moss", "target_name": "Kit Brody", "summary": ""}
    writes = []
    monkeypatch.setenv("REPLY_SEND_ENABLED", "1")
    monkeypatch.setattr(rw, "get", lambda i: row)
    monkeypatch.setattr(rw, "_claim", lambda i, s, b: row)
    monkeypatch.setattr(rw.db, "execute", lambda sql, params=None: writes.append(sql) or 1)
    monkeypatch.setattr(rw.db, "connect", lambda: (_ for _ in ()).throw(RuntimeError("no db")))
    row["writes"] = writes
    return row


def test_send_is_off_by_default(lead, monkeypatch):
    monkeypatch.delenv("REPLY_SEND_ENABLED")
    with pytest.raises(sales_send.SendOff):
        rw.send(7, "s", "b")


def test_send_uses_the_stored_address_and_the_same_inbox(lead, world):
    assert rw.send(7, "Chairs", "Hello \u2014 there")["ok"]      # a failed CRM copy does not hide a real send
    tool, account, args = world["calls"][-1]
    assert (tool, account, args["recipient_email"]) == ("GMAIL_SEND_EMAIL", "ca_1", "brodyk@venue.example")
    assert "\u2014" not in args["body"]


def test_a_lost_answer_is_never_put_back_for_a_second_send(lead, monkeypatch):
    def broken(*a):
        raise rw.SendUnknown("timeout")
    monkeypatch.setattr(rw, "call", broken)
    with pytest.raises(sales_send.SendError) as err:
        rw.send(7, "s", "b")
    assert err.value.code == "unknown" and "'unknown'" in lead["writes"][-1]


def test_a_gate_code_is_refused(lead):
    with pytest.raises(sales_send.SendError) as err:
        rw.send(7, "s", "the gate code is 4417")
    assert err.value.code == "secret"


# ── the web side ──

def _signed(body: bytes, secret="s3", stamp=None):
    import time
    stamp = str(stamp or int(time.time()))
    sig = base64.b64encode(hmac.new(secret.encode(), f"id1.{stamp}.".encode() + body, hashlib.sha256).digest()).decode()
    return {"webhook-id": "id1", "webhook-timestamp": stamp, "webhook-signature": f"v1,{sig}"}


def test_hook_needs_a_good_fresh_signature(monkeypatch):
    seen = []
    monkeypatch.setattr(reply_routes.reply_watcher, "sweep_account", seen.append)
    body = json.dumps({"metadata": {"connected_account_id": "ca_1"}}).encode()
    client = TestClient(app)
    monkeypatch.delenv("COMPOSIO_WEBHOOK_SECRET", raising=False)
    assert client.post("/hooks/composio", content=body, headers=_signed(body)).status_code == 404
    monkeypatch.setenv("COMPOSIO_WEBHOOK_SECRET", "s3")
    assert client.post("/hooks/composio", content=body).status_code == 401
    assert client.post("/hooks/composio", content=body, headers=_signed(body, "other")).status_code == 401
    assert client.post("/hooks/composio", content=body, headers=_signed(body, stamp=1000)).status_code == 401
    assert client.post("/hooks/composio", content=body + b" ", headers=_signed(body)).status_code == 401
    assert seen == []
    assert client.post("/hooks/composio", content=body, headers=_signed(body)).status_code == 204
    assert seen == ["ca_1"]


def test_hook_for_an_unknown_mailbox_reads_nothing(world):
    rw.sweep_account("ca_stranger")
    assert world["calls"] == []


def test_the_page_escapes_the_strangers_text(monkeypatch):
    monkeypatch.setattr(rw, "get", lambda i: {"id": 7, "status": "drafted", "inbox": INBOX, "in_thread": False,
        "from_name": "<script>x</script>", "from_email": "a@b.example", "summary": "", "warning": None,
        "reply_text": "</pre><script>alert(1)</script>", "draft_to": "k@b.example", "draft_subject": '"><b>',
        "draft_body": "</textarea><script>", "message_id": "m2"})
    r = TestClient(app).get("/admin/replies/7")
    assert r.status_code == 200 and r.text.count("<script>") == 1 and "k@b.example" in r.text


def test_replies_need_a_login(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw-for-test")
    auth_svc.reset_caches()
    client = TestClient(app)
    assert client.post("/api/replies/7/send", json={}).status_code == 401
    assert client.get("/admin/replies/7", follow_redirects=False).status_code in (303, 401)
