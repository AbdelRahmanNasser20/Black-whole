"""Offline tests for the Maxanet adapter shared by Wisconsin Surplus and
USGovBid, against partials captured live 2026-10-09 on
bid.wisconsinsurplus.com (see recorder/sources/maxanet.py). No network —
polite_get is monkeypatched.

Tenants added 2026-12-30 parse their OWN search partial (fetch URL + time in
the first line of each `<tenant>_search_*.html` fixture).
"""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import requests

from recorder.models import Observation
from recorder.sources import base, maxanet
from recorder.sources.base import FURNITURE_TERMS, SourceFetchFailed
from recorder.sources.obenauf import ObenaufSource
from recorder.sources.restaurant_auction_company import RestaurantAuctionCompanySource
from recorder.sources.restaurant_equipment_bid import RestaurantEquipmentBidSource
from recorder.sources.usgovbid import USGovBidSource
from recorder.sources.wisconsin_surplus import WisconsinSurplusSource

FIXTURES = Path(__file__).parent / "fixtures" / "maxanet"


def _html(name: str) -> str:
    return (FIXTURES / name).read_text()


class _Resp:
    def __init__(self, text="", status_code=200, url="https://bid.example/Public", history=None):
        self.text = text
        self.status_code = status_code
        self.url = url
        self.history = history or []


def _router(*, search=None, past=None, detail=None, landing_status=200, search_status=200,
            calls=None):
    """search/past: html for Current/Past searches (same page every term)."""
    def fake(url, *, params=None, headers=None, session=None, **kw):
        if calls is not None:
            calls.append((url, dict(params or {}), session))
        if url.endswith("/Public"):
            return _Resp(_html("landing_redirect.html"), landing_status, url)
        if "GetGlobalSearchResults" in url:
            if search_status != 200:
                return _Resp("", search_status, url)
            filt = (params or {}).get("filter")
            body = past if filt == "Past" else search
            return _Resp(body if body is not None else _html("search_current_empty.html"), 200, url)
        if "AuctionItemDetail" in url:
            if detail is None:
                return _Resp(_html("landing_redirect.html"), 200,
                             "https://bid.example/Public/Error/NotFound")
            return _Resp(detail, 200, url)
        raise AssertionError(url)
    return fake


# --- parsers -----------------------------------------------------------

def test_parse_search_current_cards():
    items, pages, total = maxanet.parse_search(_html("search_current_chairs.html"))
    assert len(items) == 12 and pages == 1 and total == 44
    first = items[0]
    assert first["item_id"] == "15590736"
    assert first["title"] == "Lot of 60 Metal Folding Chairs with Cart"
    assert first["price"] == Decimal("165.00")
    assert first["price_label"] == "Current"
    assert first["auction_title"].endswith("Camp Douglas, WI")
    assert first["auction_token"] and first["item_token"]


def test_each_card_gets_its_own_auction_header():
    # One search page lists cards from several auctions. Every card used to get
    # the FIRST auction's header, so the wrong city and state (found 2026-12-30).
    items, _, _ = maxanet.parse_search(_html("search_current_chairs.html"))
    by_id = {i["item_id"]: i["auction_title"] for i in items}
    assert len(set(by_id.values())) == 5
    assert by_id[items[0]["item_id"]].endswith("Camp Douglas, WI")
    assert items[-1]["auction_title"].startswith("#26-1461 - Chippewa Valley Technical College")
    assert not any(t.startswith(("Auction", "Lot")) for t in by_id.values())


def test_parse_search_past_cards_are_final_and_sold():
    items, _, _ = maxanet.parse_search(_html("search_past_chairs.html"))
    assert items
    assert all(i["price_label"] == "Final" for i in items)
    assert items[0]["sold_label"] is True


def test_parse_search_empty():
    assert maxanet.parse_search(_html("search_current_empty.html"))[0] == []


