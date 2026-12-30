"""Booker Auction Company (www.bookerauction.co, Eltopia WA) — an Auctioneer
Software tenant. Fixture-only: requests.get is monkeypatched to raise and the
adapter is fed a fake session that serves the saved pages."""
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

FIX = Path("tests/deals/fixtures/bookerauction")
INDEX = (FIX / "auctions_index.html").read_text()
CLOSED = (FIX / "catalog_closed.html").read_text()            # /auctions/10189-lewiston-…
EMPTY = (FIX / "catalog_not_published.html").read_text()      # /auctions/10194-pasco-…
LOT = (FIX / "lot_page.html").read_text()                     # /auctions/10189/lot/78538-bathroom-fixtures
BASE = "https://www.bookerauction.co"
PASCO = f"{BASE}/auctions/10194-pasco-crumbl-cookies-bakery-liquidation-auction"
WINTER = f"{BASE}/auctions/10186-winter-select-inventory-auction"
ROBOTS_DISALLOWED = re.compile(r"/api|/asset|/admin|[?&](search|filter|sort|pageSize)|_(search|filter|sort|page_size)")


def _tenant():
    return TENANTS["bookerauction"]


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
        assert urlsplit(url).netloc == "www.bookerauction.co"
        assert not ROBOTS_DISALLOWED.search(url), f"robots.txt disallows {url}"
        if url in self.redirects:
            return _Resp("", 301, {"Location": self.redirects[url]})
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                return _Resp(self.pages[prefix], self.status.get(prefix, 200))
        raise AssertionError(f"unexpected request {url}")


def _adapter(pages, status=None):
    s = _Session(pages, status)
    return AuctioneerSoftwareAdapter(_tenant(), delay_s=0, session=s), s


def _cards(html):
    return parse_catalog(html)[1]


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_closed_catalog_maps_to_lots_with_the_auction_address():
    total, cards = parse_catalog(CLOSED)
    assert total == 330 and len(cards) == 7
    lots = [card_to_lot(c, tenant=_tenant()) for c in cards]
    check_lots(lots, site="bookerauction")
    by = {l.native_id: l for l in lots}
    sold = by["10189/78538"]
    assert sold.title == "Bathroom Fixtures"
    assert sold.current_bid == 98.0 and sold.bid_count == 87 and sold.opening_bid == 10.0
    assert sold.status == "CLO" and sold.is_sold is True and sold.currency_code == "USD"
    # the company is in Eltopia, WA; this auction was held in Lewiston, Idaho
    assert (sold.city, sold.state, sold.zip) == ("Lewiston", "ID", "83501")
    assert all(l.state == "ID" for l in lots)
    assert sold.native_category_name == "Building Material"
    assert (sold.asset_id, sold.account_id, sold.auction_id) == \
        synth_ids("bookerauction", "10189/78538", ordinal=21)
    assert sold.account_id == -21
    assert sold.hero_image_url.startswith("https://d3j17a2r8lnfte.cloudfront.net/bkr2/")
    assert len(json.dumps(sold.raw).encode()) <= asw.RAW_MAX_BYTES
    assert "REDACTED" not in json.dumps(sold.raw) and "winning_bidder" not in sold.raw


def test_a_closed_lot_with_no_bid_is_not_a_sale():
    lot = {l.native_id: l for l in (card_to_lot(c, tenant=_tenant()) for c in _cards(CLOSED))}["10189/78527"]
    assert lot.title == "(6) NorWesCo White RV38 Roofing Vents"
    assert (lot.status, lot.bid_count, lot.current_bid, lot.is_sold) == ("RNM", 0, 10.0, False)


def test_a_catalog_that_is_not_published_yet_is_empty_not_an_error():
    assert parse_catalog(EMPTY) == (0, [])


