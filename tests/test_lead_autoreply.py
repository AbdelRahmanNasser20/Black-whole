"""Cloud first reply to a site buyer (buy inquiry or storefront freight quote)."""
import datetime as dt

import pytest

from automation import lead_autoreply as la

NOW = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.timezone.utc)
SINCE = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)

NEAR = {"mode": "near", "cards": [{
    "lot_id": "L1", "title": "Crimson Patterned Banquet Chairs", "quantity": 250, "unit": "chairs",
    "price": "$25", "place": "Stanton, CA", "distance_mi": 80, "url": "/listings/crimson-stanton-ca",
    "address": "1 Secret St", "ship_only": False, "owned": True}]}


def freight_lead(**kw):
    base = {"id": "f23", "source": "freight", "email": "buyer@example.com", "phone": "(951) 203-3185",
            "zip_code": "92307", "quantity_interested": 250, "lot_id": "L9",
            "lot_title": "Aluminum Oval-Back Banquet Chairs", "name": None, "status": "new",
            "created_at": NOW - dt.timedelta(hours=1), "emailed": False}
    base.update(kw)
    return base


def test_email_names_nearest_lot_with_price_and_link():
    subject, body = la.buy_email(freight_lead(), NEAR, NOW, base_url="https://black-whole.com")
    assert "250 chairs" in subject
    assert "Stanton, CA" in body and "about 80 miles" in body and "$25 a chair" in body
    assert "https://black-whole.com/listings/crimson-stanton-ca" in body


def test_email_never_carries_address_or_freight_number():
    _, body = la.buy_email(freight_lead(), NEAR, NOW, base_url="https://black-whole.com")
    assert "Secret St" not in body
    assert "1,150" not in body and "2,021" not in body


def test_no_lot_paragraph_when_nothing_in_stock():
    _, body = la.buy_email(freight_lead(), {"mode": "none", "cards": []}, NOW, base_url="https://x")
    assert "miles" not in body and "a chair" not in body
    assert "What is your time frame?" in body


def test_ship_only_lot_does_not_invite_a_viewing():
    offer = {"mode": "near", "cards": [dict(NEAR["cards"][0], ship_only=True, owned=False)]}
    _, body = la.buy_email(freight_lead(), offer, NOW, base_url="https://x")
    assert "see them" not in body and "Pickup or delivery?" not in body


class FakeDB:
    def __init__(self, leads, last_contact=None):
        self.leads, self.last_contact = leads, last_contact
        self.locks, self.writes = set(), []

    def candidates(self):
        return self.leads

    def last_seller_ts(self, key):
        return self.last_contact

    def take_lock(self, lock, key, body, now):
        if lock in self.locks:
            return False
        self.locks.add(lock)
        return True

    def fail_lock(self, lock, error):
        self.failed = getattr(self, "failed", []) + [lock]

    def mark_contacted(self, q, key, now):
        self.writes.append(q["id"])


@pytest.fixture
def wired(monkeypatch):
    sent, pings = [], []
    monkeypatch.setattr(la, "send_email", lambda to, s, b: sent.append((to, s, b)))
    monkeypatch.setattr(la, "notify", pings.append)
    monkeypatch.setattr(la, "offer_for", lambda z: NEAR)
    return sent, pings


def test_pass_sends_once_and_lock_stops_a_second_send(wired):
    sent, _ = wired
    db = FakeDB([freight_lead()])
    assert la.run_pass(db, now=NOW, since=SINCE)["emailed"] == 1
    db.leads = [freight_lead()]
    la.run_pass(db, now=NOW, since=SINCE)
    assert len(sent) == 1 and sent[0][0] == "buyer@example.com"


def test_pass_skips_customer_contacted_in_last_14_days(wired):
    sent, _ = wired
    db = FakeDB([freight_lead()], last_contact=NOW - dt.timedelta(days=3))
    assert la.run_pass(db, now=NOW, since=SINCE)["held"] == 1
    assert sent == []


def test_pass_skips_leads_before_since_and_already_emailed(wired):
    sent, _ = wired
    old = freight_lead(created_at=SINCE - dt.timedelta(days=1))
    done = freight_lead(id="f24", emailed=True)
    la.run_pass(FakeDB([old, done]), now=NOW, since=SINCE)
    assert sent == []


def test_failed_send_keeps_the_lock_pings_once_and_is_not_retried(wired, monkeypatch):
    _, pings = wired
    calls = []
    def boom(*a):
        calls.append(a)
        raise OSError("smtp down")
    monkeypatch.setattr(la, "send_email", boom)
    db = FakeDB([freight_lead()])
    assert la.run_pass(db, now=NOW, since=SINCE)["failed"] == 1
    assert db.failed == ["inquiry-email:f23"] and "inquiry-email:f23" in db.locks
    la.run_pass(db, now=NOW, since=SINCE)
    assert len(calls) == 1 and len(pings) == 1


def test_one_bad_lead_does_not_stop_the_email_pass(wired):
    sent, _ = wired
    class Boom(FakeDB):
        def take_lock(self, lock, key, body, now):
            if lock.endswith(":f1"):
                raise RuntimeError("foreign key")
            return super().take_lock(lock, key, body, now)
    rep = la.run_pass(Boom([freight_lead(id="f1"), freight_lead()]), now=NOW, since=SINCE)
    assert rep["failed"] == 1 and rep["emailed"] == 1 and len(sent) == 1


def test_thread_key_is_the_funnel_key_and_strict_on_phone():
    from automation import lead_funnel
    assert la.thread_key is lead_funnel.thread_key
    assert la.thread_key({"phone": "480-555-1234 x12", "email": "A@b.com"}) == "mailto:a@b.com"


def test_disabled_without_smtp_or_since(monkeypatch):
    monkeypatch.delenv("SMTP_PASS", raising=False)
    monkeypatch.setenv("LEAD_AUTOREPLY_SINCE", "2026-12-01T00:00:00+00:00")
    assert la.config() is None
    monkeypatch.setenv("SMTP_PASS", "x")
    monkeypatch.delenv("LEAD_AUTOREPLY_SINCE", raising=False)
    assert la.config() is None
    monkeypatch.setenv("LEAD_AUTOREPLY_SINCE", "2026-12-01T00:00:00+00:00")
    assert la.config() == SINCE
    monkeypatch.setenv("LEAD_AUTOREPLY_ENABLED", "0")
    assert la.config() is None
