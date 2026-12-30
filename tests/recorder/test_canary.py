"""recorder.canary — ok / blocked / broken / stale classification (no network)."""
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import requests

from recorder import canary
from recorder.canary import BLOCKED, BROKEN, OK, STALE, HttpEvent, classify
from recorder.models import Observation
from recorder.sources.base import SourceFetchFailed


def _obs(source="hibid", **kw):
    base = dict(source=source, source_lot_id="123", status="active", raw={"id": 123},
                current_bid=Decimal("5.00"), bid_count=1,
                end_date=datetime(2026, 12, 20, tzinfo=timezone.utc))
    base.update(kw)
    return Observation(**base)


def _ok(url="https://example.test/search"):
    return HttpEvent("GET", url, status=200, body=b"<html></html>")


def test_lots_parsed_is_ok():
    r = classify("hibid", [_obs(), _obs(source_lot_id="124")], None, [_ok()])
    assert (r.state, r.lots) == (OK, 2)


def test_403_fetch_failure_is_blocked_not_broken():
    events = [HttpEvent("GET", "https://example.test/search", status=403)]
    r = classify("mibid", None, SourceFetchFailed("homepage fetch failed"), events)
    assert r.state == BLOCKED
    assert "403" in r.reason


def test_timeout_is_blocked():
    events = [HttpEvent("GET", "https://example.test/", error="ConnectTimeout: timed out")]
    r = classify("public_surplus", None, SourceFetchFailed("search failed"), events)
    assert r.state == BLOCKED


def test_proxy_down_before_any_request_is_blocked():
    r = classify("mibid", None, requests.exceptions.ConnectionError("proxy not listening"), [])
    assert r.state == BLOCKED


def test_fetch_failed_on_a_200_page_is_broken():
    """Page-shape drift: the site answered, the adapter could not read it."""
    r = classify("municibid", None, SourceFetchFailed("no RSC payload found"), [_ok()])
    assert r.state == BROKEN


def test_parser_crash_is_broken():
    r = classify("gsa", None, KeyError("auctionEndDate"), [_ok()])
    assert r.state == BROKEN
    assert "KeyError" in r.reason


def test_moved_url_404_is_broken():
    events = [HttpEvent("GET", "https://example.test/old-search", status=404)]
    r = classify("ibid_il", None, SourceFetchFailed("browse fetch failed"), events)
    assert r.state == BROKEN


def test_zero_lots_from_a_high_volume_source_is_broken():
    r = classify("hibid", [], None, [_ok()])
    assert r.state == BROKEN


def test_zero_lots_is_ok_for_a_source_that_is_often_empty():
    r = classify("mibid", [], None, [_ok()])
    assert r.state == OK


def test_malformed_lots_are_broken():
    bad = [_obs(source_lot_id=""), _obs(end_date=datetime(2026, 12, 20)), _obs(raw={})]
    r = classify("hibid", bad, None, [_ok()])
    assert r.state == BROKEN
    assert len(r.problems) == 3


def test_end_date_missing_on_every_active_lot_is_broken():
    lots = [_obs(source_lot_id=str(i), end_date=None) for i in range(5)]
    r = classify("hibid", lots, None, [_ok()])
    assert r.state == BROKEN
    assert "end_date missing" in r.reason


def test_redact_url_hides_api_keys():
    url = "https://api.gsa.gov/auctions?api_key=SECRET123&format=JSON"
    assert canary.redact_url(url) == "https://api.gsa.gov/auctions?api_key=REDACTED&format=JSON"


def test_run_source_and_evidence(tmp_path):
    class Drifted:
        SOURCE = "municibid"

        def discover(self):
            raise SourceFetchFailed("no RSC payload found")

    result, events = canary.run_source("municibid", Drifted())
    assert result.state == BROKEN
    events = [HttpEvent("GET", "https://example.test/browse", status=200, body=b"<html>new</html>")]
    canary.write_evidence(tmp_path, result, events)
    assert (tmp_path / "municibid" / "000_200.body").read_bytes() == b"<html>new</html>"
    assert (tmp_path / "municibid" / "index.json").exists()


# ── deals/ adapters ──────────────────────────────────────────────────────────
FEED = json.loads((Path(__file__).parent / "fixtures" / "canary" / "sites_feed.json").read_text())


