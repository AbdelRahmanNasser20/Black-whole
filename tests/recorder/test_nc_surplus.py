"""Offline tests for the NC State Surplus adapter, against pages captured live
2026-12-30 from `recoup.bid.assetworks.com` (see recorder/sources/nc_surplus.py).
No network — polite_get / polite_post are monkeypatched.

Fixtures (`fixtures/nc_surplus/`), fetch URL of each:
- `home.html`            GET  /bid/f?p=2501:4000
- `cards_all.json`       POST /bid/wwv_flow.ajax?p_context=2501:4000:<session>
                         (the Cards region fetch; whole catalog, 365 rows)
- `item_active_nobid_66011.html`, `item_active_bid_66076.html`,
  `item_closed_65000.html`, `item_not_found.html` (id 99999999)
                         GET  /bid/f?p=2501:4001::::4001:AI_STORE,P4001_BPN,P4001_AUCTION_ID:NCS,4000,<id>
Bidder display names, bidder ids and staff contact lines are redacted.
"""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import requests

from recorder.models import Observation
from recorder.sources import nc_surplus
from recorder.sources.base import SourceFetchFailed

FIXTURES = Path(__file__).parent / "fixtures" / "nc_surplus"

ITEMS = {
    "66011": "item_active_nobid_66011.html",
    "66076": "item_active_bid_66076.html",
    "65000": "item_closed_65000.html",
    "99999999": "item_not_found.html",
}


def _text(name: str) -> str:
    return (FIXTURES / name).read_text()


class _Resp:
    def __init__(self, text="", status_code=200, url=nc_surplus.HOME_URL):
        self.text = text
        self.status_code = status_code
        self.url = url


def _get(*, home=None, home_status=200, item_status: dict | None = None, calls=None):
    item_status = item_status or {}

    def fake(url, **kw):
        if calls is not None:
            calls.append(("GET", url, kw))
        if url == nc_surplus.HOME_URL:
            return _Resp(_text("home.html") if home is None else home, home_status)
        lot_id = url.rsplit(",", 1)[-1]
        if lot_id in item_status:
            return _Resp("", item_status[lot_id], url)
        return _Resp(_text(ITEMS[lot_id]), 200, url)
    return fake


def _post(body=None, *, status=200, calls=None):
    def fake(url, **kw):
        if calls is not None:
            calls.append(("POST", url, kw))
        return _Resp(_text("cards_all.json") if body is None else body, status, url)
    return fake


def _patch(monkeypatch, get=None, post=None):
    monkeypatch.setattr(nc_surplus, "polite_get", get or _get())
    monkeypatch.setattr(nc_surplus, "polite_post", post or _post())


def _cards_body(rows: list[list], total: int | None = None) -> str:
    return json.dumps({"fetchedData": {"values": rows, "firstRow": 1,
                                       "totalRows": len(rows) if total is None else total}})


def _fixture_rows() -> list[list]:
    return json.loads("{" + _text("cards_all.json") + "}")["fetchedData"]["values"]


# --- time zone ---------------------------------------------------------

def test_end_date_is_us_eastern_not_utc():
    # winter: EST = UTC-5; summer: EDT = UTC-4 (the site prints wall-clock time)
    assert nc_surplus.parse_site_time("01/11/2027 09:57:00") == datetime(2027, 1, 11, 14, 57, tzinfo=timezone.utc)
    assert nc_surplus.parse_site_time("07/12/2027 09:57:00") == datetime(2027, 7, 12, 13, 57, tzinfo=timezone.utc)
    assert nc_surplus.parse_site_time("") is None
    assert nc_surplus.parse_site_time("soon") is None


# --- discover() --------------------------------------------------------

