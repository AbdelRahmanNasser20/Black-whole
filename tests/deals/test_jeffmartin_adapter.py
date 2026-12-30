"""Jeff Martin Auctioneers (www.jeffmartinauctioneers.com, Brooklyn MS) — an
Auctioneer Software tenant. Fixture-only: requests.get is monkeypatched to raise
and the adapter is fed a fake session that serves the saved pages."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest

import deals.adapters.auctioneersoftware as asw
from deals.adapters.auctioneersoftware import (AuctioneerSoftwareAdapter, TENANTS, card_to_lot,
                                               lot_to_snapshot, parse_auction_index, parse_catalog,
                                               parse_lot_page)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/jeffmartin")
INDEX = (FIX / "auctions_index.html").read_text()
CATALOG = (FIX / "catalog_live.html").read_text()             # /auctions/1352-club-car-golf-cart-…
LOT = (FIX / "lot_page.html").read_text()                     # /auctions/1352/lot/359510-…
BASE = "https://www.jeffmartinauctioneers.com"
SLUG = f"{BASE}/auctions/1352-club-car-golf-cart-auction-begins-closing-thursday-january-7th-3-00-pm-ct"
ROBOTS_DISALLOWED = re.compile(r"/api|/asset|/admin|[?&](search|filter|sort|pageSize)|_(search|filter|sort|page_size)")


def _tenant():
    return TENANTS["jeffmartin"]


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(asw.requests, "get", boom)


class _Resp:
    def __init__(self, text, status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise asw.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by URL (longest prefix wins); records every URL asked for."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.urls = pages, status or {}, []
        self.redirects: dict[str, str] = {}                 # exact URL → Location

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.urls.append(url)
        assert allow_redirects is False, "the adapter follows a redirect itself, at its own pace"
        ua = headers["User-Agent"]
        assert "BLACKWHOLE" not in ua and "@" not in ua, "no name, email or project in a header"
        assert urlsplit(url).netloc == "www.jeffmartinauctioneers.com", "never the affiliate's host"
        assert not ROBOTS_DISALLOWED.search(url), f"robots.txt disallows {url}"
        if url in self.redirects:
            return _Resp("", 301, {"Location": self.redirects[url]})
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                return _Resp(self.pages[prefix], self.status.get(prefix, 200))
        raise AssertionError(f"unexpected request {url}")


def _adapter(pages, status=None):
    s = _Session(pages, status)
    s.redirects[f"{BASE}/auctions/1352"] = SLUG                     # as the live site answers
    return AuctioneerSoftwareAdapter(_tenant(), delay_s=0, session=s), s


def _cards(html):
    return parse_catalog(html)[1]


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_live_catalog_maps_to_lots():
    total, cards = parse_catalog(CATALOG)
    assert total == 40 and len(cards) == 6
    lots = [card_to_lot(c, tenant=_tenant()) for c in cards]
    check_lots(lots, site="jeffmartin")
    by = {l.native_id: l for l in lots}
    bid = by["1352/359510"]
    assert bid.title == "2023 CLUB CAR TEMPO SN: ZU2304-369003 2-SEATER GOLF CART"
    assert (bid.status, bid.bid_count, bid.current_bid, bid.is_sold) == ("STA", 1, 100.0, False)
    assert bid.currency_code == "USD"
    nobid = by["1352/359514"]
    assert (nobid.status, nobid.bid_count, nobid.current_bid) == ("STA", 0, 100.0)   # the starting bid
    assert (bid.asset_id, bid.account_id, bid.auction_id) == synth_ids("jeffmartin", "1352/359510", ordinal=22)
    assert bid.account_id == -22
    assert bid.hero_image_url.startswith("https://jeffmartininc.s3.us-east-1.amazonaws.com/jmabt/")
    assert len(json.dumps(bid.raw).encode()) <= asw.RAW_MAX_BYTES
    assert "REDACTED" not in json.dumps(bid.raw) and "winning_bidder" not in bid.raw


@pytest.mark.parametrize("mutilate", [
    lambda c: c.update(bid_count=0, starting_bid=None),             # 0 bids, no opening price
    lambda c: c.update(bid_count=0, starting_bid="abc"),
    lambda c: c.update(winning_bid_amount=None),                    # bids but no current price
    lambda c: c.update(winning_bid_amount="$1,2x0"),
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    card = dict(_cards(CATALOG)[0])
    assert card["bid_count"] > 0
    mutilate(card)
    with pytest.raises(ValueError):
        card_to_lot(card, tenant=_tenant())


# ── location: the lot's own, unless it is only the company's home state ──────

def test_a_lot_whose_own_location_is_the_company_default_gets_the_auction_address():
    card = _cards(CATALOG)[0]
    # the lot says Mississippi (no city): the company's home state. The carts are in Hawaii.
    assert card["front_lot_location"] == {"__typename": "Location", "city": None,
                                          "state": {"__typename": "LocationState", "abbreviation": "MS"}}
    assert _tenant().home_state == "MS"
    lots = [card_to_lot(c, tenant=_tenant()) for c in _cards(CATALOG)]
    assert {(l.city, l.state, l.zip) for l in lots} == {("KAPAʻA", "HI", "96746")}
    assert "LOCATED IN KAPA'A, HAWAII" in lots[0].description       # the lot text agrees


def test_a_lot_with_a_real_location_of_its_own_keeps_it():
    # not seen live (every lot of the saved catalog has the default): the card is edited here
    card = dict(_cards(CATALOG)[0])
    state = lambda abbr: {"__typename": "LocationState", "abbreviation": abbr}
    houston = card_to_lot(dict(card, front_lot_location={"city": "HOUSTON", "state": state("TX"), "zip_code": "77032"}),
                          tenant=_tenant())
    assert (houston.city, houston.state, houston.zip) == ("HOUSTON", "TX", "77032")
    other_state = card_to_lot(dict(card, front_lot_location={"city": None, "state": state("TX")}), tenant=_tenant())
    assert (other_state.city, other_state.state, other_state.zip) == ("", "TX", "")
    # a city in the home state is a real location too (the company's own yard)
    yard = card_to_lot(dict(card, front_lot_location={"city": "BROOKLYN", "state": state("MS")}), tenant=_tenant())
    assert (yard.city, yard.state) == ("BROOKLYN", "MS")
    # the auction's own city, repeated without a ZIP: the auction's address (with its ZIP) stays
    same = card_to_lot(dict(card, front_lot_location={"city": "KAPAʻA", "state": state("HI")}), tenant=_tenant())
    assert (same.city, same.state, same.zip) == ("KAPAʻA", "HI", "96746")
    # a tenant without `home_state` never reads the lot's own location (Roller: unchanged)
    roller = card_to_lot(dict(card, front_lot_location={"city": "HOUSTON", "state": state("TX")}),
                         tenant=TENANTS["rollerauction"])
    assert (roller.city, roller.state) == ("KAPAʻA", "HI")


# ── close time: Jeff Martin is US Central ────────────────────────────────────

def test_close_time_is_utc_on_the_wire_and_central_on_the_site():
    for page in (INDEX, CATALOG, LOT):                              # the page's own setting
        assert re.search(r'"companyInfo":\{.*?"timezone":"([^"]+)"', page).group(1) == "US/Central"
    tz = _tenant().tz
    for when in (datetime(2027, 1, 7, 12, tzinfo=timezone.utc), datetime(2027, 7, 1, 12, tzinfo=timezone.utc)):
        assert ZoneInfo(tz).utcoffset(when) == ZoneInfo("US/Central").utcoffset(when)
    assert ZoneInfo(tz).utcoffset(datetime(2027, 1, 7, 12, tzinfo=timezone.utc)) == timedelta(hours=-6)
    lot = parse_lot_page(LOT)
    # the auction's own title states the local hour: "… BEGINS CLOSING THURSDAY, JANUARY 7TH @ 3:00 PM CT"
    assert lot["auction"]["title"].endswith("BEGINS CLOSING THURSDAY, JANUARY 7TH @ 3:00 PM CT")
    end = asw.end_utc(lot, tz)
    assert end == datetime(2027, 1, 7, 21, 0, tzinfo=timezone.utc)
    assert end.astimezone(ZoneInfo(tz)).strftime("%A %Y-%m-%d %I:%M %p %Z") == "Thursday 2027-01-07 03:00 PM CST"
    # lots close 20 s apart: lot 2 ends at 3:00:20 PM
    second = {c["lot_number"]: c for c in _cards(CATALOG)}["2"]
    assert asw.end_utc(second, tz) == datetime(2027, 1, 7, 21, 0, 20, tzinfo=timezone.utc)


def test_a_time_without_an_offset_is_central_time_never_utc():
    tz = _tenant().tz
    assert asw.end_utc({"auction_lot_id": "1", "end_time": "2027-01-07T15:00:00"}, tz) == \
        datetime(2027, 1, 7, 21, 0, tzinfo=timezone.utc)            # CST = UTC-6
    assert asw.end_utc({"auction_lot_id": "1", "end_time": "2027-07-07T15:00:00"}, tz) == \
        datetime(2027, 7, 7, 20, 0, tzinfo=timezone.utc)            # CDT = UTC-5


def test_missing_or_garbled_end_time_fails_loud():
    card = _cards(CATALOG)[0]
    for bad in (None, "", "next Tuesday"):
        with pytest.raises(ValueError):
            card_to_lot(dict(card, end_time=bad), tenant=_tenant())


# ── index: the affiliate's auctions are on another host ──────────────────────

def test_auction_index_names_the_host_of_each_auction():
    idx = parse_auction_index(INDEX)
    assert len(idx) == 22
    hosts = {v["host"] for v in idx.values()}
    assert hosts == {"www.jeffmartinauctioneers.com", "www.freijeauctioneers.com"}
    assert sum(v["host"] == "www.jeffmartinauctioneers.com" for v in idx.values()) == 10
    assert idx["1352"]["end_time"] == "2027-01-07T21:00:00.000Z" and idx["958"]["host"] == "www.freijeauctioneers.com"


# ── adapter (fake session) ───────────────────────────────────────────────────

def test_discover_walks_its_own_auctions_only_and_pays_the_redirect():
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": CATALOG})
    lots = list(a.discover(max_auctions=30, max_lot_pages=1))       # budget above the 22 listed
    check_lots(lots, site="jeffmartin")
    assert len(lots) == 6 and all(l.state == "HI" for l in lots)
    assert s.urls[:3] == [f"{BASE}/auctions", f"{BASE}/auctions/1352", SLUG]
    opened = {re.search(r"/auctions/(\d+)", u).group(1) for u in s.urls[1:]}
    own = {k for k, v in parse_auction_index(INDEX).items() if v["host"] == "www.jeffmartinauctioneers.com"}
    assert opened == own and len(own) == 10                         # none of the 12 Freije auctions


def test_discover_budget_and_paging():
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": CATALOG})
    list(a.discover(max_auctions=1, max_lot_pages=2))               # total 40 > 6 seen → page 2
    assert s.urls == [f"{BASE}/auctions", f"{BASE}/auctions/1352", SLUG, f"{BASE}/auctions/1352?page=2"]


def test_discover_stops_on_429_and_on_a_page_without_the_blob():
    a, _ = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": CATALOG}, {f"{BASE}/auctions/": 429})
    with pytest.raises(RuntimeError, match="429"):
        list(a.discover())
    a, _ = _adapter({f"{BASE}/auctions": "<html>Just a moment...</html>"})
    with pytest.raises(ValueError):
        list(a.discover())


def test_refetch_reads_a_live_lot(make_lot):
    a, s = _adapter({f"{BASE}/auctions/1352/lot/359510": LOT})
    ids = synth_ids("jeffmartin", "1352/359510", ordinal=22)
    a.remember([make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                         site="jeffmartin", native_id="1352/359510")])
    snap = a.refetch([ids])[lot_key(*ids)]
    assert (snap.bid_count, snap.current_bid, snap.status) == (1, 100.0, "STA")
    assert snap.end_utc == datetime(2027, 1, 7, 21, 0, tzinfo=timezone.utc)
    assert s.urls == [f"{BASE}/auctions/1352/lot/359510"]
    assert len(a.fetch_gallery(ids[0], ids[1])) == 14
    assert lot_to_snapshot(parse_lot_page(LOT), tenant=_tenant()).status == "STA"


# ── pace + registry ──────────────────────────────────────────────────────────

def test_this_tenant_waits_10_seconds_between_requests():
    assert _tenant().min_interval == 10.0
    assert AuctioneerSoftwareAdapter(_tenant()).delay_s == 10.0
    assert AuctioneerSoftwareAdapter(TENANTS["rollerauction"]).delay_s == asw.DELAY_S == 3.0
    assert AuctioneerSoftwareAdapter(_tenant(), delay_s=0).delay_s == 0     # tests only
    from deals.adapters.txauction import TXAuctionAdapter
    assert TXAuctionAdapter().delay_s == 3.0


def test_registered_with_ordinal_22(make_lot):      # switched on 2026-12-30
    from deals import sites
    spec = sites.SITES["jeffmartin"]
    assert spec.ordinal == 22 and spec.enabled is True and "jeffmartin" in sites.enabled_sites()
    assert _tenant().tz == "America/Chicago" and _tenant().ordinal == 22
    assert isinstance(spec.make_adapter(), AuctioneerSoftwareAdapter) and spec.make_adapter().site == "jeffmartin"
    url = "https://www.jeffmartinauctioneers.com/auctions/1352/lot/359510"
    assert sites.lot_url(make_lot(site="jeffmartin", native_id="1352/359510")) == url
    assert sites.lot_url({"asset_id": 7, "account_id": -22, "auction_id": 0, "native_id": "1352/359510"}) == url
    assert sites.star_key("jeffmartin", "1352/359510") == "jm:359510"
    assert sites.star_key_from_link(url + "-2023-club-car-tempo") == "jm:359510"
    assert sites.star_key_from_link("https://www.freijeauctioneers.com/auctions/958/lot/1") is None