def test_parse_detail():
    d = maxanet.parse_detail(_html("item_detail_15590736.html"))
    assert d["bid_count"] == 9
    assert d["price"] == Decimal("165.00")
    assert d["end_local"] == "2026-10-12 10:16:00 AM"
    assert maxanet.parse_detail(_html("landing_redirect.html")) is None


def test_dates_are_central_to_utc():
    # 10:16 CDT == 15:16 UTC
    want = datetime(2026, 10, 12, 15, 16, tzinfo=timezone.utc)
    assert maxanet.parse_auc_date("10/12/2026 10:16:00") == want
    assert maxanet.parse_enddate("2026-10-12 10:16:00 AM") == want


def test_city_state_from_auction_title():
    assert maxanet._city_state("#26-1410 - Wisconsin Dept. of Military Affairs - Camp Douglas, WI") \
        == ("Camp Douglas", "WI")
    assert maxanet._city_state("Monmouth County - Freehold, New Jersey") == ("Freehold", "NJ")
    assert maxanet._city_state("no location here") == (None, None)


def test_lot_id_roundtrip():
    lid = maxanet.lot_id_for("A+b/c==", "X/y+z==")
    assert maxanet.split_lot_id(lid) == ("A+b/c==", "X/y+z==")
    assert maxanet.split_lot_id("nope") is None


# --- discover() --------------------------------------------------------

def test_discover_returns_furniture_items(monkeypatch):
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_html("search_current_chairs.html"), calls=calls))
    obs = WisconsinSurplusSource().discover()
    assert len(obs) == 11                      # 12 cards, 11 match FURNITURE_TERMS
    for o in obs:
        assert isinstance(o, Observation)
        assert o.source == "wisconsin_surplus"
        assert maxanet.split_lot_id(o.source_lot_id)
        assert o.status == "active" or o.end_date <= datetime.now(timezone.utc)
        assert o.end_date is not None and o.end_date.tzinfo is not None
        for key in ("title", "city", "state", "category", "image_url", "url"):
            assert key in o.raw
        assert o.raw["url"].startswith("https://bid.wisconsinsurplus.com/Public/Auction/AuctionItemDetail")
        json.dumps(o.raw)
    # one session, warmed first, reused for every search
    assert calls[0][0].endswith("/Public")
    assert len({id(c[2]) for c in calls}) == 1
    searches = [c for c in calls if "GetGlobalSearchResults" in c[0]]
    assert {c[1]["search"] for c in searches} == set(FURNITURE_TERMS)
    assert all(c[1]["filter"] == "Current" for c in searches)


def test_discover_clean_zero_match_returns_empty(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_html("search_current_empty.html")))
    assert WisconsinSurplusSource().discover() == []


def test_discover_raises_when_landing_fails(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(landing_status=503))
    with pytest.raises(SourceFetchFailed):
        WisconsinSurplusSource().discover()


def test_discover_raises_when_every_search_fails(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(search_status=500))
    with pytest.raises(SourceFetchFailed):
        WisconsinSurplusSource().discover()


def test_discover_raises_when_session_lost(monkeypatch):
    """A search partial that 302s to the NotFound page (no session) is a
    failure, not a clean zero."""
    def fake(url, **kw):
        return _Resp(_html("landing_redirect.html"), 200, url)
    monkeypatch.setattr(maxanet, "polite_get", fake)
    with pytest.raises(SourceFetchFailed):
        WisconsinSurplusSource().discover()