def test_discover_keeps_furniture_category_and_title_matches(monkeypatch):
    calls: list = []
    _patch(monkeypatch, _get(calls=calls), _post(calls=calls))
    obs = nc_surplus.NCSurplusSource().discover()
    by_id = {o.source_lot_id: o for o in obs}
    assert len(obs) == 31                       # 30 FURNITURE + 1 title match, of 365
    assert "66082" in by_id                     # "Table, Item #28" — category only
    assert "65943" in by_id                     # "Lot of Pedicure Chairs" — BARBER category, title match
    assert "66038" not in by_id                 # mud buggy
    for o in obs:
        assert isinstance(o, Observation)
        assert o.source == "nc_surplus"
        assert o.status == "active"
        assert o.end_date is not None and o.end_date.tzinfo is not None
        assert o.bid_count is None              # the listing publishes no bid count
        assert o.raw["state"] == "NC" and o.raw["currency"] == "USD"
        for key in ("title", "city", "state", "category", "image_url", "url"):
            assert key in o.raw
        json.dumps(o.raw)
    chairs = by_id["66011"]
    assert chairs.current_bid == Decimal("100.00")
    assert chairs.end_date == datetime(2027, 1, 11, 14, 57, tzinfo=timezone.utc)
    assert chairs.raw["url"] == nc_surplus.item_url("66011")
    assert chairs.raw["card"]["END_DATE"] == "01/11/2027 09:57:00"      # untouched source value
    assert by_id["66076"].raw["city"] == "Raleigh"
    # one landing GET, then one form POST carrying the page's own session id
    assert [c[0] for c in calls] == ["GET", "POST"]
    post = calls[1]
    assert post[1] == f"{nc_surplus.AJAX_URL}?p_context=2501:4000:3263367004597"
    assert post[2]["data"]["p_instance"] == "3263367004597"
    assert post[2]["session"] is calls[0][2]["session"]


def test_discover_clean_zero_match_is_empty(monkeypatch):
    rows = [r for r in _fixture_rows() if r[2] == "VEHICLES AND TRAILERS"]
    _patch(monkeypatch, post=_post(_cards_body(rows)))
    assert nc_surplus.NCSurplusSource().discover() == []


def test_discover_walks_pages_until_total(monkeypatch):
    rows = [r for r in _fixture_rows() if r[2] == "FURNITURE"]
    pages = [_cards_body(rows[:20], total=30), _cards_body(rows[20:], total=30)]
    calls: list = []

    def post(url, **kw):
        calls.append(json.loads(kw["data"]["p_json"])["regions"][0]["fetchData"]["firstRow"])
        return _Resp(pages[len(calls) - 1], 200, url)

    _patch(monkeypatch, post=post)
    assert len(nc_surplus.NCSurplusSource().discover()) == 30
    assert calls == [1, 21]


@pytest.mark.parametrize("post", [
    _post(status=503),
    _post('{"error":"Ajax call returned server error ORA-20987"}'),
    _post("<html>Sign In</html>"),
    _post(_cards_body([["1", "x"]])),                 # row shorter than the page's column map
    _post(_cards_body(_fixture_rows()[:5], total=365)),  # catalog never completes
])
def test_discover_raises_on_cards_failure_or_drift(monkeypatch, post):
    _patch(monkeypatch, post=post)
    with pytest.raises(SourceFetchFailed):
        nc_surplus.NCSurplusSource().discover()


@pytest.mark.parametrize("get", [
    _get(home_status=403),
    _get(home="<html><body>maintenance</body></html>"),
])
def test_discover_raises_on_home_failure_or_drift(monkeypatch, get):
    _patch(monkeypatch, get=get)
    with pytest.raises(SourceFetchFailed):
        nc_surplus.NCSurplusSource().discover()


