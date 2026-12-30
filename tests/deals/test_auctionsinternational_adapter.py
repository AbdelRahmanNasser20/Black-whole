"""Auctions International adapter — fixture-only. requests.get/post are
monkeypatched to raise, so any accidental fetch fails the test; the adapter's
own transport is fed a fake session that serves the saved answers."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.auctionsinternational as ai
from deals.adapters.auctionsinternational import (
    AuctionsInternationalAdapter, lot_url, parse_end, parse_item, parse_items_page,
    parse_past_sales, parse_price, record_to_lot, record_to_snapshot)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/auctionsinternational")


def _load(name):
    return json.loads((FIX / name).read_text())


PAGE = _load("getitems_page.json")
SOON = _load("getitems_ending_soonest.json")
CHAIR = _load("getitems_keyword_chair.json")
OPEN = _load("itemdata_open.json")
CLOSED = _load("itemdata_closed.json")
PAST = _load("past_sales_2026-12.json")
UTC = timezone.utc


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(ai.requests, "get", boom)
    monkeypatch.setattr(ai.requests, "post", boom)


class _Resp:
    def __init__(self, payload, status=200):
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ai.requests.HTTPError(str(self.status_code))


class _Session:
    """Answers POSTs from a handler; records every call. Has no .get on purpose."""
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        assert allow_redirects is False, "the HTTP client must never follow a redirect by itself"
        self.calls.append((url, dict(data or {})))
        assert url.startswith("https://www.auctionsinternational.com/api/")
        assert "Authorization" not in headers and "Cookie" not in headers, "logged-out only"
        ua = headers["User-Agent"].lower()
        assert "blackwhole" not in ua and "black-whole" not in ua and "surpluslens" not in ua
        return self.handler(url, dict(data or {}))


def _lots(data):
    return [record_to_lot(r) for r in parse_items_page(data)[2]]


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_items_page_passes_the_contract():
    total, pages, records = parse_items_page(PAGE)
    assert (total, pages, len(records)) == (1603, 67, 24)
    lots = [record_to_lot(r) for r in records]
    check_lots(lots, site="auctionsinternational")
    first = lots[0]
    assert first.native_id == "50427/318572" and first.title == "EMS Equipment"
    assert first.bid_count == 0 and first.current_bid == 25.0 and first.opening_bid == 25.0
    assert (first.city, first.state, first.zip) == ("Morehead City", "NC", "28557")
    assert first.native_category_id == "375"
    assert first.native_category_name == "Communication Equip. Phones, Radios Etc."
    assert first.hero_image_url == ("https://dc312twq8p77z.cloudfront.net/auctionimages/50427/"
                                    "1796670704/wLot_041_EMS_Equipment_1.jpg")
    assert first.status == "STA" and first.is_sold is False and first.currency_code == "USD"
    assert (first.asset_id, first.account_id, first.auction_id) == \
        synth_ids("auctionsinternational", "50427/318572", ordinal=15)
    assert first.account_id == -15
    assert first.raw["lot_url"] == "https://www.auctionsinternational.com/auction/50427/item/318572/"
    assert len(json.dumps(first.raw).encode()) <= ai.RAW_MAX_BYTES


def test_other_fixture_pages_pass_the_contract():
    check_lots(_lots(SOON), site="auctionsinternational")
    chairs = _lots(CHAIR)
    check_lots(chairs, site="auctionsinternational")
    assert len(chairs) == 32 and parse_items_page(CHAIR)[1] == 1


def test_facts_only_no_description_no_bidder_no_seller():
    for lot in _lots(PAGE) + [record_to_lot(parse_item(OPEN)), record_to_lot(parse_item(CLOSED))]:
        assert lot.description == "" and lot.seller == "" and lot.high_bidder == 0
        blob = json.dumps(lot.raw).lower()
        for banned in ("description", "winner", "bidder", "user_name", "username", "address"):
            assert banned not in blob, banned


def test_lot_with_bids_reads_the_live_bid():
    by = {l.native_id: l for l in _lots(PAGE)}
    lot = by["50432/318599"]
    assert lot.current_bid == 4650.0 and lot.bid_count == 106 and lot.opening_bid == 25.0
    assert lot.state == "VT" and lot.title == "2013 Interstate 20' Trailer"


def test_title_entities_are_decoded():
    assert record_to_lot(parse_item(CLOSED)).title == "Pair of Matching Wayne Gasoline & Diesel Fuel Pumps"


# ── time zone ────────────────────────────────────────────────────────────────

def test_end_time_is_eastern_and_the_epoch_is_one_hour_ahead():
    by = {l.native_id: l for l in _lots(PAGE)}
    # raw end_time 1797902700 would be 01:25 UTC if it were real unix. The card
    # displays "Dec 21, 2026 07:25:00 PM" (Eastern) = 00:25 UTC on Dec 22.
    assert by["50427/318572"].end_utc == datetime(2026, 12, 22, 0, 25, tzinfo=UTC)
    rec = parse_item(OPEN)
    assert rec["timezone"] == "America/New_York" and rec["time_offset"] == 3600
    assert rec["end_time_display"] == "Thu, Dec 17, 2026 at 08:10:00 pm  ET"
    assert parse_end(rec) == datetime(2026, 12, 18, 1, 10, tzinfo=UTC)          # 8:10 pm EST
    assert parse_end(rec) == by["50432/318599"].end_utc                         # card == lot record


def test_closed_lot_proves_the_epoch_is_not_utc():
    """The lot is closed, yet its raw end_time is 26 min AFTER the server's own
    real-unix clock in the same answer. So the raw epoch can't be UTC; minus
    time_offset it is 6:30:44 pm Eastern, which is what the site displays."""
    rec = parse_item(CLOSED)
    assert rec["closed"] is True and rec["bidding_status"] == "Closed"
    assert int(rec["end_time"]) > rec["current_time"]
    assert int(rec["end_time"]) - rec["time_offset"] < rec["current_time"]
    assert rec["end_time_display"] == "Thu, Dec 10, 2026 at 06:30:44 pm  ET"
    assert parse_end(rec) == datetime(2026, 12, 10, 23, 30, 44, tzinfo=UTC)
    # the site clock in the fixture set is real unix time (HTTP Date header in SOURCE.md)
    assert abs(float((FIX / "timesync.json").read_text()) - 1796947378) < 2


def test_per_lot_end_time_not_the_auction_ends():
    soon = _lots(SOON)
    recs = parse_items_page(SOON)[2]
    assert recs[0]["ends"] == recs[1]["ends"]                # one auction-level value
    assert soon[0].end_utc == datetime(2026, 12, 11, 23, 0, tzinfo=UTC)    # 6:00 pm EST
    assert soon[1].end_utc == datetime(2026, 12, 11, 23, 1, tzinfo=UTC)    # lots close 1 min apart
    assert [l.end_utc for l in soon] == sorted(l.end_utc for l in soon)


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("time_offset"),                                   # no offset → can't read the epoch
    lambda r: r.update(time_offset="soon"),
    lambda r: r.update(time_offset=0),                                # "it is UTC" → display disagrees
    lambda r: r.pop("display_end_time"),                              # nothing to prove the zone with
    lambda r: r.update(display_end_time="Dec 21, 2026 06:25:00 PM"),  # one hour off
    lambda r: r.update(display_end_time="tomorrow"),
    lambda r: r.update(end_time=""),
    lambda r: r.update(end_time="abc"),
])
def test_end_time_fails_loud(mutate):
    rec = copy.deepcopy(PAGE["items"][0])
    mutate(rec)
    with pytest.raises(ValueError):
        record_to_lot(rec)


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("timezone"),
    lambda r: r.update(timezone="Mars/Olympus"),
    lambda r: r.update(timezone="America/Chicago"),                   # zone and display disagree
    lambda r: r.update(end_time_display="Thu, Dec 17, 2026 at 08:10:00 pm  CT"),
    lambda r: r.update(end_time_display="soon"),
])
def test_lot_record_zone_fails_loud(mutate):
    rec = copy.deepcopy(OPEN)
    mutate(rec)
    with pytest.raises(ValueError):
        record_to_snapshot(rec)


# ── price ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("current_bid"),
    lambda r: r.update(current_bid=None),
    lambda r: r.update(current_bid=""),
    lambda r: r.update(current_bid="call us"),
    lambda r: r.update(current_bid="-5.00"),
    lambda r: r.update(current_bid="0.00"),          # 106 bids and a zero price = garbled
    lambda r: r.update(bid_count="many"),
    lambda r: r.pop("bid_count"),
])
def test_price_fails_loud_never_zero(mutate):
    rec = copy.deepcopy(OPEN)                         # 106 bids, $4,650
    mutate(rec)
    with pytest.raises(ValueError):
        parse_price(rec)
    with pytest.raises(ValueError):
        record_to_lot(rec)


def test_no_bid_lot_needs_a_starting_bid():
    rec = copy.deepcopy(PAGE["items"][0])             # 0 bids
    assert parse_price(rec) == 25.0
    rec["starting_bid"] = None
    with pytest.raises(ValueError):
        parse_price(rec)


def test_bad_answers_fail_loud():
    with pytest.raises(ValueError):
        parse_items_page({"result": "error"})
    with pytest.raises(ValueError):
        parse_items_page({"items": [], "total": None})
    with pytest.raises(ValueError):
        parse_item({"result": "error"})
    with pytest.raises(ValueError):
        lot_url("318599")
    rec = copy.deepcopy(PAGE["items"][0]); rec.pop("closed")
    with pytest.raises(ValueError):
        record_to_lot(rec)


# ── closed lots ──────────────────────────────────────────────────────────────

def test_closed_lot_snapshot_reads_the_final_bid():
    s = record_to_snapshot(parse_item(CLOSED))
    assert (s.bid_count, s.current_bid, s.status) == (33, 135.0, "CLO")
    assert s.end_utc == datetime(2026, 12, 10, 23, 30, 44, tzinfo=UTC)
    lot = record_to_lot(parse_item(CLOSED))
    check_lots([lot], site="auctionsinternational")
    assert lot.native_id == "50374/318052" and lot.status == "CLO"
    assert lot.is_sold is False                       # subject to seller approval
    assert (lot.city, lot.state, lot.zip) == ("Mount Morris", "NY", "14510")


def test_past_sales_final_price_and_approval():
    total, rows = parse_past_sales(PAST)
    assert total == 917 and len(rows) == 25
    assert rows[0] == {"native_id": "50374/318052", "final_bid": 135.0, "sale_status": "Pending",
                       "is_sold": False,
                       "title": "Pair of Matching Wayne Gasoline & Diesel Fuel Pumps"}
    by = {r["native_id"]: r for r in rows}
    assert by["50314/317386"]["final_bid"] == 1375.0              # "1,375.00"
    assert by["50305/317337"] == {**by["50305/317337"], "final_bid": 660.0,
                                  "sale_status": "Approved", "is_sold": True}
    assert sum(r["is_sold"] for r in rows) == 3
    assert all(set(r) == {"native_id", "title", "final_bid", "sale_status", "is_sold"} for r in rows)
    bad = copy.deepcopy(PAST); bad["data"][0]["item_current_bid"] = "n/a"
    with pytest.raises(ValueError):
        parse_past_sales(bad)
    with pytest.raises(ValueError):
        parse_past_sales({"result": "error", "message": "x"})


# ── adapter over a fake session ──────────────────────────────────────────────

def _site(url, form):
    if url == ai.ITEMS_URL:
        return _Resp(CHAIR if form.get("filters[keyword]") else PAGE)
    if url == ai.ITEM_URL:
        return _Resp({"318599": OPEN, "318052": CLOSED}[form["item_id"]])
    if url == ai.PAST_SALES_URL:
        return _Resp(PAST)
    return _Resp("", 404)


def test_discover_pages_and_dedupes():
    s = _Session(_site)
    a = AuctionsInternationalAdapter(session=s, delay_s=0)
    lots = list(a.discover(max_pages=2))
    check_lots(lots, site="auctionsinternational")
    assert len(lots) == 24                                         # page 2 repeats page 1
    assert [c[1]["filters[page]"] for c in s.calls] == ["1", "2"]
    assert s.calls[0][1] == {"filters[page]": "1", "filters[perpage]": "60",
                             "filters[allitems_sort]": "gc.end_time ASC"}


def test_discover_keyword_and_end_before():
    s = _Session(_site)
    a = AuctionsInternationalAdapter(session=s, delay_s=0)
    lots = list(a.discover(search_text="chair"))
    assert len(lots) == 32 and len(s.calls) == 1                   # total_pages == 1 → one request
    assert s.calls[0][1]["filters[keyword]"] == "chair"
    cutoff = datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
    early = list(AuctionsInternationalAdapter(session=_Session(_site), delay_s=0)
                 .discover(search_text="chair", end_before=cutoff))
    assert [l.native_id for l in early] == ["50023/315602"]
    assert all(l.end_utc < cutoff for l in early)


def test_discover_skips_a_bad_lot_and_keeps_the_rest(capsys):
    page = copy.deepcopy(PAGE)
    page["items"][0]["starting_bid"] = "garbled"
    page["total_pages"] = 1
    a = AuctionsInternationalAdapter(session=_Session(lambda u, f: _Resp(page)), delay_s=0)
    lots = list(a.discover())
    assert len(lots) == 23 and "50427/318572" not in {l.native_id for l in lots}
    assert "skipping bad auctionsinternational lot 318572" in capsys.readouterr().err


def test_refetch_open_and_closed():
    s = _Session(_site)
    a = AuctionsInternationalAdapter(session=s, delay_s=0)
    lots = list(a.discover(max_pages=1))
    open_lot = next(l for l in lots if l.native_id == "50432/318599")
    closed_ids = synth_ids("auctionsinternational", "50374/318052", ordinal=15)
    a.remember([record_to_lot(parse_item(CLOSED))])
    keys = [(open_lot.asset_id, open_lot.account_id, open_lot.auction_id), closed_ids, (1, -15, 0)]
    snaps = a.refetch(keys)
    assert set(snaps) == {lot_key(*keys[0]), lot_key(*closed_ids)}  # unknown key: no request
    assert snaps[lot_key(*keys[0])].current_bid == 4650.0 and snaps[lot_key(*keys[0])].status == "STA"
    assert snaps[lot_key(*closed_ids)].current_bid == 135.0 and snaps[lot_key(*closed_ids)].status == "CLO"
    item_calls = [c[1] for c in s.calls if c[0] == ai.ITEM_URL]
    assert len(item_calls) == 2 and all(c["track_opened"] == "0" for c in item_calls)
    assert {"item_id": "318599", "auction_id": "50432", "track_opened": "0"} in item_calls


def test_fetch_past_sales_needs_a_month():
    s = _Session(_site)
    a = AuctionsInternationalAdapter(session=s, delay_s=0)
    total, rows = a.fetch_past_sales("2026-12")
    assert total == 917 and len(rows) == 25
    assert s.calls[0][1]["past_sales_month"] == "2026-12"
    with pytest.raises(ValueError):
        a.fetch_past_sales("")                       # the site answers 500 without a month
    assert len(s.calls) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_block_status_stops_the_run(status):
    s = _Session(lambda u, f: _Resp("", status))
    a = AuctionsInternationalAdapter(session=s, delay_s=0)
    with pytest.raises(RuntimeError, match="stopping"):
        list(a.discover())
    assert len(s.calls) == 1                         # no retry
    a.remember([record_to_lot(parse_item(OPEN))])
    with pytest.raises(RuntimeError, match="stopping"):
        a.refetch([synth_ids("auctionsinternational", "50432/318599", ordinal=15)])


def test_challenge_page_stops_the_run():
    s = _Session(lambda u, f: _Resp("<html><title>Just a moment...</title></html>"))
    with pytest.raises(RuntimeError, match="non-JSON"):
        list(AuctionsInternationalAdapter(session=s, delay_s=0).discover())
    assert len(s.calls) == 1


def test_gallery_is_never_copied():
    a = AuctionsInternationalAdapter(session=_Session(_site), delay_s=0)
    assert a.fetch_gallery(1, -15) == []


def test_real_transport_keeps_the_crawl_delay():
    assert ai.DELAY_S == 5.0
    assert AuctionsInternationalAdapter(delay_s=0).delay_s == 5.0   # no session = live: floor holds
    assert lot_url("50432/318599") == "https://www.auctionsinternational.com/auction/50432/item/318599/"
