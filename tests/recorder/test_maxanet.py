"""Offline tests for the Maxanet adapter shared by Wisconsin Surplus and
USGovBid, against partials captured live 2026-10-09 on
bid.wisconsinsurplus.com (see recorder/sources/maxanet.py). No network —
polite_get is monkeypatched.

Tenants added 2026-12-30 parse their OWN search partial (fetch URL + time in
the first line of each `<tenant>_search_*.html` fixture).
"""
import json
import re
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


_COUNT_LINE = re.compile(r"(Showing\s*(?:&nbsp;|\s)*)([\d,]+)(\s*-\s*)[\d,]+(\s*of\s*[\d,]+(?:&nbsp;|\s)*entries)")
_PAGER = '<input type="hidden" id="Pager_TotalPages" value="1" />'


def as_served(html: str) -> str:
    """A search fixture as the site would serve a page with the cards it holds.

    The adapter checks a result page against its own count line (one card per
    entry of "Showing A - B of N"). Most search fixtures are TRIMMED by hand
    (the first comment of each December file says which cards were cut; the
    two October Wisconsin captures keep 12 of 44 and 10 of 100 cards and lost
    the pager block after the list), so their count line no longer matches
    their cards. This sets "B" to the cards kept — "N" stays — and gives the
    October captures the pager input every untouched capture has. The file
    on disk is not changed; `obenauf_search_current_chairs.html` is untouched
    and passes as it is."""
    cards = html.count('<div class="bg-white border')
    if not _COUNT_LINE.search(html):          # the "No Data Available" page has no count line
        return html
    html = _COUNT_LINE.sub(lambda m: f"{m[1]}{m[2]}{m[3]}{int(m[2]) + cards - 1}{m[4]}", html)
    return html if 'id="Pager_TotalPages"' in html else html + _PAGER


def _html(name: str) -> str:
    html = (FIXTURES / name).read_text()
    return as_served(html) if "_search_" in name or name.startswith("search_") else html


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
    # 6 cards, all in scope. Before 2026-12-30 the substring filter dropped the two singular
    # titles: "Woven Armchair Patio Chair, Outdoor" and "JOBOLYN Commercial Chair, Ladder Back …".
    assert len(obs) == 6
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


# --- fixes after the 2026-12-30 stress test ----------------------------

def _raw(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_the_untouched_capture_passes_the_count_check_and_a_trimmed_one_does_not(monkeypatch):
    """The real rule, on the one search capture nobody trimmed: "Showing 1 - 3 of 3" and
    3 cards. A page that says 1 - 44 and holds 12 (the trimmed Wisconsin file, read as it
    is on disk) is what a cut-off page looks like: a failed fetch, not 11 lots."""
    page = maxanet.parse_search_page(_raw("obenauf_search_current_chairs.html"))
    assert page["shown"] == (1, 3, 3) and page["cards"] == len(page["items"]) == 3 and page["total_pages"] == 1
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_raw("obenauf_search_current_chairs.html")))
    assert len(ObenaufSource().discover()) == 3
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(search=_raw("search_current_chairs.html"), calls=calls))
    with pytest.raises(SourceFetchFailed, match=r'says "Showing 1 - 44 of 44 entries" \(44 cards\) and holds 12'):
        WisconsinSurplusSource().discover()
    assert sum("GetGlobalSearchResults" in c[0] for c in calls) == 1      # the sweep stops there


@pytest.mark.parametrize("name,shown,cards", [
    ("search_current_chairs.html", (1, 12, 44), 12),
    ("search_past_chairs.html", (1, 10, 15676), 10),
    ("restaurant_equipment_bid_search_current_chairs.html", (1, 6, 12), 6),
    ("restaurant_auction_company_search_past_chairs.html", (1, 8, 1121), 8),
    ("obenauf_search_past_chairs.html", (1, 6, 6156), 6),
    ("obenauf_search_current_chairs.html", (1, 3, 3), 3),
])
def test_every_tenant_fixture_parses_every_card(name, shown, cards):
    page = maxanet.parse_search_page(_html(name))
    assert page["shown"] == shown and page["cards"] == len(page["items"]) == cards
    assert all(i["price"] is not None and i["price_label"] in ("Current", "Final") for i in page["items"])


