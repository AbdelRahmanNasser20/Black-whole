"""The one automatic Quo text: dark by default, consent, hours, caps, lock."""
import datetime as dt

import pytest

from automation import quo_text as qt

NOON_ET = dt.datetime(2026, 12, 3, 17, 0, tzinfo=dt.timezone.utc)     # 12:00 Eastern
SINCE = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
OFFER = {"mode": "near", "cards": [{"title": "Crimson Banquet Chairs", "quantity": 250, "price": "$25",
                                    "place": "Stanton, CA", "distance_mi": 80, "url": "/listings/crimson"}]}


def lead(**kw):
    base = {"id": "f23", "source": "freight", "name": None, "phone": "(951) 203-3185", "zip_code": "92307",
            "quantity_interested": 250, "created_at": NOON_ET - dt.timedelta(hours=1)}
    base.update(kw)
    return base


class FakeStore:
    def __init__(self, leads, unsub=False, recent=False, caps=True):
        self.leads, self.unsub, self.recent, self.caps = leads, unsub, recent, caps
        self.locks, self.sends = set(), []

    def candidates(self):
        return [q for q in self.leads if f"inquiry-sms:{q['id']}" not in self.locks]

    def unsubscribed(self, digits):
        return self.unsub

    def contacted_recently(self, key, lead_id):
        return self.recent

    def caps_ok(self, now):
        return self.caps

    def take_lock(self, lock, key, body, now):
        if lock in self.locks:
            return False
        self.locks.add(lock)
        return True

    def fail_lock(self, lock, error):
        self.failed = getattr(self, "failed", []) + [lock]

    def record_send(self, key, body, now):
        self.sends.append(key)


@pytest.fixture
def wired(monkeypatch):
    out, pings = [], []
    monkeypatch.setattr(qt, "send_quo", lambda to, body: out.append((to, body)))
    monkeypatch.setattr(qt.la, "notify", pings.append)
    monkeypatch.setattr(qt.la, "offer_for", lambda z: OFFER)
    monkeypatch.setattr(qt.la, "base_url", lambda: "https://black-whole.com")
    return out, pings


def test_dark_by_default(monkeypatch):
    for k in ("QUO_AUTOTEXT_ENABLED", "QUO_API_KEY", "QUO_AUTOTEXT_SINCE"):
        monkeypatch.delenv(k, raising=False)
    assert qt.config() is None
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.setenv("QUO_AUTOTEXT_SINCE", "2026-12-01T00:00:00+00:00")
    assert qt.config() is None                       # key alone does not turn it on
    monkeypatch.setenv("QUO_AUTOTEXT_ENABLED", "1")
    assert qt.config() == SINCE


def test_body_has_lot_price_link_stop_and_no_dashes():
    body = qt.text_body(lead(), OFFER, base_url="https://black-whole.com")
    assert "250 Crimson Banquet Chairs in Stanton, CA, about 80 miles" in body and "$25 a chair" in body
    assert "https://black-whole.com/listings/crimson" in body and body.endswith("Reply STOP to opt out.")
    assert "—" not in body and "–" not in body and body.count("?") == 1


def test_sends_one_text_per_pass_and_never_twice(wired):
    out, _ = wired
    s = FakeStore([lead(), lead(id="f24", phone="6025550100")])
    assert qt.run_pass(s, now=NOON_ET, since=SINCE)["texted"] == 1
    assert out[0][0] == "+19512033185" and s.sends == ["sms:+19512033185"]
    qt.run_pass(s, now=NOON_ET, since=SINCE)
    qt.run_pass(s, now=NOON_ET, since=SINCE)
    assert [o[0] for o in out] == ["+19512033185", "+16025550100"]


@pytest.mark.parametrize("kw", [{"unsub": True}, {"recent": True}, {"caps": False}])
def test_holds(wired, kw):
    out, _ = wired
    assert qt.run_pass(FakeStore([lead()], **kw), now=NOON_ET, since=SINCE)["held"] == 1
    assert out == []


def test_no_text_outside_hours_or_before_since(wired):
    out, _ = wired
    night = dt.datetime(2026, 12, 3, 6, 0, tzinfo=dt.timezone.utc)   # 1 AM Eastern
    qt.run_pass(FakeStore([lead()]), now=night, since=SINCE)
    qt.run_pass(FakeStore([lead(created_at=SINCE - dt.timedelta(days=1))]), now=NOON_ET, since=SINCE)
    assert out == []


def test_failed_send_keeps_the_lock_and_does_not_block_the_next_lead(wired, monkeypatch):
    _, pings = wired
    tried = []
    def boom(to, body):
        tried.append(to)
        if to == "+19512033185":
            raise OSError("quo timeout")
    monkeypatch.setattr(qt, "send_quo", boom)
    s = FakeStore([lead(), lead(id="f24", phone="6025550100")])
    rep = qt.run_pass(s, now=NOON_ET, since=SINCE)
    assert rep == {"texted": 1, "held": 0, "failed": 1}
    assert s.failed == ["inquiry-sms:f23"] and s.sends == ["sms:+16025550100"]
    qt.run_pass(s, now=NOON_ET, since=SINCE)
    assert tried == ["+19512033185", "+16025550100"]          # the failed one is never tried again
    assert sum("failed" in p for p in pings) == 1


def test_a_foreign_or_mistyped_number_is_never_texted(wired):
    out, _ = wired
    s = FakeStore([lead(phone="+44 7911 123456"), lead(id="f25", phone="480-555-1234 x12")])
    assert qt.run_pass(s, now=NOON_ET, since=SINCE)["texted"] == 0 and out == []


def test_send_log_uses_a_value_the_table_accepts(monkeypatch):
    seen = []
    from automation import db
    monkeypatch.setattr(db, "execute", lambda sql, params=None: seen.append(sql) or 1)
    qt.Store().record_send("sms:+19512033185", "hi", NOON_ET)
    assert "'sms', %s, %s, 'bot'," in seen[0]      # channel_sends.sent_by allows operator / bot / skill only
