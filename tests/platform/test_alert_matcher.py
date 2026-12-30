"""Alert matcher run_pass against an in-memory fake that emulates the SQL semantics."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from automation import db, platform_alerts, platform_email
from tests.web.test_search_terms import pg_re

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
UID = "11111111-1111-1111-1111-111111111111"


class FakeDB:
    def __init__(self):
        self.alerts, self.lots, self.sends, self.fired = [], [], [], {}

    def add_alert(self, id=1, user_id=UID, keyword="chair", state=None, source=None, max_price=None):
        self.alerts.append({"id": id, "user_id": user_id, "keyword": keyword, "state_filter": state,
                            "source_filter": source, "max_price": max_price,
                            "created_at": NOW - timedelta(days=5), "email": f"{user_id[:2]}@x.test"})

    def add_lot(self, n, title="Banquet chairs", state="GA", bid=50.0, ends=1, seen=1, site="govdeals"):
        self.lots.append({"site": site, "native_id": str(n), "title": title, "state": state,
                          "current_bid": bid, "end_utc": NOW + timedelta(days=ends),
                          "first_seen_at": NOW - timedelta(hours=seen), "asset_id": n, "account_id": 9})

    def fetch_all(self, sql, params=None):
        if sql == platform_alerts.ALERTS_SQL:
            return list(self.alerts)
        assert sql == platform_alerts.MATCH_SQL
        created, now, _, pats, nots, st, _, mp, _, src, _, aid, *_policy = params
        assert isinstance(pats, list) and pats           # ~* ALL(...): one regex per term
        rxs, bad = [pg_re(p) for p in pats], [pg_re(p) for p in nots]
        floor = max(created, now - timedelta(days=2))
        done = {(a, s, k) for (a, s, k, *_r) in self.sends}
        return [{"source": l["site"], "lot_key": l["native_id"], **{k: l[k] for k in
                 ("title", "current_bid", "end_utc", "state", "asset_id", "account_id")}}
                for l in self.lots
                if l["first_seen_at"] > floor and l["end_utc"] > now and all(rx.search(l["title"]) for rx in rxs) and not any(rx.search(l["title"]) for rx in bad)
                and (st is None or l["state"] == st) and (mp is None or l["current_bid"] <= mp)
                and (src is None or l["site"] == src) and (aid, l["site"], l["native_id"]) not in done]

    def fetch_one(self, sql, params=None):
        assert sql == platform_alerts.SENDS_TODAY_SQL
        uid, start = params
        mine = {a["id"] for a in self.alerts if a["user_id"] == uid}
        return {"n": len({(a, t) for (a, _s, _k, _e, t) in self.sends if a in mine and t >= start})}

    def execute(self, sql, params=None):
        if sql == platform_alerts.INSERT_SEND_SQL:
            a, s, k, e, t = params
            if any(x[:3] == (a, s, k) for x in self.sends):
                return 0
            self.sends.append((a, s, k, e, t)); return 1
        assert sql == platform_alerts.FIRED_SQL
        self.fired[params[1]] = params[0]; return 1


@pytest.fixture
def env(monkeypatch):
    f = FakeDB()
    for n in ("fetch_all", "fetch_one", "execute"):
        monkeypatch.setattr(db, n, getattr(f, n))
    mails = []
    ok = {"v": True}

    def send(to, alert, lots, unsub):
        mails.append((to, alert, lots, unsub)); return ok["v"]
    monkeypatch.setattr(platform_email, "send_alert_email", send)
    from automation.web import deals_sources
    monkeypatch.setattr(deals_sources, "lots", lambda status="active", **k: [])   # deal_lots half only here
    monkeypatch.setenv("PLATFORM_BASE_URL", "https://p.test")
    monkeypatch.delenv("PLATFORM_ALERTS_DAILY_CAP", raising=False)
    monkeypatch.setenv("RESEND_API_KEY", "k")
    f.mails, f.ok = mails, ok
    return f


def test_sql_text_key_clauses():
    m = platform_alerts.MATCH_SQL
    assert "title ~* ALL(%s::text[])" in m and "NOT (deal_lots.title ~* ANY(%s::text[]))" in m
    assert "ILIKE" not in m and "NOT EXISTS" in m and "platform_alert_sends" in m
    assert "interval '2 days'" in m and "end_utc >" in m and "first_seen_at" in m


def test_keyword_match_sends_once(env):
    env.add_alert(); env.add_lot(1); env.add_lot(2, title="Folding CHAIR set"); env.add_lot(3, title="Table")
    r = platform_alerts.run_pass(NOW)
    assert r == {"matched": 2, "emailed": 1, "skipped_dup": 0, "users": 1, "failed": 0}
    to, alert, lots, unsub = env.mails[0]
    assert len(lots) == 2 and lots[0]["url"].startswith("https://www.govdeals.com/en/asset/")
    assert unsub.startswith("https://p.test/platform/unsubscribe?token=")
    assert env.fired[1] == NOW


def test_rerun_no_duplicate(env):
    env.add_alert(); env.add_lot(1)
    platform_alerts.run_pass(NOW)
    r = platform_alerts.run_pass(NOW + timedelta(minutes=15))
    assert r["emailed"] == 0 and r["matched"] == 0 and len(env.mails) == 1


def test_like_wildcards_in_keyword_are_never_wildcards(env):
    # Punctuation is not part of a word ("100%" watches "100"); it must never widen the match.
    env.add_alert(keyword="100%"); env.add_alert(id=2, keyword="a_b"); env.add_alert(id=3, keyword="%_")
    env.add_lot(1, title="Lot 100% cotton"); env.add_lot(2, title="Lot 50 units"); env.add_lot(3, title="aXb")
    platform_alerts.run_pass(NOW)
    assert {(s[0], s[2]) for s in env.sends} == {(1, "1")}


def test_keyword_starts_a_word_and_a_minus_word_excludes(env):
    env.add_alert(keyword="chairs -cover")
    env.add_lot(1, title="Lot of 50 stack chairs"); env.add_lot(2, title="Folding Wheelchair Ramp")
    env.add_lot(3, title="100-Pc Chair Covers")
    platform_alerts.run_pass(NOW)
    assert {s[2] for s in env.sends} == {"1"}


def test_a_keyword_of_only_minus_words_never_matches_everything(env):
    env.add_alert(keyword="-cover"); env.add_lot(1); env.add_lot(2, title="Table")
    assert platform_alerts.run_pass(NOW)["matched"] == 0 and env.sends == []


def test_keyword_words_match_in_any_order_plural_or_singular(env):
    env.add_alert(keyword="stack chairs")
    env.add_lot(1, title="100 Stacking Chairs"); env.add_lot(2, title="Chair, stack, vinyl")
    env.add_lot(3, title="Stack of tables"); env.add_lot(4, title="Banquet chairs")
    platform_alerts.run_pass(NOW)
    assert sorted(s[2] for s in env.sends) == ["1", "2"]


def test_state_and_price_filters(env):
    env.add_alert(state="GA", max_price=100, source="govdeals")
    env.add_lot(1); env.add_lot(2, state="TX"); env.add_lot(3, bid=150); env.add_lot(4, site="txauction")
    platform_alerts.run_pass(NOW)
    assert [s[2] for s in env.sends] == ["1"]


def test_daily_cap(env, monkeypatch):
    monkeypatch.setenv("PLATFORM_ALERTS_DAILY_CAP", "1")
    env.add_alert(id=1); env.add_alert(id=2, keyword="banquet"); env.add_lot(1)
    r = platform_alerts.run_pass(NOW)
    assert r["emailed"] == 1 and r["skipped_dup"] == 1 and len(env.mails) == 1
    assert not [s for s in env.sends if s[0] == 2]
    # next UTC day the capped lot goes out
    r2 = platform_alerts.run_pass(NOW + timedelta(hours=13))
    assert r2["emailed"] == 1


def test_closed_lots_ignored(env):
    env.add_alert(); env.add_lot(1, ends=-1); env.add_lot(2, seen=24 * 4)
    r = platform_alerts.run_pass(NOW)
    assert r["matched"] == 0 and not env.mails


def test_email_failure_still_records_send(env):
    env.add_alert(); env.add_lot(1); env.ok["v"] = False
    r = platform_alerts.run_pass(NOW)
    assert r["emailed"] == 0 and r["failed"] == 1 and len(env.sends) == 1
    env.ok["v"] = True
    assert platform_alerts.run_pass(NOW + timedelta(minutes=15))["matched"] == 0


def test_one_alert_raising_does_not_starve_others(env, monkeypatch):
    env.add_alert(id=1, user_id=UID); env.add_alert(id=2, user_id="22" + UID[2:]); env.add_lot(1)
    real = platform_email.make_unsub_token

    def tok(uid):
        if uid == UID:
            raise RuntimeError("no secret")
        return real(uid)
    monkeypatch.setattr(platform_email, "make_unsub_token", tok)
    monkeypatch.setattr(platform_email, "_ser", lambda: __import__("itsdangerous").URLSafeTimedSerializer("k"))
    r = platform_alerts.run_pass(NOW)
    assert r["emailed"] == 1 and not [s for s in env.sends if s[0] == 1]
    assert [s[0] for s in env.sends] == [2]


def test_match_sql_applies_the_public_exclusion_policy():
    # An alert email is a public surface: seating lots and the operator's tracked /
    # favorited / listed lots must never reach it (same policy as public /deals).
    from automation.web import public_deals
    where, args = public_deals.exclusion_where()
    assert where in platform_alerts.MATCH_SQL
    assert " d." not in platform_alerts.MATCH_SQL and "(d." not in platform_alerts.MATCH_SQL
    assert platform_alerts.MATCH_SQL.count("%s") == 12 + len(args)


def test_match_args_end_with_the_policy_args(env, monkeypatch):
    from automation.web import public_deals
    seen = []
    real = db.fetch_all

    def spy(sql, params=None):
        if sql == platform_alerts.MATCH_SQL:
            seen.append(params)
        return real(sql, params)
    monkeypatch.setattr(db, "fetch_all", spy)
    env.add_alert(); env.add_lot(1)
    platform_alerts.run_pass(NOW)
    assert list(seen[0][12:]) == public_deals.exclusion_where()[1]


def test_no_resend_key_records_nothing(env, monkeypatch):
    # Rows go in before the send. Without a key nothing can be sent, so a pass must
    # not mark lots as sent (they would never be emailed once the key is set).
    monkeypatch.delenv("RESEND_API_KEY")
    env.add_alert(); env.add_lot(1)
    rep = platform_alerts.run_pass(NOW)
    assert env.sends == [] and env.mails == [] and env.fired == {}
    assert rep["emailed"] == 0