def test_discover_raises_on_transport_error(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("down")
    _patch(monkeypatch, get=boom)
    with pytest.raises(SourceFetchFailed):
        nc_surplus.NCSurplusSource().discover()


# --- poll() ------------------------------------------------------------

def test_poll_reads_live_lot_with_bid(monkeypatch):
    _patch(monkeypatch)
    obs = nc_surplus.NCSurplusSource().poll([{"source_lot_id": "66076", "end_date": None}])
    assert len(obs) == 1
    o = obs[0]
    assert o.status == "active"
    assert o.current_bid == Decimal("2.75")
    assert o.bid_count is None                  # bids exist, the page does not count them
    assert o.end_date == datetime(2027, 1, 11, 18, 12, tzinfo=timezone.utc)
    assert o.raw["title"] == "Credenza, Item #8, Raleigh, NC"
    assert (o.raw["city"], o.raw["state"], o.raw["category"]) == ("RALEIGH", "NC", "FURNITURE")
    assert o.raw["image_url"].startswith("https://s3.amazonaws.com/opsimages.promote.assetworks.com/NC/")
    assert o.raw["item"]["P4001_AUCTION_START_AMT"] == "1"
    json.dumps(o.raw)


def test_poll_live_lot_without_bid_has_no_current_bid(monkeypatch):
    _patch(monkeypatch)
    o = nc_surplus.NCSurplusSource().poll([{"source_lot_id": "66011", "end_date": None}])[0]
    assert o.status == "active"
    assert o.current_bid is None                # opening amount stays in raw, never a bid
    assert o.bid_count == 0
    assert o.raw["item"]["P4001_AUCTION_START_AMT"] == "100"
    assert len(o.raw["item"]["P4001_EXTENDED_DESCRIPTION"]) <= nc_surplus.FIELD_MAX_CHARS


def test_poll_reads_closed_final(monkeypatch):
    _patch(monkeypatch)
    obs = nc_surplus.NCSurplusSource().poll([{"source_lot_id": "65000", "end_date": None}])
    assert [o.status for o in obs] == ["closed"]
    assert obs[0].current_bid == Decimal("1.00")
    assert obs[0].end_date == datetime(2026, 11, 23, 13, 0, tzinfo=timezone.utc)


def test_poll_unknown_lot_past_end_is_gone(monkeypatch):
    _patch(monkeypatch)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    obs = nc_surplus.NCSurplusSource().poll([{"source_lot_id": "99999999", "end_date": past}])
    assert [o.status for o in obs] == ["gone"]
    assert obs[0].raw["recorder_probe"]["result"] == "not_found"


def test_poll_unknown_lot_before_end_emits_nothing(monkeypatch):
    _patch(monkeypatch)
    future = datetime.now(timezone.utc) + timedelta(days=1)
    assert nc_surplus.NCSurplusSource().poll([{"source_lot_id": "99999999", "end_date": future}]) == []


def test_poll_block_or_drift_is_never_gone(monkeypatch):
    past = datetime.now(timezone.utc) - timedelta(days=1)
    lots = [{"source_lot_id": "66076", "end_date": past}]
    _patch(monkeypatch, get=_get(item_status={"66076": 403}))
    assert nc_surplus.NCSurplusSource().poll(lots) == []
    monkeypatch.setitem(ITEMS, "66076", "home.html")      # a 200 that is not a lot page
    _patch(monkeypatch)
    assert nc_surplus.NCSurplusSource().poll(lots) == []


def test_poll_skips_non_numeric_id_and_empty(monkeypatch):
    _patch(monkeypatch)
    assert nc_surplus.NCSurplusSource().poll([]) == []
    assert nc_surplus.NCSurplusSource().poll([{"source_lot_id": "1,2:3", "end_date": None}]) == []


def test_sold_sweep_is_empty():
    assert nc_surplus.NCSurplusSource().sold_sweep() == []


# --- fixes after the 2026-12-30 stress test ----------------------------

def _unredacted(name: str = "item_active_bid_66076.html") -> str:
    """The fixture as the site really serves it: a bidder name and id in place of the redaction."""
    page = _text(name).replace("bidder_redacted", "Jane Q Bidder").replace('value="000000"', 'value="424242"')
    assert "Jane Q Bidder" in page and "424242" in page and "nc@assetworks.com" in page
    return page


def test_poll_stores_no_bidder_and_no_staff_address(monkeypatch):
    monkeypatch.setitem(ITEMS, "66076", "item_active_bid_66076.html")
    monkeypatch.setattr(nc_surplus, "polite_get",
                        lambda url, **kw: _Resp(_unredacted(), 200, url))
    o = nc_surplus.NCSurplusSource().poll([{"source_lot_id": "66076", "end_date": None}])[0]
    blob = json.dumps(o.raw)
    for secret in ("Jane Q Bidder", "424242", "nc@assetworks.com", "666787"):      # 666787 = P4001_CREATOR_ID
        assert secret not in blob, secret
    # an allow-list: a new item the site adds tomorrow is not stored either
    assert set(o.raw["item"]) <= set(nc_surplus.ITEM_KEEP)
    for key in ("P4001_CURRENT_BIDDER", "P4001_CURRENT_BIDDER_ID", "P4001_CREATOR", "P4001_CREATOR_ID"):
        assert key not in nc_surplus.ITEM_KEEP
    # what the code reads is still there, and the bidder still decides "bids exist"
    assert o.raw["item"]["P4001_END_DATE"] == "01/11/2027 13:12:00"
    assert o.current_bid == Decimal("2.75") and o.bid_count is None


def test_poll_stops_at_a_refusal_and_tells_the_breaker(monkeypatch):
    lots = [{"source_lot_id": str(66000 + i), "end_date": None} for i in range(12)]
    for answer in (_Resp("no", 403), _Resp("<html><title>Just a moment...</title></html>", 200)):
        calls: list = []

        def get(url, _answer=answer, _calls=calls, **kw):
            _calls.append(url)
            return _answer
        monkeypatch.setattr(nc_surplus, "polite_get", get)
        src = nc_surplus.NCSurplusSource()
        assert src.poll(lots) == []
        assert len(calls) == 1
        assert src.last_poll_stats == {"attempted": 1, "failed": 1, "aborted": True, "skipped": 11}


def test_poll_one_odd_page_of_the_site_does_not_stop_the_batch(monkeypatch):
    """A page of this APEX app that is neither a lot page nor the not-found page is ONE
    failed lot (PollBudget), not a refusal: the lots after it are still read."""
    monkeypatch.setitem(ITEMS, "66011", "home.html")
    _patch(monkeypatch)
    src = nc_surplus.NCSurplusSource()
    obs = src.poll([{"source_lot_id": "66011", "end_date": None}, {"source_lot_id": "66076", "end_date": None}])
    assert [o.source_lot_id for o in obs] == ["66076"]
    assert src.last_poll_stats == {"attempted": 2, "failed": 1, "aborted": False, "skipped": 0}


def test_discover_skips_one_bad_card_and_fails_when_all_are_bad(monkeypatch, capsys):
    rows = [list(r) for r in _fixture_rows() if r[2] == "FURNITURE"][:6]
    rows[0][0] = None                         # no id
    rows[1][6] = "$5,005.05 (3 bids)"         # a price cell that is not one amount
    rows[2][1] = 12345                        # a number where the title should be
    _patch(monkeypatch, post=_post(_cards_body(rows)))
    obs = nc_surplus.NCSurplusSource().discover()
    assert [o.source_lot_id for o in obs] == [r[0] for r in rows[3:]]
    assert "None" not in [o.source_lot_id for o in obs]
    out = capsys.readouterr().out
    assert "1 of 6 cards skipped (no usable AUCTION_ID)" in out and "2 unreadable (skipped)" in out
    for r in rows:
        r[6] = "1e3"
    _patch(monkeypatch, post=_post(_cards_body(rows)))
    with pytest.raises(SourceFetchFailed, match="shape drift"):
        nc_surplus.NCSurplusSource().discover()


def test_discover_counts_lots_not_rows(monkeypatch):
    rows = [r for r in _fixture_rows() if r[2] == "FURNITURE"]
    # the same lot twice on one page: one observation
    _patch(monkeypatch, post=_post(_cards_body(rows[:5] + rows[:5] + rows[5:], total=len(rows))))
    obs = nc_surplus.NCSurplusSource().discover()
    assert len(obs) == len({o.source_lot_id for o in obs}) == len(rows)
    # the same page for every `firstRow`: stop at the second request
    calls: list = []
    _patch(monkeypatch, post=_post(_cards_body(rows[:10], total=30), calls=calls))
    with pytest.raises(SourceFetchFailed, match="no new lot"):
        nc_surplus.NCSurplusSource().discover()
    assert len(calls) == 2


def test_money_is_one_strict_amount():
    assert nc_surplus._money("$5,005.05") == Decimal("5005.05")
    for text in ("-5", "1e3", "$5,005.05 (3 bids)", "$100.00 - $200.00", "$1.250,00", "NaN", "Infinity"):
        assert nc_surplus._money(text) is None, text


def test_a_wall_time_that_does_not_exist_is_none():
    assert nc_surplus.parse_site_time("03/14/2027 02:30:00") is None      # clocks go 02:00 → 03:00
    assert nc_surplus.parse_site_time("03/14/2027 03:30:00") == datetime(2027, 3, 14, 7, 30, tzinfo=timezone.utc)