def test_more_entries_than_shown_and_no_pager_is_a_failure_only_when_more_pages_are_wanted(monkeypatch):
    page = _html("search_past_chairs.html").replace(_PAGER, "")           # "1 - 10 of 15676", no pager
    monkeypatch.setattr(maxanet, "polite_get", _router(search=page, past=page))
    assert len(WisconsinSurplusSource().sold_sweep()) > 0                 # one page wanted: fine
    with pytest.raises(SourceFetchFailed, match="no pager"):
        WisconsinSurplusSource().discover()                               # up to 5 pages wanted


def test_sold_sweep_stops_at_a_refusal_and_returns_nothing(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(search_status=403, calls=calls))
    assert WisconsinSurplusSource().sold_sweep() == []
    assert sum("GetGlobalSearchResults" in c[0] for c in calls) == 1
    assert "sold_sweep() stopped" in capsys.readouterr().out


def test_a_failed_landing_page_is_asked_once(monkeypatch):
    calls = []
    monkeypatch.setattr(maxanet, "polite_get", _router(landing_status=403, calls=calls))
    with pytest.raises(SourceFetchFailed):
        WisconsinSurplusSource().discover()
    assert len(calls) == 1


def test_poll_stops_at_a_refusal_and_tells_the_breaker(monkeypatch):
    lots = [{"source_lot_id": f"auc{i}|item{i}", "end_date": None} for i in range(12)]
    for answer in (_Resp("no", 403), _Resp("<html><title>Just a moment...</title></html>", 200)):
        calls = []

        def fake(url, _answer=answer, _calls=calls, **kw):
            if url.endswith("/Public"):
                return _Resp(_raw("landing_redirect.html"), 200, url)
            _calls.append(url)
            return _Resp(_answer.text, _answer.status_code, url)
        monkeypatch.setattr(maxanet, "polite_get", fake)
        src = WisconsinSurplusSource()
        assert src.poll(lots) == []
        assert len(calls) == 1
        assert src.last_poll_stats == {"attempted": 1, "failed": 1, "aborted": True, "skipped": 11}


def test_poll_stores_only_the_fields_the_parser_names(monkeypatch):
    """`raw["maxanet"]` is built field by field — no bidder, no account, no contact key."""
    for name, cls in (("item_detail_15590736.html", WisconsinSurplusSource),
                      ("obenauf_item_detail_15020731.html", ObenaufSource)):
        monkeypatch.setattr(maxanet, "polite_get", _router(detail=_raw(name)))
        o = cls().poll([{"source_lot_id": _lot_id(), "end_date": None}])[0]
        assert set(o.raw["maxanet"]) == {
            "title", "lot_number", "auction_title", "bid_count", "price_label", "price", "end_local",
            "now_local", "description_html", "image_url", "sold_label"}
        assert set(o.raw) == {"title", "city", "state", "category", "image_url", "url", "currency", "site", "maxanet"}


def test_price_comes_from_the_price_element_only():
    html = _html("search_current_chairs.html")
    titled = html.replace("Lot of 60 Metal Folding Chairs with Cart", "Chairs - last sale high bid: 99999.00")
    assert maxanet.parse_search(titled)[0][0]["price"] == Decimal("165.00")
    assert maxanet.parse_search(html.replace("Current Bid : 165.00", "Current Bid : $1,165.00"))[0][0]["price"] \
        == Decimal("1165.00")
    assert maxanet._money("1,234.00") == Decimal("1234.00")
    for text in ("-5.00", "1.250,00", "165.00 (3 bids)", "1e3", "NaN", ""):
        assert maxanet._money(text) is None, text


def test_a_wall_time_that_does_not_exist_is_none():
    assert maxanet.parse_auc_date("03/14/2027 02:30:00") is None
    assert maxanet.parse_enddate("2027-03-14 02:30:00 AM") is None
    assert maxanet.parse_auc_date("03/14/2027 03:30:00") == datetime(2027, 3, 14, 8, 30, tzinfo=timezone.utc)