def test_discover_raises_on_transport_error(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("down")
    monkeypatch.setattr(maxanet, "polite_get", boom)
    with pytest.raises(SourceFetchFailed):
        USGovBidSource().discover()


# --- poll() ------------------------------------------------------------

def _lot_id():
    items, _, _ = maxanet.parse_search(_html("search_current_chairs.html"))
    return maxanet.lot_id_for(items[0]["auction_token"], items[0]["item_token"])


def test_poll_reads_detail(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(detail=_html("item_detail_15590736.html")))
    obs = WisconsinSurplusSource().poll([{"source_lot_id": _lot_id(), "end_date": None}])
    assert len(obs) == 1
    o = obs[0]
    assert o.bid_count == 9
    assert o.current_bid == Decimal("165.00")
    assert o.end_date == datetime(2026, 10, 12, 15, 16, tzinfo=timezone.utc)
    assert o.raw["title"] == "Lot of 60 Metal Folding Chairs with Cart"


def test_poll_not_found_past_end_is_gone(monkeypatch):
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(detail=None, calls=calls))
    past = datetime.now(timezone.utc) - timedelta(days=1)
    obs = WisconsinSurplusSource().poll([{"source_lot_id": _lot_id(), "end_date": past}])
    assert [o.status for o in obs] == ["gone"]
    # re-warmed the session once before believing NotFound
    assert sum(1 for c in calls if c[0].endswith("/Public")) == 2


def test_poll_not_found_before_end_is_skipped(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(detail=None))
    future = datetime.now(timezone.utc) + timedelta(days=1)
    assert WisconsinSurplusSource().poll([{"source_lot_id": _lot_id(), "end_date": future}]) == []


def test_poll_malformed_lot_id_is_skipped(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router())
    assert WisconsinSurplusSource().poll([{"source_lot_id": "12345", "end_date": None}]) == []


# --- sold_sweep() ------------------------------------------------------

def test_sold_sweep_returns_closed_finals(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(past=_html("search_past_chairs.html")))
    obs = WisconsinSurplusSource().sold_sweep()
    assert obs
    assert all(o.status == "closed" for o in obs)
    assert all(o.raw["maxanet"]["price_label"] == "Final" for o in obs)


def test_sold_sweep_all_failed_is_empty(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(search_status=500))
    assert WisconsinSurplusSource().sold_sweep() == []


# --- tenants -----------------------------------------------------------

def test_tenants_bind_hosts():
    assert WisconsinSurplusSource().HOST == "https://bid.wisconsinsurplus.com"
    assert USGovBidSource().HOST == "https://bid.usgovbid.com"
    assert USGovBidSource.SOURCE == "usgovbid"


def test_usgovbid_crawl_delay_registered():
    assert base.host_interval("bid.usgovbid.com") >= 30.0
    assert base.host_interval("bid.wisconsinsurplus.com") == base.MIN_HOST_INTERVAL_SECONDS


