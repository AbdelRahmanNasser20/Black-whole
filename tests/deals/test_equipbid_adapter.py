"""Equip-Bid adapter — fixture-only. requests.get is monkeypatched to raise, so
any accidental fetch fails the test; the adapter's own transport is fed a fake
session that serves the saved pages."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.equipbid as eb
from deals import sites
from deals.adapters.equipbid import (EquipbidAdapter, item_to_lot, item_to_snapshot,
                                     parse_end_utc, parse_item_page, parse_items_page,
                                     parse_price, parse_status)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/equipbid")
LIST = (FIX / "item_list.html").read_text()
SEARCH = (FIX / "item_search_chair.html").read_text()
CLOSED = (FIX / "item_closed.html").read_text()
ITEM = (FIX / "item_page.html").read_text()
NO_PAYLOAD = (FIX / "item_list_no_payload.html").read_text()
MISSING = (FIX / "item_page_missing.html").read_text()


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(eb.requests, "get", boom)


def _json_ld(html: str, kind: str) -> dict:
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        d = json.loads(block)
        if d.get("@type") == kind:
            return d
    raise AssertionError(f"no {kind} JSON-LD in fixture")


class _Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise eb.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by exact URL; records every URL asked for."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.urls = pages, status or {}, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        assert headers and headers["User-Agent"] == "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: no operator, no project
        assert "/dashboard/" not in url and "/login" not in url, "robots.txt disallows it"
        return _Resp(self.pages[url], self.status.get(url, 200))


def _adapter(pages, status=None):
    s = _Session(pages, status)
    return EquipbidAdapter(delay_s=0, session=s), s


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_fixture_sizes_under_500kb():
    for f in FIX.rglob("*"):
        if f.is_file():
            assert f.stat().st_size < 500_000, f


def test_list_page_maps_to_lots():
    total, rows = parse_items_page(LIST)
    assert total == 11075 and len(rows) == 12
    lots = [item_to_lot(r) for r in rows]
    check_lots(lots, site="equipbid")
    first = lots[0]
    assert first.native_id == "1697733"
    assert first.title == "Veken Cat Water Fountain Stainless Steel 108oz C2"
    assert first.current_bid == 4.0 and first.bid_count == 4
    assert first.end_utc == datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
    assert (first.city, first.state) == ("Blue Springs", "MO")
    assert first.seller == "KC Market House"
    assert first.native_category_name == "Pet Supplies / Cat Supplies"
    assert first.status == "STA" and first.is_sold is False
    assert first.currency_code == "USD" and first.canonical_category == "other"
    assert (first.asset_id, first.account_id, first.auction_id) == synth_ids("equipbid", "1697733", ordinal=14)
    assert first.account_id == -14
    assert first.hero_image_url.startswith("https://d3uhivlqr3f1yq.cloudfront.net/")
    assert "<" not in first.description and first.description.startswith("Stainless steel cat water fountain")
    assert len(json.dumps(first.raw).encode()) <= eb.RAW_MAX_BYTES
    assert "sellerPhoneNumber" not in first.raw


def test_search_page_lots_states_and_zero_bid_price():
    total, rows = parse_items_page(SEARCH)
    assert total == 171 and len(rows) == 20
    lots = [item_to_lot(r) for r in rows]
    check_lots(lots, site="equipbid")
    assert {l.state for l in lots} <= {"MO", "KS", "NE"} and all(l.state for l in lots)
    by = {l.native_id: l for l in lots}
    no_bid = by["1694404"]                                   # 0 bids → bidAmount is the opening bid
    assert no_bid.bid_count == 0 and no_bid.current_bid == 1.0 and no_bid.opening_bid == 1.0
    table = by["1678882"]
    assert table.current_bid == 37.0 and table.bid_count == 23
    assert (table.city, table.state) == ("Wichita", "KS")


def test_price_agrees_with_json_ld():
    """The flight rows and the page's JSON-LD ItemList are the same items."""
    _, rows = parse_items_page(LIST)
    offers = {e["item"]["sku"]: e["item"]["offers"] for e in _json_ld(LIST, "ItemList")["itemListElement"]}
    assert len(offers) == len(rows)
    for r in rows:
        o = offers[str(r["id"])]
        assert float(o["price"]) == parse_price(r) and o["priceCurrency"] == "USD"


