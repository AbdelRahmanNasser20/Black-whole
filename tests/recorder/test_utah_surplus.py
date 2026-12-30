"""Offline tests for the Utah State Surplus adapter, against responses
captured live 2026-12-30 from `https://spoaucv2.dts.utah.gov` (see
recorder/sources/utah_surplus.py). No network — polite_post/polite_get are
monkeypatched.

Fixtures (`fixtures/utah_surplus/`, bodies byte-for-byte as served, record
lists trimmed to 5):
- `lots_open.json`        POST /Mobile/GetLotsDataJs       20:47:19 GMT (67 lots live)
- `lots_sold.json`        POST /Mobile/GetSoldLotsDataJs   20:48:02 GMT
                          (`fromDate` 12/16/2026, `toDate` 12/30/2026; 55 rows live)
- `lots_sold_empty.json`  same call, a 2030 window         20:50:02 GMT
- `bidhistory_34492.json` POST /Mobile/GetLotBidHistoryJs  20:49:56 GMT
                          (the two bidder ids are zeroed — the only edit to a body)
- `lot_34427.html`, `lot_34416_third_party.html`
                          GET /Mobile/AuctionLot?id=N (URL + time in each file)
"""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import requests

from recorder.models import Observation
from recorder.sources import utah_surplus as us
from recorder.sources.base import SourceFetchFailed

FIXTURES = Path(__file__).parent / "fixtures" / "utah_surplus"
# `Date` response header of the lots_open.json capture.
OPEN_CAPTURED_AT = datetime(2026, 12, 30, 20, 47, 19, tzinfo=timezone.utc)


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _body(name: str):
    """What `resp.json()` gives: the site answers a JSON *string* holding JSON."""
    return json.loads(_text(name))


def _records(name: str) -> list[dict]:
    return json.loads(_body(name))["Table"]


def _table_body(records: list[dict]) -> str:
    return json.dumps({"Table": records})


class _Resp:
    def __init__(self, body=None, status_code=200, text=""):
        self._body = body
        self.status_code = status_code
        self.text = text

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _post_router(*, open_resp=None, sold_resp=None, calls=None):
    def fake(url, *, json=None, headers=None, **kw):
        if calls is not None:
            calls.append((url, json))
        if url == us.LOTS_URL:
            return open_resp if open_resp is not None else _Resp(_body("lots_open.json"))
        if url == us.SOLD_URL:
            return sold_resp if sold_resp is not None else _Resp(_body("lots_sold.json"))
        if url == us.BIDHISTORY_URL:
            return _Resp(_body("bidhistory_34492.json"))
        raise AssertionError(url)
    return fake


def _lot_pages(calls=None, status_code=200):
    pages = {"34427": _text("lot_34427.html"), "34416": _text("lot_34416_third_party.html")}

    def fake(url, *, params=None, **kw):
        assert url == us.LOT_URL
        if calls is not None:
            calls.append(params["id"])
        return _Resp(status_code=status_code, text=pages[str(params["id"])])
    return fake


def _patch(monkeypatch, *, get_calls=None, **post_kw):
    monkeypatch.setattr(us, "polite_post", _post_router(**post_kw))
    monkeypatch.setattr(us, "polite_get", _lot_pages(get_calls))


# --- time zone ---------------------------------------------------------

def test_close_times_are_america_denver_not_utc():
    """The feed's `ClosingDateTime` is naive. Each row also carries
    `RemainingSeconds`; capture time + that is the absolute close, and it
    matches the naive time read as America/Denver on every row (read as UTC
    it would be 7 h early)."""
    for rec in _records("lots_open.json"):
        absolute = OPEN_CAPTURED_AT + timedelta(seconds=rec["RemainingSeconds"])
        parsed = us._parse_close(rec["ClosingDateTime"])
        assert abs(parsed - absolute) <= timedelta(seconds=5), rec["LotID"]
    assert us._parse_close("12/30/2026 04:00 PM") == datetime(2026, 12, 30, 23, 0, tzinfo=timezone.utc)
    # daylight time: UTC-6
    assert us._parse_close("07/01/2026 04:00 PM") == datetime(2026, 7, 1, 22, 0, tzinfo=timezone.utc)
    assert us._parse_close("") is None and us._parse_close("garbage") is None


# --- discover() --------------------------------------------------------