class _Wire(requests.adapters.BaseAdapter):
    """Answers every request from a script — no network."""

    def __init__(self, script):
        super().__init__()
        self.script = list(script)

    def send(self, request, **kw):
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        resp = requests.Response()
        resp.status_code, resp._content, resp.url, resp.request = step, b"<html>page</html>", request.url, request
        return resp

    def close(self):
        pass


class _FakeDeals:
    """A deals adapter: one request per page, then whatever `after` does."""
    site = "kbid"

    def __init__(self, script=(200,), lots=(), error=None, pages=1, skip=None):
        self.http = requests.Session()
        self.http.mount("https://", _Wire(script))
        self.lots, self.error, self.pages, self.skip = list(lots), error, pages, skip
        self.yielded, self.kw = 0, None

    def discover(self, **kw):
        self.kw = kw
        for page in range(self.pages):
            r = self.http.get(f"https://site.test/list?page={page}&api_key=SECRET")
            if r.status_code in (403, 429):
                raise RuntimeError(f"kbid: HTTP {r.status_code} — stopping, not bypassing")
            if self.skip:
                print(f"[discover] skipping bad kbid lot 7: {self.skip}", file=sys.stderr)
            if self.error:
                raise self.error
            for lot in self.lots:
                self.yielded += 1
                yield lot


@pytest.fixture
def lots(make_deal_lot):
    return [make_deal_lot(native_id=f"9/{i}") for i in range(40)]


@pytest.fixture
def make_deal_lot():
    from deals.models import Lot

    def _make(**over):
        kw = dict(asset_id=1, account_id=-12, auction_id=2, title="Stack chairs", description="",
                  native_category_id="", native_category_name="", canonical_category="",
                  end_utc=datetime(2026, 12, 31, 13, tzinfo=timezone.utc),
                  bid_count=0, opening_bid=10.0, current_bid=10.0, currency_code="USD",
                  high_bidder=0, has_reserve=False, reserve_not_met=False, reserve_price=None,
                  is_free=False, seller="", city="Anoka", state="MN", zip="",
                  lat=None, lng=None, hero_image_url="", status="STA", is_sold=False,
                  raw={"a": 1}, site="kbid", native_id="9/1")
        kw.update(over)
        return Lot(**kw)
    return _make


def _deals(adapter, **kw):
    result, _events = canary.run_deals_site("deals-kbid", "kbid", adapter, {"max_pages": 1}, **kw)
    return result


def test_deals_sites_come_from_the_registry(monkeypatch):
    from deals import sites as deal_sites
    found = canary.deals_sites(("govdeals", "allsurplus", "public_surplus"))
    assert found["deals-kbid"] == "kbid" and found["deals-txauction"] == "txauction"
    assert set(found.values()) == set(deal_sites.enabled_sites()) - {"govdeals"}
    spec = deal_sites.SITES["publicsurplus"]
    monkeypatch.setitem(deal_sites.SITES, "publicsurplus", type(spec)(**{**spec.__dict__, "enabled": True}))
    # a newly enabled site is covered with no canary edit, and never collides with `public_surplus`
    assert canary.deals_sites(("govdeals", "public_surplus"))["deals-publicsurplus"] == "publicsurplus"


def test_deals_kwargs_are_the_daily_budget_with_one_list_page():
    assert canary.deals_kwargs("macbid") == {"max_pages": 1, "max_auctions": 5, "max_lots": 40}
    assert canary.deals_kwargs("auctionsinternational") == {"max_pages": 1}
    assert canary.deals_kwargs("txauction") == {"max_pages": 1, "max_auctions": 3, "max_lot_pages": 2}


def test_deals_check_stops_after_a_handful_of_lots(lots):
    adapter = _FakeDeals(lots=lots, pages=5)
    r = _deals(adapter)
    assert (r.state, r.lots) == (OK, canary.DEALS_LOTS)
    assert adapter.yielded == canary.DEALS_LOTS       # the iterator was not drained
    assert adapter.kw == {"max_pages": 1} and len(r.http) == 1


def test_deals_garbled_price_is_broken():
    r = _deals(_FakeDeals(error=ValueError("kbid 9/1: garbled Current Bid '$1,2x'")))
    assert r.state == BROKEN and "garbled" in r.reason


