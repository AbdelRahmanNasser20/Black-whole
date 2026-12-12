"""recorder.canary — ok / blocked / broken classification (no network)."""
from datetime import datetime, timezone
from decimal import Decimal

import requests

from recorder import canary
from recorder.canary import BLOCKED, BROKEN, OK, HttpEvent, classify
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