def test_throttle_honours_host_interval(monkeypatch):
    slept = []
    clock = iter([100.0, 100.0, 105.0, 105.0])
    monkeypatch.setattr(base.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(base.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(base, "_last_request_at", {})
    base._throttle("bid.usgovbid.com")
    base._throttle("bid.usgovbid.com")
    assert slept == [pytest.approx(25.0)]


# --- tenants added 2026-12-30 (each against its own partial) -----------

def test_restaurant_equipment_bid_discover_parses_own_fixture(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(
        search=_html("restaurant_equipment_bid_search_current_chairs.html")))
    src = RestaurantEquipmentBidSource()
    assert src.SOURCE == "restaurant_equipment_bid"
    assert src.HOST == "https://bid.restaurantequipment.bid"
    obs = src.discover()
    assert len(obs) == 4                       # 6 cards, 4 match FURNITURE_TERMS ("Chair" singular does not)
    o = obs[0]
    assert o.source == "restaurant_equipment_bid"
    assert o.source_lot_id == "diG+YQ6CZHScZwhYJCtKUQ==|EHiIOUW8tYFtyhbwzBTIGA=="
    assert o.raw["title"] == "Folding Chairs And Ladder - Lot of 4"
    assert o.raw["maxanet"]["item_id"] == "49332791"
    assert o.raw["maxanet"]["lot_number"] == "BDTCDA045"
    assert (o.raw["city"], o.raw["state"]) == ("Fort Worth", "TX")
    assert o.raw["url"].startswith("https://bid.restaurantequipment.bid/Public/Auction/AuctionItemDetail")
    assert o.current_bid == Decimal("60.00")
    # card says 01/04/2027 10:40:00, platform zone America/Chicago (CST) → 16:40 UTC
    assert o.end_date == datetime(2027, 1, 4, 16, 40, tzinfo=timezone.utc)
    json.dumps(o.raw)


def test_restaurant_auction_company_sold_sweep_parses_own_fixture(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(
        past=_html("restaurant_auction_company_search_past_chairs.html")))
    src = RestaurantAuctionCompanySource()
    assert src.SOURCE == "restaurant_auction_company"
    assert src.HOST == "https://bid.restaurantauctioncompany.com"
    obs = src.sold_sweep()
    assert len(obs) == 8
    assert all(o.status == "closed" and o.source == "restaurant_auction_company" for o in obs)
    o = obs[0]
    assert o.source_lot_id == "BOsMqkexM6mYNZHuv4sWcA==|aUG8iEtb4bP9X0Ekhvlj1A=="
    assert o.raw["title"] == "Wood High Chairs(X2)"
    assert o.raw["maxanet"]["item_id"] == "49395067"
    assert o.raw["maxanet"]["lot_number"] == "Lot - 130F"
    assert o.raw["maxanet"]["price_label"] == "Final" and o.raw["maxanet"]["sold_label"] is True
    assert o.current_bid == Decimal("31.00")
    assert o.end_date is None                  # Past cards carry no dates; poll() records the close
    assert o.raw["url"].startswith("https://bid.restaurantauctioncompany.com/Public/Auction/AuctionItemDetail")


def test_restaurant_auction_company_discover_clean_zero(monkeypatch):
    """0 current matches at probe time (2026-12-30): a clean [] — not a failure."""
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_html("search_current_empty.html")))
    assert RestaurantAuctionCompanySource().discover() == []


def test_new_tenants_keep_the_one_second_floor():
    # no Crawl-delay on either tenant's robots.txt (marketing host; bid host has none)
    for host in ("bid.restaurantequipment.bid", "bid.restaurantauctioncompany.com"):
        assert base.host_interval(host) == base.MIN_HOST_INTERVAL_SECONDS


# --- Obenauf: cards with no item title (fixtures fetched 2026-12-30) ----

OBENAUF_LOT = "lJTbHgjOmZMnWRVEJNRnFw==|MJAchSANzbbeDRbCKZ64EQ=="


def test_obenauf_cards_carry_no_title_and_the_base_rule_drops_them(monkeypatch):
    """The reason the first probe dropped this tenant: the card (and the
    detail page) has an empty title, so the title filter matches nothing."""
    items, pages, total = maxanet.parse_search(_html("obenauf_search_current_chairs.html"))
    assert len(items) == 3 and pages == 1 and total == 3
    assert [i["title"] for i in items] == ["", "", ""]
    assert [i["lot_number"] for i in items] == ["122.014", "148.03", "146.01"]

    class PlainTenant(maxanet.MaxanetSource):
        HOST = "https://bid.example"
        SOURCE = "plain"

    monkeypatch.setattr(maxanet, "polite_get", _router(search=_html("obenauf_search_current_chairs.html")))
    assert PlainTenant().discover() == []


def test_obenauf_discover_keeps_untitled_search_matches(monkeypatch):
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(
        search=_html("obenauf_search_current_chairs.html"), calls=calls))
    src = ObenaufSource()
    assert src.SOURCE == "obenauf"
    assert src.HOST == "https://bid.obenaufauctionsonline.com"
    obs = src.discover()
    assert len(obs) == 3
    o = obs[0]
    assert o.source == "obenauf"
    assert o.source_lot_id == OBENAUF_LOT
    assert o.status == "active"
    assert o.raw["title"] == ""                # nothing on the card; poll() fills it
    assert o.raw["maxanet"]["item_id"] == "15020731"
    assert o.raw["maxanet"]["lot_number"] == "122.014"
    assert o.raw["maxanet"]["auction_title"].startswith("#122.27 -")
    assert o.raw["url"].startswith("https://bid.obenaufauctionsonline.com/Public/Auction/AuctionItemDetail")
    assert o.current_bid == Decimal("5.00")
    # card says 01/06/2027 09:49:00, platform zone America/Chicago (CST) → 15:49 UTC
    assert o.end_date == datetime(2027, 1, 6, 15, 49, tzinfo=timezone.utc)
    json.dumps(o.raw)
    # request cost: the landing page + one search per term, no detail read
    assert len(calls) == 1 + len(FURNITURE_TERMS)
    assert not any("AuctionItemDetail" in c[0] for c in calls)


