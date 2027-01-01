"""The seller price check: real comps only, no invented profit, no seller details in the search, one ping."""
import json

import pytest

from automation import seller_check as sc


@pytest.fixture(autouse=True)
def _buying_numbers(monkeypatch):
    monkeypatch.setenv("SELLER_CHECK_BUY_SHARE", "0.4")
    monkeypatch.setenv("SELLER_CHECK_HANDLING", "2")


def _rows(prices, kind="banquet", place="Mesa, AZ", **kw):
    return [{"type": kind, "price": p, "place": place, **kw} for p in prices]


def _reply(listings=(), results=(), **kw):
    body = {"is_chair_offer": True, "chair": "Stackable banquet chair", "kind": "banquet",
            "asking_per_chair": None, "listings": list(listings), **kw}
    return {"choices": [{"message": {
        "content": json.dumps(body),
        "executed_tools": [{"type": "browser_search", "search_results": {"results": list(results)}}]}}]}


def _ad(url, price, condition, **kw):
    return {"listing_url": url, "title": "Banquet chair", "condition": condition, "price_per_chair": price,
            "tier": "new" if condition == "new" else "event", **kw}


LEAD = {"id": 7, "kind": "sell", "message": "Stackable banquet chairs, good shape", "quantity_interested": 100}


def test_redact_drops_contact_details_and_keeps_the_chairs():
    out = sc.redact("Gold banquet chairs at 100 N. Main St. Call (555) 010-1234 or a.b@example.com, see https://x.example/a")
    assert "Gold banquet chairs" in out
    for private in ("Main", "010-1234", "example"):
        assert private not in out


def test_the_search_prompt_never_carries_contact_details():
    sent = {}
    sc.web_search("Banquet chairs, call 555-010-1234", 50, post=lambda b: sent.update(b) or _reply())
    prompt = sent["messages"][0]["content"]
    assert "Banquet chairs" in prompt and "010-1234" not in prompt


def test_only_listings_the_search_really_returned_are_kept():
    real, fake = "https://dealer.example/a", "https://www.ebay.com/itm/1234567890"
    got = sc.web_search("x", 100, post=lambda b: _reply(
        [_ad(real, 68, "new"), _ad(fake, 20, "used"), _ad("https://dealer.example/b", 40, "used")],
        [{"url": real, "content": "Now $68.00"}, {"url": "https://dealer.example/b", "content": "$55 each"}]))
    assert [(c["url"], c["price"]) for c in got["listings"]] == [(real, 68.0)]


def test_market_uses_the_sellers_state_only_with_enough_ads():
    rows = _rows([10] * 8) + _rows([30] * 20, place="Tampa, FL")
    assert (sc.used_market(rows, "banquet", "AZ")["where"], sc.used_market(rows, "banquet", "AZ")["mid"]) == ("AZ", 10)
    assert sc.used_market(rows[1:], "banquet", "AZ")["where"] == "US"


def test_market_ignores_wanted_gone_typos_and_special_chairs():
    bad = _rows([15] * 9, wanted=True) + _rows([15] * 9, gone="2026-12-01") + _rows([0.5, 9000, None] * 4)
    assert sc.used_market(bad, "banquet", None) is None
    assert sc.used_market(_rows([15] * 9, kind="other"), "other", None) is None


def test_profit_with_no_ask_uses_the_buy_share_and_counts_handling():
    p = sc.profit({"low": 10, "mid": 15, "high": 25}, None, 100)
    assert p["pay"] == 6 and not p["pay_is_ask"]
    assert p["lot"] == {"low": 200, "mid": 700, "high": 1700}


def test_profit_uses_the_sellers_ask_and_can_be_a_loss():
    p = sc.profit({"low": 10, "mid": 15, "high": 25}, 20, 100)
    assert p["pay_is_ask"] and p["lot"]["mid"] == -700


@pytest.mark.parametrize("value, text, qty, want", [
    (8, "want $8 each", 100, 8), (8, "want $800 for all", 100, 8), (8, "good shape", 100, None), (None, "x", 1, None)])
def test_an_ask_must_be_in_the_sellers_words(value, text, qty, want):
    assert sc.stated_price(value, text, qty) == want


def test_no_comps_means_no_resale_and_no_profit():
    c = sc.check(LEAD, rows=[], post=lambda b: _reply(kind="other"))
    assert c["resale"] is None and c["profit"] is None
    assert "Check by hand" in sc.alert_text(LEAD, c)


def test_a_failed_search_keeps_the_market_numbers():
    def boom(_):
        raise RuntimeError("429")
    c = sc.check(LEAD, rows=_rows([10, 15, 15, 20, 25]), post=boom)
    assert c["web"] == "failed" and c["kind"] == "banquet" and c["resale"]["mid"] == 15
    assert "web search failed" in sc.alert_text(LEAD, c)


