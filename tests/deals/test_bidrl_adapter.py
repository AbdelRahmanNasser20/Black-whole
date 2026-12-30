"""BidRL adapter — fixture-only. requests.get/post are monkeypatched to raise,
so any accidental fetch fails the test; the adapter's own transport is fed a
fake session that serves the saved answers."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.bidrl as br
from deals.adapters.bidrl import (
    BidrlAdapter, lot_url, parse_end, parse_item, parse_items_page, parse_price,
    record_to_lot, record_to_snapshot)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/bidrl")


def _load(name):
    return json.loads((FIX / name).read_text())


SOON = _load("getitems_ending_soonest.json")
CHAIR = _load("getitems_keyword_chair.json")
OPEN = _load("itemdata_open.json")
CLOSED = _load("itemdata_closed.json")
UTC = timezone.utc


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(br.requests, "get", boom)
    monkeypatch.setattr(br.requests, "post", boom)


class _Resp:
    def __init__(self, payload, status=200):
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise br.requests.HTTPError(str(self.status_code))


class _Session:
    """Answers POSTs from a handler; records every call. Has no .get on purpose."""
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=True):
        assert allow_redirects is False, "the HTTP client must never follow a redirect by itself"
        self.calls.append((url, dict(data or {})))
        assert url.startswith("https://www.bidrl.com/api/")
        assert "Authorization" not in headers and "Cookie" not in headers, "logged-out only"
        ua = headers["User-Agent"].lower()
        assert "blackwhole" not in ua and "black-whole" not in ua and "surpluslens" not in ua
        assert "@" not in ua
        return self.handler(url, dict(data or {}))


def _lots(data):
    return [record_to_lot(r) for r in parse_items_page(data)[2]]


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_items_page_passes_the_contract():
    total, pages, records = parse_items_page(SOON)
    assert (total, pages, len(records)) == (6231, 260, 24)
    lots = [record_to_lot(r) for r in records]
    check_lots(lots, site="bidrl")
    first = lots[0]
    assert first.native_id == "193639/26193554" and first.title == "Clorex Disinfectant Wipes 3 Pack"
    assert first.bid_count == 21 and first.current_bid == 5.75 and first.opening_bid == 1.0
    assert (first.city, first.zip) == ("Anderson", "96007")
    assert first.native_category_id == "508"
    assert first.hero_image_url.startswith("https://d3ugkdpeq35ojy.cloudfront.net/auctionimages/193639/")
    assert first.status == "STA" and first.is_sold is False and first.currency_code == "USD"
    assert (first.asset_id, first.account_id, first.auction_id) == \
        synth_ids("bidrl", "193639/26193554", ordinal=19)
    assert first.account_id == -19
    assert first.raw["lot_url"] == "https://www.bidrl.com/auction/193639/item/26193554/"
    assert first.raw["buyer_premium"] == "13.000"            # per auction: kept, never a site constant
    assert len(json.dumps(first.raw).encode()) <= br.RAW_MAX_BYTES


def test_chair_search_passes_the_contract():
    chairs = _lots(CHAIR)
    check_lots(chairs, site="bidrl")
    assert len(chairs) == 60 and parse_items_page(CHAIR)[:2] == (139, 3)
    assert {l.raw["buyer_premium"] for l in chairs} == {"13.000", "15.000"}


def test_state_is_trimmed():
    assert SOON["items"][0]["state"] == "CA " and OPEN["state_abbreviation"] == "CA "
    assert {l.state for l in _lots(SOON) + _lots(CHAIR)} == {"CA"}
    assert record_to_lot(parse_item(OPEN)).state == "CA"


def test_facts_only_no_description_no_bidder_no_seller():
    for lot in _lots(SOON) + [record_to_lot(parse_item(OPEN)), record_to_lot(parse_item(CLOSED))]:
        assert lot.description == "" and lot.seller == "" and lot.high_bidder == 0
        blob = json.dumps(lot.raw).lower()
        for banned in ("description", "winner", "bidder", "user_name", "username", "address"):
            assert banned not in blob, banned


def test_fixtures_carry_no_bidder_names():
    for name in ("getitems_ending_soonest.json", "getitems_keyword_chair.json",
                 "itemdata_open.json", "itemdata_closed.json"):
        text = (FIX / name).read_text()
        for banned in ('"winner"', '"highbidder_username"', '"high_bidder"', '"bid_history"', '"user_name"'):
            assert banned not in text, (name, banned)


# ── time zone (tenant difference 3) ──────────────────────────────────────────

def test_end_is_end_time_minus_time_offset():
    rec = SOON["items"][0]
    # raw end_time 1798675200 read as unix would be Dec 31 00:00 UTC. The card
    # displays "Dec 30, 2026 06:00:00 PM" (Pacific) = 02:00 UTC on Dec 31.
    assert (rec["end_time"], rec["time_offset"]) == ("1798675200", -7200)
    assert rec["display_end_time"] == "Dec 30, 2026 06:00:00 PM"
    assert parse_end(rec) == datetime(2026, 12, 31, 2, 0, tzinfo=UTC)


def test_list_card_end_never_comes_from_a_zone_name():
    """A card names no zone (`timezone` is the offset again), so nothing is
    hardcoded: another offset moves the instant with it."""
    rec = copy.deepcopy(SOON["items"][0])
    assert rec["timezone"] == -7200 and br.TENANT.site_tz is None
    rec["time_offset"] = -3600
    assert parse_end(rec) == datetime(2026, 12, 31, 1, 0, tzinfo=UTC)


def test_lot_record_end_is_proved_by_its_own_zone():
    rec = parse_item(OPEN)
    assert rec["timezone"] == "America/Los_Angeles" and rec["time_offset"] == -7200
    assert rec["end_time_display"] == "Wed, Dec 30, 2026 at 06:16:30 pm  PT"
    assert parse_end(rec) == datetime(2026, 12, 31, 2, 16, 30, tzinfo=UTC)      # 6:16:30 pm PST
    # the site clock in the fixture set is real unix time (HTTP Date header in SOURCE.md)
    assert abs(float((FIX / "timesync.json").read_text())
               - datetime(2026, 12, 30, 20, 48, 13, tzinfo=UTC).timestamp()) < 2


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("time_offset"),                                   # no offset → can't read the epoch
    lambda r: r.update(time_offset="soon"),
    lambda r: r.update(time_offset=90000),
    lambda r: r.update(end_time=""),
    lambda r: r.update(end_time="abc"),
])
def test_end_time_fails_loud(mutate):
    rec = copy.deepcopy(SOON["items"][0])
    mutate(rec)
    with pytest.raises(ValueError):
        record_to_lot(rec)


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("timezone"),
    lambda r: r.update(timezone="Mars/Olympus"),
    lambda r: r.update(timezone="America/New_York"),                  # zone and display disagree
    lambda r: r.update(time_offset=0),                                # "it is UTC" → display disagrees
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
    lambda r: r.update(current_bid="0.00"),          # 4 bids and a zero price = garbled
    lambda r: r.update(bid_count="many"),
    lambda r: r.pop("bid_count"),
])
def test_price_fails_loud_never_zero(mutate):
    rec = copy.deepcopy(OPEN)                         # 4 bids, $1.50
    mutate(rec)
    with pytest.raises(ValueError):
        parse_price(rec)
    with pytest.raises(ValueError):
        record_to_lot(rec)


def test_no_bid_lot_reads_the_starting_bid():
    rec = copy.deepcopy(next(r for r in CHAIR["items"] if r["bid_count"] == "0"))
    assert rec["current_bid"] == "0.00" and parse_price(rec) == 1.0
    rec["starting_bid"] = None
    with pytest.raises(ValueError):
        parse_price(rec)


def test_bad_answers_fail_loud():
    with pytest.raises(ValueError):
        parse_items_page({"result": "error"})
    with pytest.raises(ValueError):
        parse_item({})                               # the site's answer for an unknown lot (HTTP 404)
    with pytest.raises(ValueError):
        lot_url("26193684")


# ── open / closed (tenant difference 1: no `closed` flag) ────────────────────

def test_no_closed_flag_anywhere():
    assert all("closed" not in r for r in SOON["items"] + CHAIR["items"])
    assert "closed" not in OPEN and "closed" not in CLOSED


def test_open_lot_record_is_live():
    rec = parse_item(OPEN)
    assert rec["bidding_status"] == "Open"
    assert int(rec["end_time"]) > rec["current_time"] + rec["time_offset"]
    s = record_to_snapshot(rec)
    assert (s.bid_count, s.current_bid, s.status) == (4, 1.5, "STA")


def test_closed_lot_snapshot_reads_the_final_bid():
    rec = parse_item(CLOSED)
    assert rec["bidding_status"] == "Closed"
    assert int(rec["end_time"]) <= rec["current_time"] + rec["time_offset"]     # the site script's rule
    s = record_to_snapshot(rec)
    assert (s.bid_count, s.current_bid, s.status) == (79, 20.25, "CLO")
    assert s.end_utc == datetime(2026, 12, 24, 19, 2, 26, tzinfo=UTC)           # 11:02:26 am PST
    lot = record_to_lot(rec)
    check_lots([lot], site="bidrl")
    assert lot.native_id == "193600/26187736" and lot.status == "CLO" and lot.is_sold is False
    assert (lot.city, lot.state, lot.zip) == ("Modesto", "CA", "95350")


def test_clock_past_the_end_closes_a_lot_still_marked_open():
    rec = copy.deepcopy(OPEN)
    rec["current_time"] = int(rec["end_time"]) - rec["time_offset"]             # server clock = real end
    assert record_to_snapshot(rec).status == "CLO"
    rec["current_time"] -= 1
    assert record_to_snapshot(rec).status == "STA"


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("bidding_status"),                # a lot record must say open or closed
    lambda r: r.update(bidding_status="Paused"),
    lambda r: r.update(current_time="soon"),
])
def test_lot_record_status_fails_loud(mutate):
    rec = copy.deepcopy(OPEN)
    mutate(rec)
    with pytest.raises(ValueError):
        record_to_snapshot(rec)


# ── adapter over a fake session ──────────────────────────────────────────────

def _site(url, form):
    if url == br.ITEMS_URL:
        return _Resp(CHAIR if form.get("filters[keyword]") else SOON)
    if url == br.ITEM_URL:
        rec = {"26193684": OPEN, "26187736": CLOSED}.get(form["item_id"])
        return _Resp(rec, 200) if rec else _Resp({}, 404)
    return _Resp("", 404)


def test_discover_pages_and_dedupes():
    s = _Session(_site)
    lots = list(BidrlAdapter(session=s, delay_s=0).discover(max_pages=2))
    check_lots(lots, site="bidrl")
    assert len(lots) == 24                                         # page 2 repeats page 1
    assert s.calls[0] == (br.ITEMS_URL, {"filters[page]": "1", "filters[perpage]": "60",
                                         "filters[allitems_sort]": "gc.end_time ASC"})
    assert [c[1]["filters[page]"] for c in s.calls] == ["1", "2"]


def test_discover_keyword_is_the_registered_scope():
    from deals.sites import SITES, discover_kwargs
    kw = discover_kwargs("bidrl")
    assert kw == {"search_text": "chair", "max_pages": 3} and SITES["bidrl"].watch_limit == 30
    s = _Session(_site)
    lots = list(BidrlAdapter(session=s, delay_s=0).discover(category_ids="", **kw))
    assert len(lots) == 60 and len(s.calls) == 3                   # 3 pages of 60 at most
    assert all(c[1]["filters[keyword]"] == "chair" for c in s.calls)


def test_keyword_search_is_not_sorted_so_end_before_never_stops_it_early():
    ends = [int(r["end_time"]) for r in CHAIR["items"]]
    assert ends != sorted(ends)                                    # the site's own order
    cutoff = datetime(2026, 12, 31, 3, 0, tzinfo=UTC)
    s = _Session(_site)
    early = list(BidrlAdapter(session=s, delay_s=0).discover(search_text="chair", end_before=cutoff))
    assert len(s.calls) == 3                                       # every page is read
    assert early and all(l.end_utc < cutoff for l in early)
    assert len(early) == sum(int(r["end_time"]) + 7200 < cutoff.timestamp() for r in CHAIR["items"])
    # the unfiltered sweep IS sorted (getitems_ending_soonest.json): there the cutoff ends it
    s = _Session(_site)
    assert list(BidrlAdapter(session=s, delay_s=0).discover(
        end_before=datetime(2026, 12, 31, 2, 1, tzinfo=UTC), max_pages=5))[0].native_id == "193639/26193554"
    assert len(s.calls) == 1


def test_discover_skips_a_bad_lot_and_keeps_the_rest(capsys):
    page = copy.deepcopy(SOON)
    page["items"][0]["current_bid"] = "garbled"
    page["total_pages"] = 1
    a = BidrlAdapter(session=_Session(lambda u, f: _Resp(page)), delay_s=0)
    lots = list(a.discover())
    assert len(lots) == 23 and "193639/26193554" not in {l.native_id for l in lots}
    assert "skipping bad bidrl lot 26193554" in capsys.readouterr().err


def test_refetch_open_closed_and_pulled(capsys):
    s = _Session(_site)
    a = BidrlAdapter(session=s, delay_s=0)
    open_ids = synth_ids("bidrl", "193639/26193684", ordinal=19)
    closed_ids = synth_ids("bidrl", "193600/26187736", ordinal=19)
    gone = record_to_lot(parse_item(OPEN)); gone.native_id = "193639/1"
    gone_ids = (7, -19, 0); gone.asset_id = 7
    a.remember([record_to_lot(parse_item(OPEN)), record_to_lot(parse_item(CLOSED)), gone])
    snaps = a.refetch([open_ids, closed_ids, gone_ids, (1, -19, 0)])
    assert set(snaps) == {lot_key(*open_ids), lot_key(*closed_ids)}   # 404 = no snapshot, never a fake one
    assert snaps[lot_key(*open_ids)].status == "STA" and snaps[lot_key(*open_ids)].current_bid == 1.5
    assert snaps[lot_key(*closed_ids)].status == "CLO" and snaps[lot_key(*closed_ids)].current_bid == 20.25
    calls = [c[1] for c in s.calls]
    assert len(calls) == 3 and all(c["track_opened"] == "0" for c in calls)   # unknown key: no request
    assert {"item_id": "26187736", "auction_id": "193600", "track_opened": "0"} in calls
    assert "bidrl 193639/1" in capsys.readouterr().err


def test_no_past_sales_route():
    """Tenant difference 2: BidRL has no /api/past_sales; the adapter has no call for it."""
    assert not hasattr(BidrlAdapter, "fetch_past_sales") and not hasattr(br, "PAST_SALES_URL")


@pytest.mark.parametrize("status", [401, 403, 429])
def test_block_status_stops_the_run(status):
    s = _Session(lambda u, f: _Resp("", status))
    a = BidrlAdapter(session=s, delay_s=0)
    with pytest.raises(RuntimeError, match="stopping"):
        list(a.discover())
    assert len(s.calls) == 1                         # no retry
    a.remember([record_to_lot(parse_item(OPEN))])
    with pytest.raises(RuntimeError, match="stopping"):
        a.refetch([synth_ids("bidrl", "193639/26193684", ordinal=19)])


def test_challenge_page_stops_the_run():
    s = _Session(lambda u, f: _Resp("<html><title>Just a moment...</title></html>"))
    with pytest.raises(RuntimeError, match="non-JSON"):
        list(BidrlAdapter(session=s, delay_s=0).discover())
    assert len(s.calls) == 1


def test_gallery_is_never_copied():
    assert BidrlAdapter(session=_Session(_site), delay_s=0).fetch_gallery(1, -19) == []


def test_real_transport_keeps_the_crawl_delay():
    assert br.DELAY_S == 5.0
    assert BidrlAdapter(delay_s=0).delay_s == 5.0    # no session = live: floor holds
    assert lot_url("193639/26193684") == "https://www.bidrl.com/auction/193639/item/26193684/"


def test_registered_on_with_a_unique_star():        # switched on 2026-12-30
    from deals import sites
    spec = sites.SITES["bidrl"]
    assert spec.ordinal == 19 and "bidrl" in sites.enabled_sites()
    assert (spec.classify, spec.archive, spec.relist) == (False, False, False)
    assert sites.star_key("bidrl", "193639/26193684") == "br:193639/26193684"
    assert sites.star_key_from_link("https://www.bidrl.com/auction/193639/item/26193684/") == \
        "br:193639/26193684"
    lot = record_to_lot(parse_item(OPEN))
    assert sites.lot_url(lot) == "https://www.bidrl.com/auction/193639/item/26193684/"
    assert "bidrl" not in __import__("deals.fees", fromlist=["x"]).SITE_BUYER_PREMIUM


# ── stress-test fixes (2026-12-30): what the stress file does not hold ────────

def test_a_redirect_is_a_refusal_and_is_never_followed():
    for code in (301, 302, 307, 308):
        s = _Session(lambda url, data, code=code: _Resp("", code))
        with pytest.raises(RuntimeError, match=str(code)):
            list(BidrlAdapter(session=s, delay_s=0).discover(max_pages=3))
        assert len(s.calls) == 1


def test_counts_and_offsets_are_ascii_whole_numbers():
    rec = SOON["items"][0]
    for bad in ("1_0", "１２", "²", "+3", "0x10", 3.0, "3 4"):
        with pytest.raises(ValueError):
            parse_price(dict(rec, bid_count=bad))
        with pytest.raises(ValueError):
            parse_end(dict(rec, time_offset=bad))
    for bad in ("١/٢", "1_0/2", "1/2\n"):
        with pytest.raises(ValueError):
            br.lot_url(bad)


def test_a_page_that_says_lots_and_lists_none_is_not_an_empty_answer():
    s = _Session(lambda url, data: _Resp({"items": [], "total": 140, "total_pages": 3}))
    with pytest.raises(ValueError, match="lists none"):
        list(BidrlAdapter(session=s, delay_s=0).discover(max_pages=3))
    assert len(s.calls) == 1
    s = _Session(lambda url, data: _Resp({"items": [], "total": 0, "total_pages": 0}))
    assert list(BidrlAdapter(session=s, delay_s=0).discover(max_pages=3)) == []     # fetched fine, 0 matches
