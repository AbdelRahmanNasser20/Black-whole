"""K-BID adapter — fixture-only. requests.get is monkeypatched to raise, so any
accidental fetch fails the test; the adapter's own transport is fed a fake
session that serves the saved pages."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import deals.adapters.kbid as kb
from deals.adapters.kbid import (KbidAdapter, card_to_lot, lot_to_snapshot, parse_auction_list,
                                 parse_auction_page, parse_cards, parse_close, parse_lot_page,
                                 parse_price, parse_search_page)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/kbid")
LIST = (FIX / "auction_list.html").read_text()
AUCTION = (FIX / "auction_page.html").read_text()
TODAY = (FIX / "auction_page_today.html").read_text()
CLOSED = (FIX / "auction_page_closed.html").read_text()
SEARCH = (FIX / "search_page.html").read_text()
LOT = (FIX / "lot_page.html").read_text()
LOT_CLOSED = (FIX / "lot_page_closed.html").read_text()


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(kb.requests, "get", boom)


class _Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise kb.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by exact URL (longest prefix wins); records every URL."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.urls = pages, status or {}, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        assert headers and headers["User-Agent"] == "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: no operator, no project
        assert "/user/" not in url, "logged-out only"
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                return _Resp(self.pages[prefix], self.status.get(prefix, 200))
        return _Resp("", 404)


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_auction_page_lots_pass_the_contract():
    page = parse_auction_page(AUCTION)
    lots = [card_to_lot(c, page) for c in page["cards"]]
    check_lots(lots, site="kbid")
    assert len(lots) == 10 and page["total"] == 235
    assert page["next_url"] == "https://www.k-bid.com/auction/67826?&page=2"
    first = lots[0]
    assert first.native_id == "67826/0B"
    assert first.title.startswith('38.94 Carat Natural Diamond 18" Riviera Estate Necklace')
    assert first.current_bid == 10000.0 and first.bid_count == 1 and first.high_bidder == 39072
    assert first.raw["bid_count_exact"] is False            # cards show no bid count
    assert (first.seller, first.city, first.state, first.zip) == ("Auction House", "Edina", "MN", "55435")
    assert first.status == "STA" and first.has_reserve and first.reserve_not_met
    assert first.native_category_name == "Household & Estate > Jewelry"
    assert first.hero_image_url == "https://k-img.k-bid.com/67826/M_37327852.jpg?v=1796666066"
    assert (first.asset_id, first.account_id, first.auction_id) == synth_ids("kbid", "67826/0B", ordinal=12)
    assert first.account_id == -12
    assert len(json.dumps(first.raw).encode()) <= kb.RAW_MAX_BYTES


def test_close_time_is_central_converted_to_utc():
    page = parse_auction_page(AUCTION)
    lots = [card_to_lot(c, page) for c in page["cards"]]
    # "Wednesday 12/16/2026 06:00 pm CST", title="-06:00 UTC" → 00:00 UTC the next day
    assert lots[0].end_utc == datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
    assert lots[1].end_utc == datetime(2026, 12, 17, 0, 1, tzinfo=timezone.utc)   # lots close 1 min apart
    # lot page: "Wed, Dec 16, 2026 6:00pm CST" — same instant, zone from the abbreviation
    assert lot_to_snapshot(parse_lot_page(LOT)).end_utc == lots[0].end_utc


def test_parse_close_zones_and_no_zone_fails_loud():
    assert parse_close("07/01/2026", "06:00 pm", "CDT") == datetime(2026, 7, 1, 23, 0, tzinfo=timezone.utc)
    assert parse_close("07/01/2026", "06:00 pm", "CDT", "-05:00") == datetime(2026, 7, 1, 23, 0, tzinfo=timezone.utc)
    assert parse_close("Dec 9, 2026", "8:05pm", "MST") == datetime(2026, 12, 10, 3, 5, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        parse_close("12/16/2026", "06:00 pm")               # naive → never read as UTC
    with pytest.raises(ValueError):
        parse_close("12/16/2026", "06:00 pm", "XYZ")
    with pytest.raises(ValueError):
        parse_close("soon", "06:00 pm", "CST")


def test_closed_auction_statuses():
    page = parse_auction_page(CLOSED)
    lots = [card_to_lot(c, page) for c in page["cards"]]
    check_lots(lots, site="kbid")
    by = {l.native_id: l for l in lots}
    assert (page["seller"], page["city"], page["state"]) == ("Asset Liquidation Auctions", "Hutchinson", "MN")
    assert by["67529/1"].status == "RNM" and by["67529/1"].is_sold is False   # "Reserve Not Met"
    assert by["67529/1"].current_bid == 5600.0
    assert by["67529/2"].status == "CLO" and by["67529/2"].is_sold is True
    assert by["67529/2"].current_bid == 8699.0
    assert by["67529/1"].end_utc == datetime(2026, 12, 10, 2, 5, tzinfo=timezone.utc)


def test_search_card_carries_seller_and_city_and_no_bid_price():
    cards, next_url = parse_search_page(SEARCH)
    assert next_url is None and len(cards) == 1
    lot = card_to_lot(cards[0])
    check_lots([lot], site="kbid")
    assert lot.native_id == "67888/1257"
    assert (lot.seller, lot.city, lot.state, lot.zip) == ("Savage Surplus", "Savage", "MN", "")
    # "Be the First to Bid": 0 bids, price = the next required (opening) bid, not the shown $0.00
    assert lot.bid_count == 0 and lot.current_bid == 5.0 and lot.opening_bid == 5.0
    assert lot.has_reserve is False and lot.status == "STA"


def test_auction_list():
    auctions, next_url = parse_auction_list(LIST)
    assert len(auctions) == 10 and auctions[0]["auction_id"] == "67695"
    assert auctions[0]["title"] == "December 10th Equipment Auction - Council Bluffs, IA"
    assert next_url == "https://www.k-bid.com/auction/list?&page=2"


def test_lot_page_exact_bid_count_gallery_premium():
    rec = parse_lot_page(LOT)
    assert rec["native_id"] == "67826/0B" and rec["bid_count"] == 5 and rec["bid_count_exact"] is True
    assert rec["location"] == {"city": "Edina", "state": "MN", "zip": "55435"}
    assert rec["buyer_premium_pct"] == 15.0 and rec["buyer_premium_cap"] == "$1,500.00"
    assert len(rec["_gallery"]) >= 2 and all(u.startswith("https://k-img.k-bid.com/67826/") for u in rec["_gallery"])
    assert rec["description"].startswith("38.94 Carat Natural Diamond Tennis Necklace")
    lot = card_to_lot(rec)
    check_lots([lot], site="kbid")
    assert lot.bid_count == 5 and lot.current_bid == 10000.0 and lot.seller == "Auction House"
    assert len(json.dumps(lot.raw).encode()) <= kb.RAW_MAX_BYTES


def test_lot_page_snapshot_reads_final():
    s = lot_to_snapshot(parse_lot_page(LOT_CLOSED))
    assert (s.bid_count, s.current_bid, s.status) == (7, 5600.0, "RNM")
    assert s.end_utc == datetime(2026, 12, 10, 2, 5, tzinfo=timezone.utc)
    assert (s.asset_id, s.account_id, s.auction_id) == synth_ids("kbid", "67529/1", ordinal=12)
    live = lot_to_snapshot(parse_lot_page(LOT))
    assert (live.bid_count, live.current_bid, live.status) == (5, 10000.0, "STA")


@pytest.mark.parametrize("mutilate", [
    lambda c: c.update(current_bid_text=None),              # has a bidder, no current price
    lambda c: c.update(current_bid_text=""),
    lambda c: c.update(current_bid_text="$1O,000.00"),      # garbled
    lambda c: c.update(bid_count=0, high_bidder=0, next_bid_text=None),   # no bids, no opening price
    lambda c: c.update(current_bid_text="-$5.00"),
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    card = dict(parse_cards(AUCTION)[0])
    mutilate(card)
    with pytest.raises(ValueError):
        card_to_lot(card)


def test_price_markup_removed_from_page_fails_loud():
    broken = AUCTION.replace('id="lot_current_bid_lot_k-bid_67826_6792776">$10,000.00<',
                             'id="lot_current_bid_lot_k-bid_67826_6792776"><')
    assert broken != AUCTION
    card = parse_cards(broken)[0]
    with pytest.raises(ValueError):
        parse_price(card)


def test_missing_close_time_and_bid_count_fail_loud():
    card = dict(parse_cards(AUCTION)[0], close=None)
    with pytest.raises(ValueError):
        card_to_lot(card)
    with pytest.raises(ValueError):                         # no "N Bid(s)" → never bid_count 0
        parse_lot_page(LOT.replace("5 Bid(s)", ""))


def test_information_card_is_not_a_lot_and_today_close_resolves():
    # /auction/67695: card 1 is the auctioneer's "Information" notice — no link, no bid box.
    # The auction closes the same day, so cards say "Today<br/>06:16 pm CST" with no date.
    assert TODAY.count('<h4 id="itemTitle') == 4
    page = parse_auction_page(TODAY)
    assert len(page["cards"]) == 3 and page["auction_id"] == "67695"
    assert (page["city"], page["state"], page["zip"]) == ("Council Bluffs", "IA", "51501")
    fetched = datetime(2026, 12, 10, 18, 55, tzinfo=timezone.utc)       # 12:55 pm CST
    lots = [card_to_lot(c, page, now=fetched) for c in page["cards"]]
    check_lots(lots, site="kbid")
    assert lots[0].end_utc == datetime(2026, 12, 11, 0, 16, tzinfo=timezone.utc)
    assert lots[0].state == "IA" and lots[0].description == ""    # cards carry no description
    # "Today" is the SITE's date: 04:30 UTC on Dec 11 is still Dec 10 in CST
    late = datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc)
    assert card_to_lot(page["cards"][0], page, now=late).end_utc == lots[0].end_utc
    assert parse_close("Tomorrow", "06:16 pm", "CST", "-06:00", now=fetched) == \
        datetime(2026, 12, 12, 0, 16, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        parse_close("Today", "06:16 pm", now=fetched)       # still needs a zone


def test_block_page_fails_loud():
    for parse in (parse_auction_page, parse_search_page, parse_auction_list, parse_lot_page):
        with pytest.raises(ValueError):
            parse("<html><body>Access denied</body></html>")


def test_lot_url():
    assert kb.lot_url("67826/0B") == "https://www.k-bid.com/auction/67826/item/0B"
    assert kb.lot_url("67826/1 A") == "https://www.k-bid.com/auction/67826/item/1%20A"
    with pytest.raises(ValueError):
        kb.lot_url("0B")
    assert kb.search_url("banquet chairs") == \
        "https://www.k-bid.com/auction/search?search=submit&search_phrase_inline=banquet+chairs&search=Search"


# ── adapter (fake session) ───────────────────────────────────────────────────

def _adapter(pages, status=None, **kw):
    s = _Session(pages, status)
    return KbidAdapter(delay_s=0, session=s, **kw), s


def test_discover_is_bounded_by_max_auctions_and_max_lot_pages():
    a, s = _adapter({f"{kb.BASE_URL}/auction/list": LIST, f"{kb.BASE_URL}/auction/": AUCTION})
    lots = list(a.discover(max_auctions=2, max_lot_pages=1))
    check_lots(lots, site="kbid")
    assert len(lots) == 10                                  # the 2nd auction serves the same lots → deduped
    assert s.urls == [f"{kb.BASE_URL}/auction/list", f"{kb.BASE_URL}/auction/67695",
                      f"{kb.BASE_URL}/auction/67592"]
    assert all(l.state == "MN" for l in lots)


def test_discover_default_cap_follows_next_links():
    a, s = _adapter({f"{kb.BASE_URL}/auction/list": LIST, f"{kb.BASE_URL}/auction/": AUCTION})
    list(a.discover())
    assert len(s.urls) == 1 + kb.MAX_AUCTIONS * kb.MAX_LOT_PAGES      # 7 requests
    assert s.urls[2] == "https://www.k-bid.com/auction/67826?&page=2"  # the page's own Next link


def test_discover_search_text_and_end_before():
    a, s = _adapter({f"{kb.BASE_URL}/auction/search": SEARCH})
    lots = list(a.discover(search_text="banquet chairs"))
    assert [l.native_id for l in lots] == ["67888/1257"]
    assert s.urls == [kb.search_url("banquet chairs")]
    cutoff = lots[0].end_utc - timedelta(minutes=1)
    assert list(a.discover(search_text="banquet chairs", end_before=cutoff)) == []


@pytest.mark.parametrize("code", [403, 429])
def test_discover_stops_on_403_and_429(code):
    a, _ = _adapter({f"{kb.BASE_URL}/auction/list": LIST}, {f"{kb.BASE_URL}/auction/list": code})
    with pytest.raises(RuntimeError, match=str(code)):
        list(a.discover())


def test_refetch_uses_remembered_native_ids(make_lot):
    a, s = _adapter({f"{kb.BASE_URL}/auction/67529/item/1": LOT_CLOSED})
    ids = synth_ids("kbid", "67529/1", ordinal=12)
    stored = make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                      site="kbid", native_id="67529/1")
    assert a.refetch([ids]) == {}                           # unknown id → nothing, no request
    a.remember([stored])
    snap = a.refetch([ids])[lot_key(*ids)]
    assert snap.current_bid == 5600.0 and snap.bid_count == 7 and snap.status == "RNM"
    assert s.urls == [f"{kb.BASE_URL}/auction/67529/item/1"]
    assert a.fetch_gallery(ids[0], ids[1])[0].startswith("https://k-img.k-bid.com/67529/")