@pytest.mark.parametrize("mutilate", [
    lambda c: c.update(bid_count=0, starting_bid=None),             # 0 bids, no opening price
    lambda c: c.update(bid_count=0, starting_bid="abc"),
    lambda c: c.update(winning_bid_amount=None),                    # bids but no current price
    lambda c: c.update(winning_bid_amount="$1,2x0"),
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    card = dict(_cards(CLOSED)[0])
    assert card["bid_count"] > 0
    mutilate(card)
    with pytest.raises(ValueError):
        card_to_lot(card, tenant=_tenant())


def test_catalog_without_a_lots_query_is_never_an_empty_answer():
    with pytest.raises(ValueError):
        parse_catalog("<html><body>Access denied</body></html>")
    with pytest.raises(ValueError):                                 # an index page is not a catalog
        parse_catalog(INDEX)


# ── close time: Booker is US Pacific ─────────────────────────────────────────

def test_close_time_is_utc_on_the_wire_and_pacific_on_the_site():
    # the page's own setting (kept verbatim in the fixture header)
    for page in (INDEX, CLOSED, LOT):
        assert re.search(r'"companyInfo":\{.*?"timezone":"([^"]+)"', page).group(1) == "US/Pacific"
    tz = _tenant().tz
    for when in (datetime(2026, 12, 9, 12, tzinfo=timezone.utc), datetime(2026, 7, 1, 12, tzinfo=timezone.utc)):
        assert ZoneInfo(tz).utcoffset(when) == ZoneInfo("US/Pacific").utcoffset(when)
    assert ZoneInfo(tz).utcoffset(datetime(2026, 12, 9, 12, tzinfo=timezone.utc)) == timedelta(hours=-8)
    lot = parse_lot_page(LOT)
    end = asw.end_utc(lot, tz)
    assert end == datetime(2026, 12, 9, 20, 22, 9, tzinfo=timezone.utc)
    assert end.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M %Z") == "2026-12-09 12:22 PST"
    # the auction began closing at 20:00Z = 12:00 noon PST; this lot ran 22 minutes on late bids
    auction_end = datetime.fromisoformat(lot["auction"]["end_time"].replace("Z", "+00:00"))
    assert auction_end.astimezone(ZoneInfo(tz)).strftime("%H:%M %Z") == "12:00 PST"


def test_a_time_without_an_offset_is_pacific_time_never_utc():
    tz = _tenant().tz
    winter = asw.end_utc({"auction_lot_id": "1", "end_time": "2027-01-14T10:00:00"}, tz)
    assert winter == datetime(2027, 1, 14, 18, 0, tzinfo=timezone.utc)      # PST = UTC-8
    summer = asw.end_utc({"auction_lot_id": "1", "end_time": "2027-07-14T10:00:00"}, tz)
    assert summer == datetime(2027, 7, 14, 17, 0, tzinfo=timezone.utc)      # PDT = UTC-7


def test_missing_or_garbled_end_time_fails_loud():
    card = _cards(CLOSED)[0]
    for bad in (None, "", "next Tuesday"):
        with pytest.raises(ValueError):
            card_to_lot(dict(card, end_time=bad), tenant=_tenant())


# ── index ────────────────────────────────────────────────────────────────────

def test_auction_index_carries_location_and_the_auction_own_url():
    idx = parse_auction_index(INDEX)
    assert len(idx) == 7
    assert (idx["10194"]["city"], idx["10194"]["state"], idx["10194"]["zip"]) == ("Pasco", "WA", "99301")
    assert idx["10194"]["url"] == PASCO and idx["10194"]["host"] == "www.bookerauction.co"
    assert all(v["lots"] is None for v in idx.values())             # this site's index has no lot count


# ── adapter (fake session) ───────────────────────────────────────────────────

def test_discover_opens_the_index_url_of_each_catalog_soonest_first():
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": EMPTY})
    assert list(a.discover(max_auctions=2, max_lot_pages=2)) == []  # nothing published: empty, 1 page each
    assert s.urls == [f"{BASE}/auctions", PASCO, WINTER]            # the slug URL: no 301 to pay for

    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": CLOSED})
    lots = list(a.discover(max_auctions=1, max_lot_pages=2))        # total 330 > 7 seen → page 2
    check_lots(lots, site="bookerauction")
    assert len(lots) == 7 and s.urls == [f"{BASE}/auctions", PASCO, f"{PASCO}?page=2"]


def test_discover_skips_an_auction_that_lives_on_another_host():
    # another tenant's index lists the auctions of an affiliate site (seen 2026-12-30)
    state = asw.extract_apollo_state(INDEX)
    state["Auction.10194"].update(public_domain="www.example.com",
                                  public_url="https://www.example.com/auctions/10194-pasco")
    other = f"<script>window.__APOLLO_STATE__ = {json.dumps(state)};</script>"
    assert parse_auction_index(other)["10194"]["host"] == "www.example.com"
    a, s = _adapter({f"{BASE}/auctions": other, f"{BASE}/auctions/": EMPTY})
    list(a.discover(max_auctions=1))
    assert s.urls == [f"{BASE}/auctions", WINTER]


def test_discover_stops_on_403_429_and_on_a_page_without_the_blob():
    for code in (403, 429):
        a, _ = _adapter({f"{BASE}/auctions": INDEX}, {f"{BASE}/auctions": code})
        with pytest.raises(RuntimeError, match=str(code)):
            list(a.discover())
    a, _ = _adapter({f"{BASE}/auctions": "<html>Just a moment...</html>"})
    with pytest.raises(ValueError):
        list(a.discover())


def test_refetch_reads_the_final_price_through_the_lot_page_redirect(make_lot):
    a, s = _adapter({f"{BASE}/auctions/10189/lot/78538": LOT})
    s.redirects[f"{BASE}/auctions/10189/lot/78538"] = f"{BASE}/auctions/10189/lot/78538-bathroom-fixtures"
    ids = synth_ids("bookerauction", "10189/78538", ordinal=21)
    stored = make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                      site="bookerauction", native_id="10189/78538")
    assert a.refetch([ids]) == {}                                   # unknown id → nothing, no request
    a.remember([stored])
    snap = a.refetch([ids])[lot_key(*ids)]
    assert (snap.bid_count, snap.current_bid, snap.status) == (87, 98.0, "CLO")
    assert s.urls == [f"{BASE}/auctions/10189/lot/78538", f"{BASE}/auctions/10189/lot/78538-bathroom-fixtures"]
    assert lot_to_snapshot(parse_lot_page(LOT), tenant=_tenant()).end_utc == \
        datetime(2026, 12, 9, 20, 22, 9, tzinfo=timezone.utc)
    assert parse_lot_page(LOT)["_location"] == {"city": "Lewiston", "state": "ID", "zip": "83501"}


# ── registry ─────────────────────────────────────────────────────────────────

def test_registered_with_ordinal_21_links_only_and_no_photo_copies(make_lot):   # on since 2026-12-30
    from deals import sites
    spec = sites.SITES["bookerauction"]
    assert spec.ordinal == 21 and spec.enabled is True and spec.links_only is True
    assert spec.archive is False and spec.classify is False        # links only: the terms forbid copying
    assert _tenant().tz == "America/Los_Angeles" and _tenant().ordinal == 21
    assert isinstance(spec.make_adapter(), AuctioneerSoftwareAdapter) and spec.make_adapter().site == "bookerauction"
    url = "https://www.bookerauction.co/auctions/10189/lot/78538"
    assert sites.lot_url(make_lot(site="bookerauction", native_id="10189/78538")) == url
    assert sites.lot_url({"asset_id": 7, "account_id": -21, "auction_id": 0, "native_id": "10189/78538"}) == url
    assert sites.star_key("bookerauction", "10189/78538") == "ba:78538"
    assert sites.star_key_from_link(url + "-bathroom-fixtures") == "ba:78538"
    assert sites.discover_kwargs("bookerauction") == {"max_auctions": 3, "max_lot_pages": 2}