def test_used_web_ads_stand_in_when_the_sweep_has_no_peer():
    url = "https://dealer.example/vip"
    c = sc.check(LEAD, rows=[], post=lambda b: _reply(
        [_ad(url, 75, "used")], [{"url": url, "content": "$75 each"}], kind="other"))
    assert c["resale"]["thin"] and c["resale"]["mid"] == 75 and "1 used ad, web) ⚠ weak" in sc.alert_text(LEAD, c)


def test_alert_text_reads_in_five_lines():
    url = "https://dealer.example/n"
    c = sc.check(LEAD, rows=_rows([10, 15, 15, 20, 25]), post=lambda b: _reply(
        [_ad(url, 68, "new")], [{"url": url, "content": "$68"}]))
    lines = sc.alert_text(LEAD, c).splitlines()
    assert len(lines) == 5
    assert lines[2] == "Listed: New $68 · Refurb none found · Used none found"
    assert "~$15" in lines[3] and "profit ~$700 ($700 to $1,200), before truck + storage" in lines[4]


def test_the_sellers_own_word_for_the_chair_wins():
    c = sc.check(LEAD, rows=_rows([15] * 9) + _rows([40] * 9, kind="stack"), post=lambda b: _reply(kind="stack"))
    assert c["kind"] == "banquet" and c["resale"]["mid"] == 15


@pytest.fixture
def wired(monkeypatch):
    from automation import telegram_alerts
    out = {"sent": [], "saved": []}
    monkeypatch.setattr(sc.competitors, "latest", lambda: {"payload": {"rows": _rows([15] * 9)}})
    monkeypatch.setattr(sc, "save", lambda i, r: out["saved"].append((i, r)) or True)
    monkeypatch.setattr(telegram_alerts, "send_message_sync", lambda t, topic=None: out["sent"].append((t, topic)))
    return out


def test_run_saves_and_sends_one_leads_ping(wired, monkeypatch):
    monkeypatch.setattr(sc.pa, "_post", lambda b: _reply())
    sc.run(LEAD)
    assert [i for i, _ in wired["saved"]] == [7]
    assert len(wired["sent"]) == 1 and wired["sent"][0][1] == "leads"


def test_a_service_pitch_is_marked_and_sends_nothing(wired, monkeypatch):
    monkeypatch.setattr(sc.pa, "_post", lambda b: _reply(is_chair_offer=False))
    assert sc.run(LEAD)["offer"] is False
    assert wired["saved"] and not wired["sent"]


def test_a_failed_save_still_sends_the_ping(wired, monkeypatch):
    monkeypatch.setattr(sc.pa, "_post", lambda b: _reply())
    monkeypatch.setattr(sc, "save", lambda i, r: 1 / 0)
    sc.run(LEAD)
    assert len(wired["sent"]) == 1


def test_start_takes_sell_leads_only_and_stops_at_the_daily_cap(monkeypatch):
    queued = []
    monkeypatch.setattr(sc._POOL, "submit", lambda fn, row: queued.append(row["id"]))
    monkeypatch.setattr(sc, "_day", ["", 0])
    assert sc.start(LEAD) is False, "off by default in tests"
    monkeypatch.setenv("SELLER_CHECK_ENABLED", "1")
    monkeypatch.setenv("SELLER_CHECK_PER_DAY", "2")
    assert not sc.start({**LEAD, "kind": "buy"})
    assert not sc.start({**LEAD, "message": "[LIQUIDATORS PAGE] hello"})
    assert not sc.start({**LEAD, "message": None})
    assert [sc.start(LEAD) for _ in range(3)] == [True, True, False]
    assert queued == [7, 7]


def test_save_does_nothing_before_the_migration(monkeypatch):
    monkeypatch.setattr(sc, "_column_ready", False)
    monkeypatch.setattr(sc.db, "fetch_one", lambda *a: None)
    monkeypatch.setattr(sc.db, "execute", lambda *a: pytest.fail("must not write"))
    assert sc.save(7, {}) is False


def test_contact_starts_the_check_for_a_sell_lead(monkeypatch):
    from fastapi.testclient import TestClient
    from automation import inventory
    import sys
    import automation.web.app  # noqa: F401 - the package exports the FastAPI object under the same name
    web = sys.modules["automation.web.app"]
    started = []
    monkeypatch.setattr(web.seller_check, "start", lambda row: started.append(row["id"]))
    monkeypatch.setattr(inventory, "create_inquiry", lambda **k: {"id": 9, "kind": k["kind"], "created_at": "x"})
    async def quiet(row):
        return None
    monkeypatch.setattr(web, "_notify_new_inquiry", quiet)
    c = TestClient(web.app)
    body = {"name": "A", "email": "a@example.com", "zip_code": "85054", "message": "chairs"}
    r = c.post("/contact", json={**body, "kind": "sell"})
    assert c.post("/contact", json={**body, "kind": "buy"}).status_code == r.status_code == 200
    assert started == [9]
    assert "price_check" not in r.json()