def test_discover_parses_native_furniture_lots(monkeypatch):
    get_calls, post_calls = [], []
    _patch(monkeypatch, get_calls=get_calls, calls=post_calls)
    obs = us.UtahSurplusSource().discover()
    # 34427 = chairs bid on this site. 34416 = chairs sent to a third-party
    # site (skipped). 34504 = a van whose description says "seating" (skipped,
    # it has a VIN and its page is never fetched).
    assert [o.source_lot_id for o in obs] == ["34427"]
    assert sorted(get_calls) == ["34416", "34427"]
    assert [c[0] for c in post_calls] == [us.LOTS_URL]
    o = obs[0]
    assert isinstance(o, Observation)
    assert o.source == "utah_surplus" and o.status == "active"
    assert o.current_bid == Decimal("15") and o.bid_count == 0
    assert o.end_date == datetime(2027, 1, 5, 23, 0, tzinfo=timezone.utc)
    assert o.raw["title"] == "Lot of 6 Tan Office Chairs"
    assert (o.raw["city"], o.raw["state"]) == ("Taylorsville", "UT")
    assert o.raw["category"] == "Chair"
    assert o.raw["url"] == "https://spoaucv2.dts.utah.gov/Mobile/AuctionLot?id=34427"
    assert o.raw["image_url"].startswith("https://spoaucv2.dts.utah.gov/Mobile/ShowThumbImage/")
    assert o.raw["currency"] == "USD"
    # raw is the untouched feed record
    assert o.raw["utah_surplus"] == next(r for r in _records("lots_open.json") if r["LotID"] == 34427)
    json.dumps(o.raw)


def test_discover_clean_zero_match_is_empty(monkeypatch):
    vehicles = [r for r in _records("lots_open.json") if r["VIN"]]
    assert vehicles
    get_calls = []
    _patch(monkeypatch, get_calls=get_calls, open_resp=_Resp(_table_body(vehicles)))
    assert us.UtahSurplusSource().discover() == []
    assert get_calls == []


def test_discover_empty_table_is_empty(monkeypatch):
    _patch(monkeypatch, open_resp=_Resp(_body("lots_sold_empty.json")))
    assert us.UtahSurplusSource().discover() == []


@pytest.mark.parametrize("resp", [
    _Resp(ValueError("not json")),              # an HTML error/login page
    _Resp(""),                                  # the empty string the site's JS guards against
    _Resp("<html>Server Error</html>"),         # a string that is not JSON
    _Resp(json.dumps({"Message": "error"})),    # JSON without `Table`
    _Resp({}, status_code=503),
    _Resp({}, status_code=403),
])
def test_discover_raises_on_non_success_body(monkeypatch, resp):
    _patch(monkeypatch, open_resp=resp)
    with pytest.raises(SourceFetchFailed):
        us.UtahSurplusSource().discover()


