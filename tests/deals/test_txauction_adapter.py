"""TXAuction adapter — fixture-only. requests.get is monkeypatched to raise, so
any accidental fetch fails the test; the adapter's own transport is fed a fake
session that serves the saved pages."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.txauction as tx
from deals.adapters.txauction import (TXAuctionAdapter, card_to_lot, derive_title,
                                      extract_apollo_state, lot_to_snapshot, parse_auction_index,
                                      parse_catalog_page, parse_lot_page, parse_price,
                                      parse_search_page)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/txauction")
SEARCH = (FIX / "search_page.html").read_text()
SEARCH_SEATING = (FIX / "search_page_seating.html").read_text()
AUCTIONS = (FIX / "auctions_index.html").read_text()
CATALOG = (FIX / "catalog_page.html").read_text()
LOT = (FIX / "lot_page.html").read_text()
# robots.txt, read 2026-12-30 (fixtures/txauction/probe/robots_2026-12-30.txt)
ROBOTS_DISALLOWED = re.compile(r"/api|/asset|/admin|[?&](search|filter|sort|pageSize)|_(search|filter|sort|page_size)")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(tx.requests, "get", boom)


class _Resp:
    def __init__(self, text, status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise tx.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by URL; records every URL asked for."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.urls = pages, status or {}, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.urls.append(url)
        assert allow_redirects is False, "the adapter follows a redirect itself, at its own pace"
        ua = headers["User-Agent"]
        assert "BLACKWHOLE" not in ua and "@" not in ua, "no name, email or project in a header"
        assert not ROBOTS_DISALLOWED.search(url), f"robots.txt disallows {url}"
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                return _Resp(self.pages[prefix], self.status.get(prefix, 200))
        raise AssertionError(f"unexpected request {url}")


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_extract_apollo_state_and_absent_page_fails_loud():
    state = extract_apollo_state(LOT)
    assert "ROOT_QUERY" in state and "AuctionLot.57702" in state
    with pytest.raises(ValueError):
        extract_apollo_state("<html><body>Access denied</body></html>")
    with pytest.raises(ValueError):
        extract_apollo_state("<script>window.__APOLLO_STATE__ = {not json}; </script>")


def test_search_page_total_and_cards():
    total, cards = parse_search_page(SEARCH)
    assert total == 1 and [c["auction_lot_id"] for c in cards] == ["60733"]
    assert cards[0]["auction"]["title"] == "U.S. Marshals Service Art Auction"
    total, cards = parse_search_page(SEARCH_SEATING)
    assert total == 2 and len(cards) == 2


def test_auction_index_gives_two_letter_locations():
    idx = parse_auction_index(AUCTIONS)
    assert len(idx) == 20
    a = idx["31534"]
    assert (a["city"], a["state"], a["zip"], a["status"]) == ("Pflugerville", "TX", "78660", 200)
    assert all(v["state"] in ("TX", "") for v in idx.values())


def test_lot_page_gallery_location_and_text():
    lot = parse_lot_page(LOT)
    assert lot["auction_lot_id"] == "57702" and lot["auction_id"] == "31431"
    assert lot["_location"] == {"city": "Austin", "state": "TX", "zip": "78741"}
    assert len(lot["_gallery"]) == 2 and all("/large/" in u for u in lot["_gallery"])
    assert lot["winning_bidder"]["user_display"] == "f****r"


def test_derive_title_first_sentence_never_empty():
    assert derive_title("(500) MTS Seating Omega Stacker event chairs. Dimensions: Front to back: 22.5”", "11") \
        == "(500) MTS Seating Omega Stacker event chairs"
    assert derive_title("<p>ARTWORK: oil on canvas, no date. Signed.</p>", "4") == "ARTWORK: oil on canvas, no date"
    long = "word " * 80
    t = derive_title(long, "1")
    assert len(t) <= 140 and t.endswith("…")
    assert derive_title("", "11") == "Lot 11"
    assert derive_title(None, None) == "TXAuction lot"


def test_price_is_winning_bid_with_bids_else_starting_bid():
    lot = parse_lot_page(LOT)
    assert parse_price(lot) == 5645.0                       # 682 bids → winning bid
    assert parse_price({"auction_lot_id": "1", "bid_count": 0, "winning_bid_amount": None,
                        "starting_bid": 170}) == 170.0


@pytest.mark.parametrize("mutilate", [
    lambda c: c.update(starting_bid=None),                  # 0 bids, no opening price
    lambda c: c.update(starting_bid="abc"),
    lambda c: c.update(bid_count=3, winning_bid_amount=None),  # bids but no current price
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    _, cards = parse_search_page(SEARCH)
    card = dict(cards[0])
    mutilate(card)
    with pytest.raises(ValueError):
        card_to_lot(card)


def test_missing_end_time_fails_loud():
    _, cards = parse_search_page(SEARCH)
    card = dict(cards[0], end_time=None)
    with pytest.raises(ValueError):
        card_to_lot(card)


def test_catalog_chair_lots_map_to_lots():
    lots = [card_to_lot(c) for c in parse_catalog_page(CATALOG)]
    check_lots(lots, site="txauction")
    assert len(lots) == 11
    by = {l.native_id: l for l in lots}
    big = by["31431/57702"]
    assert big.title == "(500) MTS Seating Omega Stacker event chairs"
    assert big.current_bid == 5645.0 and big.bid_count == 682 and big.opening_bid == 10.0
    assert big.status == "CLO" and big.is_sold is True
    assert (big.city, big.state, big.zip) == ("Austin", "TX", "78741")   # from the catalog's auction
    assert big.end_utc == datetime(2026, 8, 14, 16, 58, tzinfo=timezone.utc)
    assert (big.asset_id, big.account_id, big.auction_id) == synth_ids("txauction", "31431/57702", ordinal=10)
    assert big.account_id == -10
    assert by["31431/57700"].current_bid == 350.0           # sibling "(50) …" lot
    assert big.hero_image_url.startswith("https://d3j17a2r8lnfte.cloudfront.net/")
    assert len(json.dumps(big.raw).encode()) <= tx.RAW_MAX_BYTES


def test_search_card_live_lot_uses_auction_location():
    total, cards = parse_search_page(SEARCH)
    lot = card_to_lot(cards[0], parse_auction_index(AUCTIONS))
    check_lots([lot], site="txauction")
    assert lot.status == "STA" and lot.bid_count == 0 and lot.current_bid == 170.0
    assert (lot.city, lot.state) == ("Pflugerville", "TX")
    assert lot.seller == "Eastern District of Pennsylvania"
    assert lot.canonical_category == "other"


def test_status_tokens():
    assert tx._status({"auction_lot_status": 100, "is_past_end_time": False}) == "STA"
    assert tx._status({"auction_lot_status": 100, "is_past_end_time": True}) == "CLO"
    assert tx._status({"auction_lot_status": 200}) == "CLO"
    assert tx._status({"auction_lot_status": 200, "is_no_sale": True}) == "RNM"


def test_lot_page_snapshot_reads_final():
    s = lot_to_snapshot(parse_lot_page(LOT))
    assert (s.bid_count, s.current_bid, s.status) == (682, 5645.0, "CLO")
    assert (s.asset_id, s.account_id, s.auction_id) == synth_ids("txauction", "31431/57702", ordinal=10)


def test_lot_url():
    assert tx.lot_url("31431/57702") == "https://www.txauction.com/auctions/31431/lot/57702"
    with pytest.raises(ValueError):
        tx.lot_url("57702")
    assert not hasattr(tx, "search_url")                   # no code builds a search URL any more


# ── adapter (fake session) ───────────────────────────────────────────────────

def _adapter(pages, status=None):
    s = _Session(pages, status)
    return TXAuctionAdapter(delay_s=0, session=s), s


def test_discover_reads_locations_once_and_dedupes():
    a, s = _adapter({f"{tx.BASE_URL}/auctions": AUCTIONS, f"{tx.BASE_URL}/auctions/": CATALOG})
    lots = list(a.discover(max_auctions=2, max_lot_pages=2))   # same catalog served twice → each lot once
    check_lots(lots, site="txauction")
    assert len(lots) == 11 and "31431/57702" in {l.native_id for l in lots}   # every lot: no keyword filter
    assert s.urls == [f"{tx.BASE_URL}/auctions", f"{tx.BASE_URL}/auctions/31487",
                      f"{tx.BASE_URL}/auctions/31543"]      # the index once, then the 2 soonest catalogs
    assert lots[0].state == "TX"


def test_discover_stops_on_403():
    a, _ = _adapter({f"{tx.BASE_URL}/auctions": AUCTIONS}, {f"{tx.BASE_URL}/auctions": 403})
    with pytest.raises(RuntimeError, match="403"):
        list(a.discover())


def test_refetch_uses_remembered_native_ids(make_lot):
    a, s = _adapter({f"{tx.BASE_URL}/auctions/31431/lot/57702": LOT})
    ids = synth_ids("txauction", "31431/57702", ordinal=10)
    stored = make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                      site="txauction", native_id="31431/57702")
    assert a.refetch([ids]) == {}                         # unknown id → nothing, no request
    a.remember([stored])
    got = a.refetch([ids])
    snap = got[lot_key(*ids)]
    assert snap.current_bid == 5645.0 and snap.status == "CLO"
    assert s.urls == [f"{tx.BASE_URL}/auctions/31431/lot/57702"]
    assert a.fetch_gallery(ids[0], ids[1])[0].startswith("https://d3j17a2r8lnfte.cloudfront.net/")


def test_discover_never_requests_a_search_filter_sort_or_pagesize_url():
    """robots.txt (read 2026-12-30) disallows them; the daily job's own budget is used."""
    from deals import sites
    a, s = _adapter({f"{tx.BASE_URL}/auctions": AUCTIONS, f"{tx.BASE_URL}/auctions/": CATALOG})
    kw = sites.discover_kwargs("txauction")
    assert kw == {"max_auctions": 3, "max_lot_pages": 2}
    list(a.discover(search_text="chair", **kw))             # even with a keyword: filtered here, never sent
    assert len(s.urls) == 4 and not any(re.search(r"search=|filter=|sort=|pageSize=", u) for u in s.urls)
    assert all(u == f"{tx.BASE_URL}/auctions" or re.fullmatch(rf"{tx.BASE_URL}/auctions/\d+(\?page=\d+)?", u)
               for u in s.urls)


def test_a_time_without_an_offset_is_central_time_in_both_seasons():
    # companyInfo.timezone on the site = "US/Central" (fixtures/txauction/probe/sample.html)
    assert '"timezone":"US/Central"' in (FIX / "probe" / "sample.html").read_text()
    assert tx.TENANT.tz == "America/Chicago"
    end = tx.asw.end_utc
    assert end({"end_time": "2027-01-13T10:00:00"}, tx.TENANT.tz) == datetime(2027, 1, 13, 16, 0, tzinfo=timezone.utc)   # CST
    assert end({"end_time": "2026-07-01T10:00:00"}, tx.TENANT.tz) == datetime(2026, 7, 1, 15, 0, tzinfo=timezone.utc)    # CDT
    assert end({"end_time": "2026-07-01T15:00:00.000Z"}, tx.TENANT.tz) == datetime(2026, 7, 1, 15, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="does not exist"):   # 8 March 2026: 02:00 → 03:00
        end({"end_time": "2026-03-08T02:30:00"}, tx.TENANT.tz)
