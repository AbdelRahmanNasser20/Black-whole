"""Mac.bid adapter — fixture-only. requests.get is monkeypatched to raise, so
any accidental fetch fails the test; the adapter's own transport is fed a fake
session that serves the saved payloads."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.macbid as mb
from deals.adapters.macbid import (MacbidAdapter, eastern_to_utc, gallery, item_to_lot,
                                   item_to_snapshot, parse_auction, parse_live, parse_locations,
                                   parse_lot_page, parse_summary, price_state, wanted)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/macbid")
SUMMARY = (FIX / "auction_summary.json").read_text()
LOTS = (FIX / "auction_lots.json").read_text()
PALLETS = (FIX / "auction_lots_pallets.json").read_text()
LIVE = (FIX / "live_lot.json").read_text()
LOCATIONS = (FIX / "locations.json").read_text()
LOT_PAGE = (FIX / "lot_page.html").read_text()
LOT_PAGE_CLOSED = (FIX / "lot_page_closed.html").read_text()

LIVE_LOT_ID = 69532760          # lot 1799R of auction 104763 — the one live record we saved


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(mb.requests, "get", boom)


def _live_for(item: dict, **over) -> dict:
    """The saved live record, re-pointed at another lot (tests only)."""
    live = json.loads(LIVE)
    live.update(lot_id=item["id"], lot_number=item["lot_number"], **over)
    return live


class _Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise mb.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by URL prefix; records every (url, headers)."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.calls = pages, status or {}, []

    @property
    def urls(self):
        return [u for u, _ in self.calls]

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        assert headers and headers["User-Agent"] == "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: no operator, no project
        assert "search" not in url and "auctionfeed" not in url, "Typesense / feed are out of bounds"
        for prefix, body in self.pages.items():
            if url.startswith(prefix):
                return _Resp(body, self.status.get(prefix, 200))
        return _Resp('{"message":"not found"}', 404)


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_summary_total_and_auctions():
    total, auctions = parse_summary(SUMMARY)
    assert total == 563 and len(auctions) == 10
    assert auctions[0]["auction_number"] == "EPL2612-11-P1" and auctions[0]["auction_type_id"] == 3
    with pytest.raises(ValueError):
        parse_summary('{"message":"Forbidden"}')
    with pytest.raises(ValueError):
        parse_summary("<html>Access denied</html>")


def test_locations_give_two_letter_states():
    locs = parse_locations(LOCATIONS)
    assert len(locs) == 92
    assert locs[16] == {"city": "Boardman", "state": "OH", "zip": "44512"}
    assert locs[58]["state"] == "NV" and locs[99]["state"] == "TX"
    assert all(len(l["state"]) in (0, 2) for l in locs.values())


def test_stamps_are_eastern_wall_clock_not_utc():
    # the list says 14:33:06 "Z"; the live record's real-UTC end is 19:33:06Z
    _, items = parse_auction(PALLETS)
    item = next(i for i in items if i["id"] == LIVE_LOT_ID)
    live = parse_live(LIVE)
    assert item["expected_close_date"] == "2026-12-10T14:33:06.000Z"
    assert eastern_to_utc(item["expected_close_date"], what="x", lot_id=1) \
        == datetime(2026, 12, 10, 19, 33, 6, tzinfo=timezone.utc) \
        == datetime.fromisoformat(live["end_time"].replace("Z", "+00:00"))
    # summer stamp → EDT (UTC-4)
    assert eastern_to_utc("2026-07-01T13:00:00.000Z", what="x", lot_id=1).hour == 17
    with pytest.raises(ValueError):
        eastern_to_utc(None, what="x", lot_id=1)
    with pytest.raises(ValueError):
        eastern_to_utc("soon", what="x", lot_id=1)


def test_open_lot_price_comes_from_the_live_record():
    auction, items = parse_auction(PALLETS)
    item = next(i for i in items if i["id"] == LIVE_LOT_ID)
    assert item["is_open"] == 1 and item["winning_bid_amount"] is None     # list has no live price
    lot = item_to_lot(item, auction, parse_locations(LOCATIONS), parse_live(LIVE))
    check_lots([lot], site="macbid")
    assert lot.native_id == "104763/1799R" and lot.title == "Pallet of Damaged Electronics"
    assert lot.current_bid == 305.0 and lot.bid_count == 81 and lot.status == "STA"
    assert lot.end_utc == datetime(2026, 12, 10, 19, 33, 6, tzinfo=timezone.utc)
    assert (lot.city, lot.state, lot.zip) == ("Monroeville", "PA", "15146")
    assert (lot.asset_id, lot.account_id, lot.auction_id) == synth_ids("macbid", "104763/1799R", ordinal=11)
    assert lot.account_id == -11 and lot.currency_code == "USD" and lot.is_sold is False
    assert lot.hero_image_url.startswith("https://media.mac.bid/")
    assert lot.raw["lot_id"] == LIVE_LOT_ID and lot.raw["is_pallet"] == 1
    assert len(json.dumps(lot.raw).encode()) <= mb.RAW_MAX_BYTES
    assert "bidder" not in json.dumps(lot.raw).replace("unique_bidders", "")   # no customer ids


def test_closed_lots_use_the_final_winning_bid():
    auction, items = parse_auction(PALLETS)
    closed = [item_to_lot(i, auction, parse_locations(LOCATIONS)) for i in items if not i["is_open"]]
    check_lots(closed, site="macbid")
    by = {l.native_id: l for l in closed}
    assert by["104763/2251V"].current_bid == 50.0 and by["104763/2251V"].bid_count == 24
    assert by["104763/4025S"].current_bid == 34.0
    assert all(l.status == "CLO" and l.is_sold for l in closed)
    # closed 13:29:10 Eastern = 18:29:10 UTC
    assert by["104763/2251V"].end_utc == datetime(2026, 12, 10, 18, 29, 10, tzinfo=timezone.utc)


def test_all_fixture_lots_map_with_a_live_record():
    locs = parse_locations(LOCATIONS)
    lots = []
    for payload in (LOTS, PALLETS):
        auction, items = parse_auction(payload)
        lots += [item_to_lot(i, auction, locs, _live_for(i) if i["is_open"] else None) for i in items]
    check_lots(lots, site="macbid")
    assert len(lots) == 34
    by = {l.native_id: l for l in lots}
    rug = by["104776/1114R"]
    assert rug.title == "WondRg Distressed Medallion Area Rug" and rug.native_category_name == "Rugs"
    assert (rug.city, rug.state) == ("Boardman", "OH") and rug.raw["retail_price"] == 99.99
    assert by["104776/1508R"].status == "CLO" and by["104776/1508R"].current_bid == 46.0   # instant win


@pytest.mark.parametrize("mutilate_live", [
    lambda l: l.pop("current_bid"),
    lambda l: l.update(current_bid=None),
    lambda l: l.update(current_bid=""),
    lambda l: l.update(current_bid="abc"),
    lambda l: l.update(current_bid="-5"),
    lambda l: l.update(lot_id=1),                 # a record for another lot is not a price
    lambda l: l.update(end_time=None),
    lambda l: l.update(total_bids="many"),
])
def test_open_lot_price_missing_or_garbled_fails_loud(mutilate_live):
    auction, items = parse_auction(PALLETS)
    item = next(i for i in items if i["id"] == LIVE_LOT_ID)
    live = parse_live(LIVE)
    mutilate_live(live)
    with pytest.raises(ValueError):
        item_to_lot(item, auction, {}, live)


def test_open_lot_without_live_record_fails_loud_even_with_a_stale_zero():
    auction, items = parse_auction(LOTS)
    stale = next(i for i in items if i["is_open"] and i["winning_bid_amount"] == 0)   # real record
    with pytest.raises(ValueError, match="live record"):
        item_to_lot(stale, auction, {})


@pytest.mark.parametrize("mutilate", [
    lambda i: i.update(winning_bid_amount=None),
    lambda i: i.update(winning_bid_amount="n/a"),
    lambda i: i.update(winning_bid_amount=0),     # 24 bids and a $0 final is not a price
    lambda i: i.update(closed_date=None, expected_close_date=None),
])
def test_closed_lot_price_missing_or_garbled_fails_loud(mutilate):
    auction, items = parse_auction(PALLETS)
    item = copy.deepcopy(next(i for i in items if i["lot_number"] == "2251V"))
    mutilate(item)
    with pytest.raises(ValueError):
        item_to_lot(item, auction, {})


def test_wanted_is_the_volume_bound():
    _, items = parse_auction(LOTS)
    _, pallets = parse_auction(PALLETS)
    assert sum(wanted(i) for i in items) == 6                      # retail >= $150, open
    assert sum(wanted(i, min_retail=0) for i in items) == 24       # every open lot
    assert sum(wanted(i) for i in pallets) == 7                    # open pallets (list retail is 0)
    assert sum(wanted(i, include_pallets=False) for i in pallets) == 0
    assert [i["lot_number"] for i in items if wanted(i, min_retail=0, categories={"furniture"})] \
        == ["2372R", "2382R"]
    assert [i["lot_number"] for i in items if wanted(i, min_retail=0, words=["floor", "jack"])] == ["3558R"]
    assert not any(wanted(i, min_retail=0) for i in items + pallets if not i["is_open"])


def test_lot_pages_open_and_closed():
    open_lot = parse_lot_page(LOT_PAGE)
    assert open_lot["id"] == LIVE_LOT_ID and open_lot["is_open"] == 1
    assert gallery(open_lot) == [open_lot["image_url"]]
    s = item_to_snapshot(open_lot, parse_live(LIVE))
    assert (s.bid_count, s.current_bid, s.status) == (81, 305.0, "STA")
    with pytest.raises(ValueError):
        item_to_snapshot(open_lot)                                 # open, no live record
    closed = parse_lot_page(LOT_PAGE_CLOSED)
    s = item_to_snapshot(closed)
    assert (s.bid_count, s.current_bid, s.status) == (24, 50.0, "CLO")
    assert (s.asset_id, s.account_id, s.auction_id) == synth_ids("macbid", "104763/2251V", ordinal=11)
    lot = item_to_lot(closed, None, parse_locations(LOCATIONS))    # auction comes from the page
    check_lots([lot], site="macbid")
    assert lot.state == "PA" and lot.raw["auction_number"] == "MV2612-10-P1"
    for bad in ("<html><body>Access denied</body></html>",
                '<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"activeLot":null}}}</script>',
                '<script id="__NEXT_DATA__" type="application/json">{not json}</script>'):
        with pytest.raises(ValueError):
            parse_lot_page(bad)


def test_live_record_closed_status():
    _, items = parse_auction(PALLETS)
    item = next(i for i in items if i["id"] == LIVE_LOT_ID)
    assert price_state(item, _live_for(item, status="CLOSED", is_open=False))[3] == "CLO"


def test_urls():
    assert mb.lot_url("104763/1799R") == "https://www.mac.bid/auction/104763/lot/1799R"
    for bad in ("1799R", "abc/1799R", "104763/"):
        with pytest.raises(ValueError):
            mb.lot_url(bad)
    assert mb.summary_url(2) == "https://api.macdiscount.com/auctionsummary?pg=2&ppg=50"
    assert mb.auction_url(104763, 3) == "https://api.macdiscount.com/auctions/104763?pg=3&ppg=50"
    assert mb.live_url("69532760") == "https://api.macdiscount.com/map-bid/ddb/lot/69532760"


# ── adapter (fake session) ───────────────────────────────────────────────────

def _one_auction_summary(auction_id: int) -> str:
    d = json.loads(SUMMARY)
    row = dict(d["data"][0], id=auction_id, location_id=25)
    return json.dumps({"data": [row], "pagination": {"pg": "1", "per_pg": "50", "total": 1}})


def _adapter(pages, status=None, **kw):
    s = _Session(pages, status)
    return MacbidAdapter(delay_s=0, session=s, **kw), s


def _pallet_pages():
    return {mb.locations_url(): LOCATIONS,
            f"{mb.API_URL}/auctionsummary": _one_auction_summary(104763),
            f"{mb.API_URL}/auctions/104763": PALLETS,
            mb.live_url(LIVE_LOT_ID): LIVE}


def test_discover_skips_a_lot_whose_live_record_is_gone():
    a, s = _adapter(_pallet_pages())                               # 7 open pallets, 1 live record, 6 × 404
    lots = list(a.discover())
    check_lots(lots, site="macbid")
    assert [l.native_id for l in lots] == ["104763/1799R"]
    assert sum("/map-bid/" in u for u in s.urls) == 7


def test_discover_yields_live_lot_and_sends_anonymous_only_to_the_live_route():
    pages = _pallet_pages()
    _, items = parse_auction(PALLETS)
    for i in items:
        if i["is_open"]:
            pages[mb.live_url(i["id"])] = json.dumps(_live_for(i))
    a, s = _adapter(pages)
    lots = list(a.discover())
    check_lots(lots, site="macbid")
    assert len(lots) == 7 and all(l.status == "STA" and l.state == "PA" for l in lots)
    live_calls = [(u, h) for u, h in s.calls if "/map-bid/ddb/lot/" in u]
    assert len(live_calls) == 7 and all(h.get("Authorization") == "anonymous" for _, h in live_calls)
    assert all("Authorization" not in h for u, h in s.calls if "/map-bid/" not in u)
    assert sum(u == mb.locations_url() for u in s.urls) == 1
    # closed lots never cost a live request
    closed_ids = {i["id"] for i in items if not i["is_open"]}
    assert not any(u.endswith(f"/{cid}") for cid in closed_ids for u, _ in live_calls)


def test_discover_max_lots_and_max_auctions_bound_the_requests():
    pages = _pallet_pages()
    _, items = parse_auction(PALLETS)
    for i in items:
        pages[mb.live_url(i["id"])] = json.dumps(_live_for(i))
    a, s = _adapter(pages)
    assert len(list(a.discover(max_lots=3))) == 3
    assert sum("/map-bid/" in u for u in s.urls) == 3
    a, s = _adapter(pages)
    assert list(a.discover(max_auctions=0)) == []
    assert not any("/auctions/" in u or "/map-bid/" in u for u in s.urls)
    a, s = _adapter(pages)
    assert list(a.discover(include_pallets=False)) == []           # list retail is 0 on pallets
    assert not any("/map-bid/" in u for u in s.urls)


def test_discover_skips_a_lot_with_a_garbled_live_price():
    pages = _pallet_pages()
    _, items = parse_auction(PALLETS)
    open_items = [i for i in items if i["is_open"]]
    for i in open_items:
        pages[mb.live_url(i["id"])] = json.dumps(_live_for(i))
    pages[mb.live_url(open_items[0]["id"])] = json.dumps(_live_for(open_items[0], current_bid=None))
    a, _ = _adapter(pages)
    lots = list(a.discover())
    assert len(lots) == 6 and open_items[0]["lot_number"] not in {l.native_id.split("/")[1] for l in lots}
    assert all(l.current_bid > 0 for l in lots)


@pytest.mark.parametrize("code", [401, 403, 429])
def test_discover_stops_on_block(code):
    a, _ = _adapter({mb.locations_url(): LOCATIONS}, {mb.locations_url(): code})
    with pytest.raises(RuntimeError, match=str(code)):
        list(a.discover())
    pages = _pallet_pages()
    a, _ = _adapter(pages, {mb.live_url(LIVE_LOT_ID): code})
    with pytest.raises(RuntimeError, match=str(code)):
        list(a.discover(search_text="damaged electronics"))


def test_refetch_uses_remembered_native_ids(make_lot):
    a, s = _adapter({mb.lot_url("104763/1799R"): LOT_PAGE, mb.lot_url("104763/2251V"): LOT_PAGE_CLOSED,
                     mb.live_url(LIVE_LOT_ID): LIVE})
    open_ids = synth_ids("macbid", "104763/1799R", ordinal=11)
    closed_ids = synth_ids("macbid", "104763/2251V", ordinal=11)
    assert a.refetch([open_ids]) == {}                             # unknown id → nothing, no request
    assert s.urls == []
    a.remember([make_lot(asset_id=i[0], account_id=i[1], auction_id=i[2], site="macbid", native_id=n)
                for i, n in ((open_ids, "104763/1799R"), (closed_ids, "104763/2251V"))])
    got = a.refetch([open_ids, closed_ids])
    assert (got[lot_key(*open_ids)].current_bid, got[lot_key(*open_ids)].status) == (305.0, "STA")
    assert (got[lot_key(*closed_ids)].current_bid, got[lot_key(*closed_ids)].status) == (50.0, "CLO")
    assert sum("/map-bid/" in u for u in s.urls) == 1              # the closed lot needs no live record
    assert a.fetch_gallery(open_ids[0], open_ids[1])[0].startswith("https://media.mac.bid/")


def test_registered_enabled_with_ordinal_11(make_lot):
    from deals.sites import SITES, enabled_sites, get_adapter, lot_url
    spec = SITES["macbid"]
    assert (spec.ordinal, spec.name, spec.enabled) == (11, "Mac.bid", True)
    assert "macbid" in enabled_sites() and isinstance(get_adapter("macbid"), MacbidAdapter)
    assert lot_url(make_lot(site="macbid", native_id="104763/1799R")) == \
        "https://www.mac.bid/auction/104763/lot/1799R"
    assert lot_url({"asset_id": 7, "account_id": -11, "auction_id": 0, "native_id": "104763/1799R"}) == \
        "https://www.mac.bid/auction/104763/lot/1799R"