def test_discover_raises_on_transport_error(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("down")
    monkeypatch.setattr(us, "polite_post", boom)
    with pytest.raises(SourceFetchFailed):
        us.UtahSurplusSource().discover()


def test_discover_raises_when_a_lot_page_fails(monkeypatch):
    """Without the lot page we cannot tell a native lot from a third-party
    one — that is a failed fetch, not a shorter list."""
    monkeypatch.setattr(us, "polite_post", _post_router())
    monkeypatch.setattr(us, "polite_get", _lot_pages(status_code=403))
    with pytest.raises(SourceFetchFailed):
        us.UtahSurplusSource().discover()


# --- poll() ------------------------------------------------------------

def _past(hours: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def test_poll_reads_a_live_lot_from_the_open_feed(monkeypatch):
    calls = []
    _patch(monkeypatch, calls=calls)
    obs = us.UtahSurplusSource().poll([{"source_lot_id": "34409", "end_date": None}])
    assert [(o.source_lot_id, o.status) for o in obs] == [("34409", "active")]
    assert obs[0].current_bid == Decimal("5") and obs[0].bid_count == 1
    assert obs[0].end_date == datetime(2027, 1, 5, 23, 0, tzinfo=timezone.utc)
    assert [c[0] for c in calls] == [us.LOTS_URL]      # nothing missing → no sold call


def test_poll_reads_a_closed_lot_from_the_sold_feed(monkeypatch):
    calls = []
    _patch(monkeypatch, calls=calls)
    end = _past(1)
    obs = us.UtahSurplusSource().poll([{"source_lot_id": "34492", "end_date": end}])
    assert len(obs) == 1
    o = obs[0]
    assert (o.source_lot_id, o.status) == ("34492", "closed")
    assert o.current_bid == Decimal("30") and o.bid_count == 1
    assert o.end_date == end
    assert o.raw["utah_surplus_sold"] == next(r for r in _records("lots_sold.json") if r["LotID"] == 34492)
    assert o.raw["bid_history_total"] == 1
    assert "IndivID" not in json.dumps(o.raw)           # bidder rows are counted, never stored
    sold_call = next(c for c in calls if c[0] == us.SOLD_URL)
    assert sold_call[1]["taxonomyID"] == "-1"
    for key in ("fromDate", "toDate"):
        datetime.strptime(sold_call[1][key], "%m/%d/%Y")
    assert [c[1] for c in calls if c[0] == us.BIDHISTORY_URL] == [{"lotId": 34492}]


def test_poll_gone_lot_after_grace(monkeypatch):
    _patch(monkeypatch)
    obs = us.UtahSurplusSource().poll([{"source_lot_id": "999999", "end_date": _past(48)}])
    assert [(o.source_lot_id, o.status) for o in obs] == [("999999", "gone")]
    assert obs[0].raw["recorder_probe"]["result"] == "not_found"


def test_poll_missing_lot_inside_grace_or_before_close_is_no_observation(monkeypatch):
    _patch(monkeypatch)
    future = datetime.now(timezone.utc) + timedelta(days=2)
    lots = [{"source_lot_id": "999998", "end_date": _past(1)},
            {"source_lot_id": "999997", "end_date": future},
            {"source_lot_id": "999996", "end_date": None}]
    assert us.UtahSurplusSource().poll(lots) == []


def test_poll_raises_when_the_open_feed_fails(monkeypatch):
    _patch(monkeypatch, open_resp=_Resp({}, status_code=503))
    with pytest.raises(SourceFetchFailed):
        us.UtahSurplusSource().poll([{"source_lot_id": "34409", "end_date": None}])


def test_poll_sold_feed_failure_never_reads_as_gone(monkeypatch):
    _patch(monkeypatch, sold_resp=_Resp(ValueError("not json")))
    lots = [{"source_lot_id": "34409", "end_date": None},
            {"source_lot_id": "999999", "end_date": _past(48)}]
    obs = us.UtahSurplusSource().poll(lots)
    assert [(o.source_lot_id, o.status) for o in obs] == [("34409", "active")]


def test_poll_no_lots_makes_no_request(monkeypatch):
    calls = []
    _patch(monkeypatch, calls=calls)
    assert us.UtahSurplusSource().poll([]) == []
    assert calls == []


# --- sold_sweep() ------------------------------------------------------

def test_sold_sweep_is_empty_and_silent(monkeypatch):
    calls = []
    _patch(monkeypatch, calls=calls)
    assert us.UtahSurplusSource().sold_sweep() == []
    assert calls == []


# --- fixes after the 2026-12-30 stress test ----------------------------

def _chair(n: int, **over) -> dict:
    rec = next(r for r in _records("lots_open.json") if r["LotID"] == 34427)
    return {**rec, "LotID": 40000 + n, "LotName": f"Lot of {n + 2} Tan Office Chairs", **over}


def _native_pages(calls=None):
    def fake(url, *, params=None, **kw):
        if calls is not None:
            calls.append(str(params["id"]))
        return _Resp(text=f'<input type="hidden" id="LotID" value="{params["id"]}" />')
    return fake


def test_discover_reads_at_most_the_budget_and_records_no_unchecked_match(monkeypatch, capsys):
    monkeypatch.setattr(us, "MAX_LOT_PAGES", 3)
    # closes: lot 40004 first … 40000 last — the soonest closes are the ones read
    rows = [_chair(i, ClosingDateTime=f"01/{10 - i:02d}/2027 04:00 PM") for i in range(5)]
    calls: list = []
    monkeypatch.setattr(us, "polite_post", _post_router(open_resp=_Resp(_table_body(rows))))
    monkeypatch.setattr(us, "polite_get", _native_pages(calls))
    obs = us.UtahSurplusSource().discover()
    assert calls == ["40004", "40003", "40002"]
    assert [o.source_lot_id for o in obs] == calls          # 40001 and 40000 could be mirrors: not recorded
    assert "2 of 5 furniture matches NOT read this sweep (budget: 3 lot pages)" in capsys.readouterr().out


def test_discover_skips_one_bad_row_and_fails_when_all_are_bad(monkeypatch, capsys):
    rows = [_chair(1), _chair(2, CurrentPrice="NaN"), _chair(3, LotID=None), _chair(4, LotLocationLine3=7)]
    monkeypatch.setattr(us, "polite_post", _post_router(open_resp=_Resp(_table_body(rows))))
    monkeypatch.setattr(us, "polite_get", _native_pages())
    obs = us.UtahSurplusSource().discover()
    assert [o.source_lot_id for o in obs] == ["40001", "40004"]
    assert obs[1].raw["city"] is None and obs[1].raw["state"] == "UT"
    out = capsys.readouterr().out
    assert "1 unreadable (skipped)" in out and "1 of 4 feed rows skipped" in out
    monkeypatch.setattr(us, "polite_post", _post_router(
        open_resp=_Resp(_table_body([_chair(i, CurrentPrice="-5") for i in range(3)]))))
    with pytest.raises(SourceFetchFailed, match="shape drift"):
        us.UtahSurplusSource().discover()


def test_a_feed_without_our_keys_is_a_failure_in_poll_too(monkeypatch):
    rows = [{("LotId" if k == "LotID" else k): v for k, v in _chair(i).items()} for i in range(4)]
    _patch(monkeypatch, open_resp=_Resp(_table_body(rows)))
    with pytest.raises(SourceFetchFailed, match="shape drift"):
        us.UtahSurplusSource().poll([{"source_lot_id": "40001", "end_date": None}])


def test_no_key_that_names_a_person_is_stored():
    rec = _chair(1, HighBidderName="Jane Q Bidder", WinnerEmail="jane@example.com", BuyerPhone="555-123-4567",
                 IndivID=99, CurrentBidderNumber="B-4242")
    o = us._to_observation(rec)
    blob = json.dumps(o.raw)
    for secret in ("Jane Q Bidder", "jane@example.com", "555-123-4567", "B-4242", "IndivID"):
        assert secret not in blob, secret
    assert o.raw["utah_surplus"]["NumberOfBids"] == 0 and o.raw["utah_surplus"]["LotQty"] == 5
    sold = us._sold_observation({"LotID": 40001, "Price": 20, "Rubric": "Chair", "WinningBidder": "Jane Q Bidder"},
                                {"source_lot_id": "40001"}, 3)
    assert "Jane Q Bidder" not in json.dumps(sold.raw) and sold.bid_count == 3


def test_poll_asks_the_bid_history_no_more_after_a_failed_answer(monkeypatch):
    sold = [dict(_records("lots_sold.json")[0], LotID=50000 + i) for i in range(4)]
    calls: list = []

    def post(url, *, json=None, **kw):
        calls.append(url)
        if url == us.LOTS_URL:
            return _Resp(_table_body([]))
        if url == us.SOLD_URL:
            return _Resp(_table_body(sold))
        return _Resp({}, status_code=403)
    monkeypatch.setattr(us, "polite_post", post)
    obs = us.UtahSurplusSource().poll([{"source_lot_id": str(50000 + i), "end_date": None} for i in range(4)])
    assert calls.count(us.BIDHISTORY_URL) == 1
    assert [o.status for o in obs] == ["closed"] * 4 and all(o.bid_count is None for o in obs)


def test_a_mirror_is_found_by_its_govdeals_link_or_the_sentence_in_any_case(monkeypatch):
    third = _text("lot_34416_third_party.html")
    for page in (third.replace("auctioned on a third-party auction site", "Auctioned  on a\nThird-Party Auction Site"),
                 third.replace("This lot is auctioned on a third-party auction site.", "")):
        monkeypatch.setattr(us, "polite_get", lambda url, _page=page, **kw: _Resp(text=_page))
        assert us._is_third_party("34416") is True
    monkeypatch.setattr(us, "polite_get", lambda url, **kw: _Resp(text=_text("lot_34427.html")))
    assert us._is_third_party("34427") is False


def test_scope_singular_titles_placeholder_vins_and_vehicles():
    chair = next(r for r in _records("lots_open.json") if r["LotID"] == 34427)
    for title in ("Chair, stacking, qty 60", "Office Chair", "Lot of 40 Folding Chair"):
        assert us._is_furniture(dict(chair, LotName=title, ItemName="Chair", LotDescription=""))
    for vin in ("N/A", "None", "", "0", "-"):
        assert us._is_furniture(dict(chair, VIN=vin)), vin
    assert not us._is_furniture(dict(chair, VIN="1FTMF1CF5DKF21330"))
    assert not us._is_furniture(dict(chair, VIN="1ftmf1cf5dkf21330 "))
    for title in ("2014 Club Car golf cart with rear seating", "Banquet hall building and 2 acres of land"):
        assert not us._is_furniture(dict(chair, LotName=title, ItemName="Other", LotDescription=""))
    # a chair lot that names a building or a truck stays
    assert us._is_furniture(dict(chair, LotName="40 chairs, pick up at Building 4, bring a truck", LotDescription=""))


def test_money_is_a_finite_amount_or_none():
    assert us._money("$1,250.00") == Decimal("1250.00") and us._money(200.0) == Decimal("200.0")
    for value in ("NaN", "Infinity", float("nan"), float("inf"), -5, "-5", "1e3", True):
        assert us._money(value) is None, value


def test_a_wall_time_that_does_not_exist_is_none():
    assert us._parse_close("03/14/2027 02:30 AM") is None
    assert us._parse_close("03/14/2027 03:30 AM") == datetime(2027, 3, 14, 9, 30, tzinfo=timezone.utc)