def test_closes_at_is_utc_not_local():
    """closesAt is naive. The item's JSON-LD carries the same instant with a Z,
    and the page renders it with a 'UTC' label."""
    item = parse_item_page(ITEM)
    assert item["closesAt"] == "2026-12-11T00:10:00"
    end = parse_end_utc(item)
    assert end == datetime(2026, 12, 11, 0, 10, tzinfo=timezone.utc)
    valid = _json_ld(ITEM, "Product")["offers"]["validThrough"]
    assert datetime.fromisoformat(valid.replace("Z", "+00:00")) == end
    assert "Closes Dec 11 at 12:10 AM UTC" in ITEM
    assert "closes December 10, 2026" in ITEM                # = 6:10 PM Central the day before


def test_closed_items_seven_digit_fraction_and_sold():
    total, rows = parse_items_page(CLOSED)
    assert len(rows) == 10
    lots = [item_to_lot(r) for r in rows]
    check_lots(lots, site="equipbid")
    shed = lots[0]
    assert rows[0]["closesAt"] == "2026-12-10T18:43:16.1618672"
    assert shed.end_utc == datetime(2026, 12, 10, 18, 43, 16, 161867, tzinfo=timezone.utc)
    assert shed.status == "CLO" and shed.is_sold is True
    assert shed.current_bid == 3301.0 and shed.bid_count == 86 and shed.state == "KS"