def test_obenauf_poll_takes_the_title_from_the_description(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(detail=_html("obenauf_item_detail_15020731.html")))
    obs = ObenaufSource().poll([{"source_lot_id": OBENAUF_LOT, "end_date": None}])
    assert len(obs) == 1
    o = obs[0]
    assert o.raw["title"] == ("National Public Seating, Chair Cart, 1,320 lb capacity, 67”L x 33 ½”w x 70”h, "
                              "for 84 Chairs model# 84-60 or 9DZD7, not sure if any parts are missing, "
                              "maybe subjected to rust (Z-R#0 Rack)")
    assert o.raw["maxanet"]["title"] == ""     # the payload stays as the page gave it
    assert o.raw["maxanet"]["description_html"].startswith("<p>National Public Seating")
    assert o.bid_count == 1
    assert o.current_bid == Decimal("5.00")
    assert o.status == "active"
    # detail says 2027-01-06 9:49:00 AM — the same close the card gave
    assert o.end_date == datetime(2027, 1, 6, 15, 49, tzinfo=timezone.utc)


def test_obenauf_sold_sweep_keeps_untitled_finals(monkeypatch):
    monkeypatch.setattr(maxanet, "polite_get", _router(past=_html("obenauf_search_past_chairs.html")))
    obs = ObenaufSource().sold_sweep()
    assert len(obs) == 6
    assert all(o.status == "closed" and o.source == "obenauf" and o.end_date is None for o in obs)
    assert [o.current_bid for o in obs] == [Decimal(p) for p in ("47.00", "0.00", "26.00", "0.00", "7.50", "42.00")]
    assert obs[0].source_lot_id == "9by1r6AqWvXjYmeUZs6qug==|/x+i9EgFMbWtTQ7640g5aQ=="
    assert obs[0].raw["maxanet"]["price_label"] == "Final" and obs[0].raw["maxanet"]["sold_label"] is True


def test_obenauf_still_filters_a_card_that_has_a_title(monkeypatch):
    """The switch covers untitled cards only — scope stays FURNITURE_TERMS."""
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_html("search_current_chairs.html")))
    assert len(ObenaufSource().discover()) == 11       # 12 titled cards, 11 match


def test_existing_tenant_fixture_parses_exactly_as_before(monkeypatch):
    """Guard: the untitled-card switch is off everywhere else, and an
    existing tenant's observations are the title-filtered cards, untouched."""
    for cls in (WisconsinSurplusSource, USGovBidSource, RestaurantEquipmentBidSource,
                RestaurantAuctionCompanySource):
        assert cls.KEEP_UNTITLED_CARDS is False
    assert ObenaufSource.KEEP_UNTITLED_CARDS is True
    html = _html("search_current_chairs.html")
    want = [i for i in maxanet.parse_search(html)[0]
            if maxanet._is_furniture_text(f"{i['title'] or ''} {i['lot_number'] or ''}")]
    monkeypatch.setattr(maxanet, "polite_get", _router(search=html))
    obs = WisconsinSurplusSource().discover()
    assert [o.raw["maxanet"] for o in obs] == [maxanet._jsonable(i) for i in want]
    assert [o.raw["title"] for o in obs] == [i["title"] for i in want]
    assert len(obs) == 11


def test_obenauf_keeps_the_one_second_floor():
    assert base.host_interval("bid.obenaufauctionsonline.com") == base.MIN_HOST_INTERVAL_SECONDS
