"""Live closing sweep: one list read updates every lot the list shows; a fixed
request budget follows the open lots it hides, and reads every final."""
from datetime import datetime, timezone, timedelta

import pytest

from deals import live
from deals.models import Snapshot, lot_key

NOW = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)
FAR = NOW + timedelta(days=1)


def _row(asset, end, bids=0, bid=10.0):
    return {"asset_id": asset, "account_id": 7, "auction_id": 1, "end_utc": end,
            "bid_count": bids, "current_bid": bid, "reserve_not_met": False}


def _snap(asset, end, bids, bid):
    return Snapshot(asset, 7, 1, NOW, bids, bid, end, "STA")


class FakeAdapter:
    site = "govdeals"

    def __init__(self, present, bidbox=None, covered=FAR):
        self.present, self.bidbox, self.covered = present, bidbox or {}, covered
        self.bidbox_calls = []

    def closing(self, until):
        return {lot_key(s.asset_id, s.account_id, s.auction_id): s for s in self.present}, self.covered

    def fetch_bid_state(self, asset, account, auction):
        self.bidbox_calls.append(asset)
        return self.bidbox.get(asset, {})


@pytest.fixture
def store(monkeypatch):
    calls = {"rows": [], "live": [], "outcomes": [], "window": None}

    def open_lots(site, start, end):
        calls["window"] = (start, end)
        return calls["rows"]

    monkeypatch.setattr(live, "open_lots_between", open_lots)
    monkeypatch.setattr(live, "apply_live", lambda site, snaps: calls["live"].extend(snaps))
    monkeypatch.setattr(live, "record_outcome", lambda *a: calls["outcomes"].append(a))
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    return calls


def _box(bid, bids, status="STA", end="2026-12-18T04:58:00Z", rnm=False):
    return {"currentBid": bid, "bidCount": bids, "assetStatusCd": status,
            "assetAuctionEndDateUTC": end, "isReserveNotMet": rnm}


def test_changed_lot_is_written_and_unchanged_lot_is_not(store):
    end = NOW + timedelta(minutes=30)
    store["rows"] = [_row(1, end, 2, 50.0), _row(2, end, 0, 10.0)]
    adapter = FakeAdapter([_snap(1, end, 3, 60.0), _snap(2, end, 0, 10.0)])
    rep = live.sweep_once(adapter, NOW)
    assert [(s.asset_id, s.bid_count, s.current_bid) for s in store["live"]] == [(1, 3, 60.0)]
    assert (rep.seen, rep.changed, rep.finalized, rep.requests) == (2, 1, 0, 0)
    assert store["outcomes"] == []


def test_open_lot_the_list_hides_is_followed_in_the_bidbox(store):
    """The list hides some open lots (those that end before midnight Eastern,
    after 00:00 UTC); their bids and 3-minute extensions come from the bidbox."""
    end = NOW + timedelta(minutes=4)
    store["rows"] = [_row(1, end, 2, 50.0)]
    adapter = FakeAdapter([], bidbox={1: _box(75.0, 5, end="2026-12-18T05:07:00Z")})
    rep = live.sweep_once(adapter, NOW)
    assert [(s.bid_count, s.current_bid, s.end_utc) for s in store["live"]] == \
        [(5, 75.0, NOW + timedelta(minutes=7))]
    assert store["outcomes"] == [] and rep.requests == 1


def test_closed_lot_takes_its_final_from_the_bidbox(store):
    end = NOW - timedelta(minutes=2)
    store["rows"] = [_row(1, end, 4, 200.0)]
    adapter = FakeAdapter([], bidbox={1: _box(500.0, 9, "SOA")})
    rep = live.sweep_once(adapter, NOW)
    key, outcome, final, count, closed_at, complete = store["outcomes"][0]
    assert (key, outcome, final, count, complete) == ((1, 7, 1), "sold", 500.0, 9, True)
    assert closed_at == end and rep.finalized == 1


def test_status_still_live_after_the_clock_is_final_with_the_reserve_flag(store):
    end = NOW - timedelta(minutes=2)
    store["rows"] = [_row(1, end, 4, 200.0), _row(2, end, 4, 200.0), _row(3, end)]
    adapter = FakeAdapter([], bidbox={1: _box(210.0, 9, rnm=True), 2: _box(300.0, 6), 3: _box(10.0, 0)})
    live.sweep_once(adapter, NOW)
    assert sorted(o[0][0:1] + o[1:4] for o in store["outcomes"]) == \
        [(1, "reserve_not_met", 210.0, 9), (2, "sold", 300.0, 6), (3, "no_bid", 10.0, 0)]


def test_closed_code_on_a_lot_with_no_bid_is_no_bid(store):
    store["rows"] = [_row(1, NOW - timedelta(minutes=2))]
    live.sweep_once(FakeAdapter([], bidbox={1: _box(7995.0, 0, "CNB")}), NOW)
    assert store["outcomes"][0][1:4] == ("no_bid", 7995.0, 0)