@pytest.mark.parametrize("mutilate", [
    lambda r: r.pop("bidAmount"),
    lambda r: r.update(bidAmount=None),
    lambda r: r.update(bidAmount="abc"),
    lambda r: r.update(bidAmount=""),
    lambda r: r.update(bidAmount=-5),
    lambda r: r.update(bidAmount=True),
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    _, rows = parse_items_page(LIST)
    row = dict(rows[0])
    mutilate(row)
    with pytest.raises(ValueError):
        item_to_lot(row)
    with pytest.raises(ValueError):
        item_to_snapshot(row)


@pytest.mark.parametrize("change", [
    {"closesAt": None}, {"closesAt": "soon"}, {"statusName": "Halted"},
    {"bidCount": None}, {"title": "  "}, {"id": None},
])
def test_other_required_fields_fail_loud(change):
    _, rows = parse_items_page(LIST)
    with pytest.raises(ValueError):
        item_to_lot(dict(rows[0], **change))


def test_status_tokens():
    assert parse_status({"statusName": "Active"}) == "STA"
    assert parse_status({"statusName": "ImpendingClose"}) == "STA"
    assert parse_status({"statusName": "Closed"}) == "CLO"
    with pytest.raises(ValueError):
        parse_status({"statusName": None})


def test_failed_pages_are_not_empty_results():
    with pytest.raises(ValueError):
        parse_items_page(NO_PAYLOAD)                         # initialData: null
    with pytest.raises(ValueError):
        parse_item_page(MISSING)                             # unknown id, HTTP 200, no item
    with pytest.raises(ValueError):
        parse_items_page("<html><body>Access denied</body></html>")


def test_urls():
    assert eb.items_url() == "https://www.equip-bid.com/item"
    assert eb.items_url(3) == "https://www.equip-bid.com/item?page=3"
    assert eb.items_url(1, "banquet chairs") == "https://www.equip-bid.com/item?searchText=banquet+chairs"
    assert eb.lot_url("1678882") == "https://www.equip-bid.com/item/lot-1678882"
    with pytest.raises(ValueError):
        eb.lot_url("lot-1678882")


def test_site_registered_enabled_with_ordinal_14():
    spec = sites.SITES["equipbid"]
    assert (spec.name, spec.ordinal, spec.enabled) == ("Equip-Bid", 14, True)
    assert "equipbid" in sites.enabled_sites()
    assert isinstance(spec.make_adapter(), EquipbidAdapter)
    lot = item_to_lot(parse_item_page(ITEM))
    assert sites.lot_url(lot) == "https://www.equip-bid.com/item/lot-1678882"
    assert sites.lot_url({"account_id": -14, "native_id": "1678882"}) == sites.lot_url(lot)
    assert len({s.ordinal for s in sites.SITES.values()}) == len(sites.SITES)


# ── adapter (fake session) ───────────────────────────────────────────────────

def test_discover_walks_pages_and_dedupes():
    # the 12-row fixture is a short page → the walk ends after page 1
    a, s = _adapter({f"{eb.BASE_URL}/item": LIST})
    lots = list(a.discover())
    check_lots(lots, site="equipbid")
    assert len(lots) == 12 and s.urls == [f"{eb.BASE_URL}/item"]


def test_discover_auction_cap(monkeypatch):
    monkeypatch.setattr(eb, "PAGE_SIZE", 20)                 # the fixture page counts as full
    a, s = _adapter({f"{eb.BASE_URL}/item": SEARCH, f"{eb.BASE_URL}/item?page=2": SEARCH})
    lots = list(a.discover(max_auctions=2, max_pages=5))
    check_lots(lots, site="equipbid")
    assert len({l.raw["auctionId"] for l in lots}) == 2
    assert 0 < len(lots) < 20
    assert s.urls == [f"{eb.BASE_URL}/item", f"{eb.BASE_URL}/item?page=2"]   # page 2 kept nothing → stop
    a, s = _adapter({f"{eb.BASE_URL}/item": SEARCH})
    assert len(list(a.discover(max_pages=1))) == 20 and len(s.urls) == 1


def test_discover_search_reads_one_page_only():
    a, s = _adapter({f"{eb.BASE_URL}/item?searchText=chair": SEARCH})
    lots = list(a.discover(search_text="chair", max_pages=60))
    assert len(lots) == 20 and s.urls == [f"{eb.BASE_URL}/item?searchText=chair"]


def test_discover_null_payload_one_retry_then_fails_loud():
    a, s = _adapter({f"{eb.BASE_URL}/item": NO_PAYLOAD})
    with pytest.raises(ValueError):
        list(a.discover())
    assert len(s.urls) == 2                                  # one retry, not a loop


def test_discover_end_before_filters():
    a, _ = _adapter({f"{eb.BASE_URL}/item": LIST})
    cutoff = datetime(2026, 12, 10, 23, 1, tzinfo=timezone.utc)
    lots = list(a.discover(end_before=cutoff))
    assert lots and all(l.end_utc < cutoff for l in lots) and len(lots) < 12


@pytest.mark.parametrize("code", [403, 429])
def test_discover_stops_on_block(code):
    a, _ = _adapter({f"{eb.BASE_URL}/item": LIST}, {f"{eb.BASE_URL}/item": code})
    with pytest.raises(RuntimeError, match=str(code)):
        list(a.discover())


def test_discover_stops_on_challenge_page():
    a, _ = _adapter({f"{eb.BASE_URL}/item": "<html><title>Vercel Security Checkpoint</title></html>"})
    with pytest.raises(RuntimeError, match="challenge"):
        list(a.discover())


def test_never_requests_a_disallowed_path():
    a, s = _adapter({})
    with pytest.raises(RuntimeError, match="robots"):
        a._get(f"{eb.BASE_URL}/dashboard/bids")
    assert s.urls == []


def test_refetch_uses_remembered_native_ids(make_lot):
    url = f"{eb.BASE_URL}/item/lot-1678882"
    a, s = _adapter({url: ITEM})
    ids = synth_ids("equipbid", "1678882", ordinal=14)
    stored = make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                      site="equipbid", native_id="1678882")
    assert a.refetch([ids]) == {}                            # unknown id → nothing, no request
    a.remember([stored])
    snap = a.refetch([ids])[lot_key(*ids)]
    assert (snap.bid_count, snap.current_bid, snap.status) == (23, 37.0, "STA")
    assert snap.end_utc == datetime(2026, 12, 11, 0, 10, tzinfo=timezone.utc)
    assert s.urls == [url]
    g = a.fetch_gallery(ids[0], ids[1])
    assert len(g) == 11 and g[0].startswith("https://d3uhivlqr3f1yq.cloudfront.net/")


def test_refetch_skips_a_missing_item(make_lot):
    url = f"{eb.BASE_URL}/item/lot-1678882"
    a, _ = _adapter({url: MISSING})
    ids = synth_ids("equipbid", "1678882", ordinal=14)
    a.remember([make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                         site="equipbid", native_id="1678882")])
    assert a.refetch([ids]) == {}