def test_deals_stop_on_403_is_blocked():
    r = _deals(_FakeDeals(script=(403,)))
    assert r.state == BLOCKED and "403" in r.reason


def test_deals_timeout_is_blocked():
    r = _deals(_FakeDeals(script=(requests.exceptions.ConnectTimeout("timed out"),)))
    assert r.state == BLOCKED


def test_deals_adapter_stop_exception_is_blocked_even_on_a_200():
    r = _deals(_FakeDeals(error=RuntimeError("equipbid: challenge page at https://x — stopping, not bypassing")))
    assert r.state == BLOCKED and "challenge" in r.reason


def test_deals_every_lot_skipped_is_broken_and_says_why():
    r = _deals(_FakeDeals(skip="kbid 9/7: garbled Current Bid"))
    assert r.state == BROKEN and r.lots == 0
    assert "garbled Current Bid" in r.reason


def test_deals_malformed_lot_is_broken(make_deal_lot):
    r = _deals(_FakeDeals(lots=[make_deal_lot(end_utc=datetime(2026, 12, 31, 13))]))
    assert r.state == BROKEN and "naive end_utc" in r.reason
    r = _deals(_FakeDeals(lots=[make_deal_lot(site="macbid")]))
    assert r.state == BROKEN and r.problems


def test_deals_request_budget_stops_an_unbounded_adapter(make_deal_lot):
    adapter = _FakeDeals(pages=500)
    r = _deals(adapter, max_requests=4)
    assert len(r.http) == 4 and r.state == BROKEN and "request budget" in r.reason
    # lots read before the budget ran out are still judged
    r = _deals(_FakeDeals(lots=[make_deal_lot()], pages=500, script=(200,)), max_requests=2)
    assert r.state == BROKEN and "native_id" in r.reason          # the same lot twice
    one_per_page = _FakeDeals(pages=500)
    one_per_page.discover = lambda **kw: (make_deal_lot(native_id=f"9/{i}")
                                          for i in range(500) if one_per_page.http.get("https://site.test/p"))
    r = _deals(one_per_page, max_requests=3)
    assert (r.state, r.lots) == (OK, 3)


def test_deals_evidence_has_no_secret_in_it(tmp_path):
    result, events = canary.run_deals_site("deals-kbid", "kbid", _FakeDeals(), {"max_pages": 1})
    canary.write_evidence(tmp_path, result, events)
    index = (tmp_path / "deals-kbid" / "index.json").read_text()
    assert "SECRET" not in index and "api_key=REDACTED" in index


# ── our own runs: the public site status feed ────────────────────────────────
def _entry(state=OK, reason="12 lots"):
    return {"state": state, "reason": reason, "lots": 12, "problems": [], "requests": 1}


def _feed_get(payload=None, status=200, error=None, text=None):
    def get(url, **kw):
        get.url = url
        if error:
            raise error
        resp = requests.Response()
        resp.status_code = status
        resp._content = (text if text is not None else json.dumps(payload)).encode()
        return resp
    return get


KEYS = {"govdeals": "govdeals", "public_surplus": "public_surplus", "mibid": "mibid",
        "kbid": "deals-kbid", "macbid": "deals-macbid"}


def test_feed_url_comes_from_the_base_url():
    get = _feed_get(FEED)
    assert canary.read_site_status("https://staging.test/", get=get) == FEED
    assert get.url == "https://staging.test/platform/api/sites"


def test_paused_site_is_stale_and_live_and_planned_are_left_alone():
    sources = {"govdeals": _entry(), "public_surplus": _entry(), "deals-kbid": _entry(), "deals-macbid": _entry()}
    canary.apply_staleness(sources, FEED, KEYS.get)
    assert sources["govdeals"]["state"] == OK and sources["deals-macbid"]["state"] == OK
    assert sources["public_surplus"]["state"] == STALE
    assert "2026-12-17" in sources["public_surplus"]["reason"]
    assert sources["deals-kbid"]["state"] == STALE                 # feed key `kbid` -> report key
    assert sources["mibid"]["state"] == STALE and "never" in sources["mibid"]["reason"]
    assert "hibid" not in sources and "govplanet" not in sources   # planned