def test_clock_just_passed_waits_before_the_final_read(store):
    store["rows"] = [_row(1, NOW - timedelta(seconds=20), 4, 200.0)]
    adapter = FakeAdapter([])
    rep = live.sweep_once(adapter, NOW)
    assert adapter.bidbox_calls == [] and store["outcomes"] == [] and rep.requests == 0


def test_purged_bidbox_closes_from_the_last_seen_state_only_after_the_clock(store):
    end = NOW - timedelta(minutes=2)
    rnm = dict(_row(2, end, 3, 80.0), reserve_not_met=True)
    store["rows"] = [_row(1, end, 3, 80.0), rnm, _row(3, NOW + timedelta(minutes=5), 3, 80.0)]
    live.sweep_once(FakeAdapter([]), NOW)                       # bidbox answers {} (HTTP 204)
    assert [o[0][0:1] + o[1:4] for o in store["outcomes"]] == \
        [(1, "sold", 80.0, 3), (2, "reserve_not_met", 80.0, 3)]


def test_budget_goes_to_finals_first_then_bid_lots_then_quiet_lots(store):
    soon = NOW + timedelta(minutes=5)
    store["rows"] = [_row(1, soon), _row(2, soon, 3, 80.0), _row(3, NOW - timedelta(minutes=2), 1, 20.0),
                     _row(4, NOW + timedelta(minutes=40), 1, 20.0)]
    adapter = FakeAdapter([])
    rep = live.sweep_once(adapter, NOW, max_requests=3)
    assert adapter.bidbox_calls == [3, 2, 1] and rep.waiting == 1


def test_recently_checked_lots_are_not_asked_again(store):
    soon = NOW + timedelta(minutes=5)
    store["rows"] = [_row(1, soon), _row(2, soon, 3, 80.0)]
    adapter = FakeAdapter([], bidbox={1: _box(10.0, 0, end="2026-12-18T05:05:00Z"),
                                      2: _box(80.0, 3, end="2026-12-18T05:05:00Z")})
    checked = {}
    live.sweep_once(adapter, NOW, checked=checked)
    live.sweep_once(adapter, NOW + timedelta(seconds=60), checked=checked)
    assert adapter.bidbox_calls == [2, 1, 2]        # bid lot again after 60 s; quiet lot waits 5 min


def test_window_stops_where_the_list_read_stopped(store):
    covered = NOW + timedelta(minutes=20)
    live.sweep_once(FakeAdapter([], covered=covered), NOW)
    assert store["window"] == (NOW - live.LOOKBACK, covered)


def test_unreadable_list_row_is_present_not_closed(store):
    store["rows"] = [_row(1, NOW - timedelta(minutes=2), 4, 200.0)]

    class Bad(FakeAdapter):
        def closing(self, until):
            return {lot_key(1, 7, 1): None}, FAR

    adapter = Bad([])
    live.sweep_once(adapter, NOW)
    assert store["outcomes"] == [] and adapter.bidbox_calls == []


def test_failed_list_read_changes_nothing(store):
    class Down(FakeAdapter):
        def closing(self, until):
            raise RuntimeError("503")

    store["rows"] = [_row(1, NOW - timedelta(minutes=2), 3, 80.0)]
    with pytest.raises(RuntimeError):
        live.sweep_once(Down([]), NOW)
    assert store["outcomes"] == [] and store["live"] == []


def _raw(asset, end, bid=10.0):
    return {"assetId": asset, "accountId": 7, "auctionId": 1, "currentBid": bid, "bidCount": 1,
            "assetAuctionEndDateUtc": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "assetStatusCd": "STA"}


def test_adapter_closing_reads_pages_until_past_the_horizon(monkeypatch):
    from deals.adapters import govdeals
    a = govdeals.GovDealsAdapter()
    pages = {1: [_raw(1, NOW + timedelta(minutes=5)), _raw(2, NOW + timedelta(minutes=40))],
             2: [_raw(3, NOW + timedelta(minutes=50)), _raw(4, NOW + timedelta(minutes=70))],
             3: [_raw(5, NOW + timedelta(minutes=90))]}
    asked = []
    monkeypatch.setattr(a, "_search_page", lambda c, t, page, rows: asked.append(page) or pages[page])
    monkeypatch.setattr(govdeals.time, "sleep", lambda s: None)
    found, reached = a.closing(NOW + timedelta(minutes=60), rows=2)
    assert asked == [1, 2] and len(found) == 4
    assert reached == NOW + timedelta(minutes=70)


def test_adapter_closing_keeps_an_unreadable_row_as_present(monkeypatch):
    from deals.adapters import govdeals
    a = govdeals.GovDealsAdapter()
    bad = dict(_raw(9, NOW), currentBid=None)
    monkeypatch.setattr(a, "_search_page", lambda c, t, page, rows: [bad])
    found, reached = a.closing(NOW + timedelta(minutes=60))
    assert found == {lot_key(9, 7, 1): None} and reached.year == 9999