def test_blocked_and_stale_is_one_entry_with_both_facts():
    sources = {"public_surplus": _entry(BLOCKED, "HTTP 403 on https://x")}
    canary.apply_staleness(sources, FEED, KEYS.get)
    assert sources["public_surplus"]["state"] == "blocked+stale"
    assert "HTTP 403" in sources["public_surplus"]["reason"] and "2026-12-17" in sources["public_surplus"]["reason"]


def test_staleness_of_a_source_outside_this_run_is_ignored():
    sources = {"govdeals": _entry()}
    canary.apply_staleness(sources, FEED, KEYS.get, only={"govdeals"})
    assert list(sources) == ["govdeals"]


@pytest.mark.parametrize("get", [
    _feed_get(error=requests.exceptions.ConnectTimeout("timed out")),
    _feed_get({"ok": False, "error": "unavailable"}, status=503),
    _feed_get(text="<html>Just a moment...</html>"),
    _feed_get({"ok": True}),
    _feed_get([]),
    _feed_get([{"key": "govdeals", "status": "sleeping"}]),
    _feed_get([{"name": "no key", "status": "live"}]),
])
def test_feed_down_or_garbage_is_one_named_problem(get):
    with pytest.raises(canary.FeedUnreadable):
        canary.read_site_status("https://surpluslens.test", get=get)
    sources = {"public_surplus": _entry()}
    assert canary.check_status_feed(sources, "https://surpluslens.test", KEYS.get, get=get) is False
    assert sources["public_surplus"]["state"] == OK                # no pile of stale entries
    feed = sources[canary.STATUS_FEED]
    assert feed["state"] == BLOCKED and "could not read the site status feed" in feed["reason"]


def test_feed_read_is_one_ok_row():
    sources = {"public_surplus": _entry()}
    assert canary.check_status_feed(sources, "https://surpluslens.test", KEYS.get, get=_feed_get(FEED)) is True
    assert sources[canary.STATUS_FEED]["state"] == OK
    assert sources["public_surplus"]["state"] == STALE


def test_main_checks_recorder_and_deals_sources_and_the_feed(tmp_path, monkeypatch, lots):
    from recorder import cli

    class Rec:
        def discover(self):
            return [_obs(source="mibid")]

    monkeypatch.setattr(cli, "SOURCE_NAMES", ("mibid",))
    monkeypatch.setattr(cli, "build_registry", lambda: {"mibid": Rec()})
    monkeypatch.setattr(canary, "deals_sites", lambda names: {"deals-kbid": "kbid"})
    monkeypatch.setattr("deals.sites.get_adapter", lambda site: _FakeDeals(lots=lots))
    monkeypatch.setattr(canary.requests, "get", _feed_get(FEED))
    monkeypatch.setenv("CANARY_STATUS_BASE_URL", "https://surpluslens.test")
    assert canary.main(["--out", str(tmp_path)]) == 1
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["feed_ok"] is True
    assert {k: v["state"] for k, v in report["sources"].items()} == {
        "mibid": STALE, "deals-kbid": STALE, canary.STATUS_FEED: OK, "public_surplus": STALE}
    # one source only: both spellings are accepted, the rest of the feed is ignored
    assert canary.main(["--out", str(tmp_path), "--source", "deals-kbid"]) == 1
    report = json.loads((tmp_path / "report.json").read_text())
    assert set(report["sources"]) == {"deals-kbid", canary.STATUS_FEED}


def test_a_small_auction_house_between_sales_is_ok_not_broken():
    """Booker Auction had no open lots from 2026-12-30 to 2027-01-08. The site answered
    200 and listed no lots: that is not a parser to fix. (A page that announces lots and
    yields none raises in the adapter, so shape drift is still `broken`.)"""
    class Empty:
        def discover(self, **kw):
            return iter(())
    for site in canary.DEALS_MAY_BE_EMPTY:
        result, _ = canary.run_deals_site("deals-" + site, site, Empty(), {})
        assert result.state == canary.OK, site
    result, _ = canary.run_deals_site("deals-kbid", "kbid", Empty(), {})
    assert result.state == canary.BROKEN
    assert {"bookerauction", "rollerauction", "jeffmartin"} <= canary.DEALS_MAY_BE_EMPTY
