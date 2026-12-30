"""Roller Auctioneers (bid.rollerauction.com) — an Auctioneer Software tenant.
Fixture-only: requests.get is monkeypatched to raise and the adapter is fed a
fake session that serves the saved pages."""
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

T = TENANTS["rollerauction"]
FIX = Path("tests/deals/fixtures/rollerauction")
INDEX = (FIX / "auctions_index.html").read_text()
CLOSED = (FIX / "catalog_closed_page6.html").read_text()      # /auctions/25098?page=6
UPCOMING = (FIX / "catalog_upcoming.html").read_text()        # /auctions/25105
LOT = (FIX / "lot_page.html").read_text()                     # /auctions/25098/lot/631346
BASE = "https://bid.rollerauction.com"
URLS = {k: v["url"] for k, v in parse_auction_index(INDEX).items()}   # each auction's own (slug) URL
ROBOTS_DISALLOWED = re.compile(r"/api|/asset|/admin|[?&](search|filter|sort|pageSize)|_(search|filter|sort|page_size)")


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
        assert urlsplit(url).netloc == "bid.rollerauction.com"
        assert not ROBOTS_DISALLOWED.search(url), f"robots.txt disallows {url}"
        if url in self.redirects:
            return _Resp("", 301, {"Location": self.redirects[url]})
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                return _Resp(self.pages[prefix], self.status.get(prefix, 200))
        raise AssertionError(f"unexpected request {url}")


def _adapter(pages, status=None):
    s = _Session(pages, status)
    return AuctioneerSoftwareAdapter(T, delay_s=0, session=s), s


def _cards(html):
    return parse_catalog(html)[1]


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_closed_catalog_chair_lots_map_to_lots():
    total, cards = parse_catalog(CLOSED)
    assert total == 519 and len(cards) == 7
    lots = [card_to_lot(c, tenant=T) for c in cards]
    check_lots(lots, site="rollerauction")
    by = {l.native_id: l for l in lots}
    chairs = by["25098/631346"]
    assert chairs.title == "(13) Metal Stacking Chairs"            # the site's own title
    assert chairs.current_bid == 100.0 and chairs.bid_count == 15 and chairs.opening_bid == 5.0
    assert chairs.status == "CLO" and chairs.is_sold is True and chairs.currency_code == "USD"
    assert (chairs.city, chairs.state, chairs.zip) == ("Denver", "CO", "80229")
    assert chairs.native_category_name == "Dining Tables and Chairs"
    assert (chairs.asset_id, chairs.account_id, chairs.auction_id) == \
        synth_ids("rollerauction", "25098/631346", ordinal=20)
    assert chairs.account_id == -20
    assert chairs.hero_image_url.startswith("https://d3j17a2r8lnfte.cloudfront.net/rol/")
    assert by["25098/631345"].current_bid == 12.5                  # "(4) Plastic Stacking Chairs"
    assert all(l.state == "CO" for l in lots)
    assert len(json.dumps(chairs.raw).encode()) <= asw.RAW_MAX_BYTES
    assert "REDACTED" not in json.dumps(chairs.raw) and "winning_bidder" not in chairs.raw


def test_upcoming_catalog_lots_are_live_at_the_starting_bid():
    total, cards = parse_catalog(UPCOMING)
    assert total == 660 and len(cards) == 5
    lots = [card_to_lot(c, tenant=T) for c in cards]
    check_lots(lots, site="rollerauction")
    first = lots[0]
    assert first.title == "2011 Kenworth T800 T/A Dump Truck"       # whitespace collapsed
    assert (first.status, first.bid_count, first.current_bid, first.is_sold) == ("STA", 0, 5.0, False)
    assert first.end_utc == datetime(2027, 1, 13, 16, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("mutilate", [
    lambda c: c.update(bid_count=0, starting_bid=None),             # 0 bids, no opening price
    lambda c: c.update(bid_count=0, starting_bid="abc"),
    lambda c: c.update(winning_bid_amount=None),                    # bids but no current price
    lambda c: c.update(winning_bid_amount="$1,2x0"),
])
def test_price_missing_or_garbled_fails_loud(mutilate):
    card = dict(_cards(CLOSED)[2])
    assert card["bid_count"] > 0
    mutilate(card)
    with pytest.raises(ValueError):
        card_to_lot(card, tenant=T)


def test_catalog_without_a_lots_query_is_never_an_empty_answer():
    with pytest.raises(ValueError):
        parse_catalog("<html><body>Access denied</body></html>")
    with pytest.raises(ValueError):                                 # an index page is not a catalog
        parse_catalog(INDEX)


# ── close time: Roller is US Mountain ────────────────────────────────────────

def test_close_time_is_utc_on_the_wire_and_mountain_on_the_site():
    # the page's own setting (kept verbatim in the fixture header)
    declared = re.search(r'"companyInfo":\{.*?"timezone":"([^"]+)"', LOT).group(1)
    assert declared == "US/Mountain"
    when = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert ZoneInfo(T.tz).utcoffset(when) == ZoneInfo(declared).utcoffset(when) == timedelta(hours=-7)
    lot = parse_lot_page(LOT)
    end = asw.end_utc(lot, T.tz)
    assert end == datetime(2026, 12, 1, 21, 16, tzinfo=timezone.utc)
    assert end.astimezone(ZoneInfo(T.tz)).strftime("%Y-%m-%d %H:%M %Z") == "2026-12-01 14:16 MST"
    # the auction began closing at 20:00Z = 1:00 pm MST, the hour its inspection ended
    # ("Tuesday (12/01) from 8:15am - 1:00pm (MST)", quoted in SOURCE.md)
    auction_end = datetime.fromisoformat(lot["auction"]["end_time"].replace("Z", "+00:00"))
    assert auction_end.astimezone(ZoneInfo(T.tz)).strftime("%H:%M %Z") == "13:00 MST"


def test_a_time_without_an_offset_is_mountain_time_never_utc():
    winter = asw.end_utc({"auction_lot_id": "1", "end_time": "2027-01-13T09:00:00"}, T.tz)
    assert winter == datetime(2027, 1, 13, 16, 0, tzinfo=timezone.utc)      # MST = UTC-7
    summer = asw.end_utc({"auction_lot_id": "1", "end_time": "2027-07-13T09:00:00"}, T.tz)
    assert summer == datetime(2027, 7, 13, 15, 0, tzinfo=timezone.utc)      # MDT = UTC-6


def test_missing_or_garbled_end_time_fails_loud():
    card = _cards(CLOSED)[0]
    for bad in (None, "", "next Tuesday"):
        with pytest.raises(ValueError):
            card_to_lot(dict(card, end_time=bad), tenant=T)


# ── index ────────────────────────────────────────────────────────────────────

def test_auction_index_carries_location_and_visible_lot_count():
    idx = parse_auction_index(INDEX)
    assert len(idx) == 10 and all(v["state"] == "CO" for v in idx.values())
    assert {k: v["lots"] for k, v in idx.items() if v["lots"]} == {"25105": 660, "25118": 141, "25117": 30}
    assert (idx["25125"]["city"], idx["25125"]["zip"]) == ("Aurora", "80011")


# ── adapter (fake session) ───────────────────────────────────────────────────

def test_discover_walks_only_catalogs_with_lots_soonest_first():
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": UPCOMING})
    lots = list(a.discover(max_auctions=10, max_lot_pages=1))
    check_lots(lots, site="rollerauction")
    assert len(lots) == 5                                           # same page served 3 times → deduped
    assert URLS["25105"] == f"{BASE}/auctions/25105-january-13-2027-construction-and-contracting-equipment"
    assert s.urls == [f"{BASE}/auctions", URLS["25105"], URLS["25118"], URLS["25117"]]


def test_discover_budget_and_paging():
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": UPCOMING})
    list(a.discover(max_auctions=1, max_lot_pages=2))               # total 660 > 5 seen → page 2
    assert s.urls == [f"{BASE}/auctions", URLS["25105"], f"{URLS['25105']}?page=2"]
    a, s = _adapter({f"{BASE}/auctions": INDEX, f"{BASE}/auctions/": UPCOMING})
    assert [l.title for l in a.discover(search_text="wheel loader", max_auctions=1, max_lot_pages=1)] == \
        ["2005 Caterpillar 938G Series II Wheel Loader"]


def test_discover_stops_on_403_and_on_a_page_without_the_blob():
    a, _ = _adapter({f"{BASE}/auctions": INDEX}, {f"{BASE}/auctions": 403})
    with pytest.raises(RuntimeError, match="403"):
        list(a.discover())
    a, _ = _adapter({f"{BASE}/auctions": "<html>Just a moment...</html>"})
    with pytest.raises(ValueError):
        list(a.discover())


def test_a_redirect_is_one_more_paced_request_and_never_leaves_the_host():
    # the server allows 1 request a second (`ratelimit-limit: 1`) and answers /auctions/<id>
    # with a 301 to the slug URL: a redirect followed at once is a 429 (seen 2026-12-30)
    state = asw.extract_apollo_state(INDEX)
    for k, v in state.items():
        if k.startswith("Auction."):
            v["public_url"] = None                                  # an index with no slug URL (txauction)
    bare = f"<script>window.__APOLLO_STATE__ = {json.dumps(state)};</script>"
    a, s = _adapter({f"{BASE}/auctions": bare, f"{BASE}/auctions/25105": UPCOMING})
    s.redirects[f"{BASE}/auctions/25105"] = "/auctions/25105-january-13-2027"      # relative, like a browser sees
    paced = []
    a._pace = lambda: paced.append(len(s.urls))
    assert len(list(a.discover(max_auctions=1, max_lot_pages=1))) == 5
    assert s.urls == [f"{BASE}/auctions", f"{BASE}/auctions/25105", f"{BASE}/auctions/25105-january-13-2027"]
    assert paced == [0, 1, 2]                                       # a wait before each of the three
    a, s = _adapter({f"{BASE}/auctions": bare})
    s.redirects[f"{BASE}/auctions/25105"] = "https://www.example.com/auctions/25105"
    with pytest.raises(RuntimeError, match="off the site"):
        list(a.discover(max_auctions=1))
    a, s = _adapter({f"{BASE}/auctions": bare})
    s.redirects[f"{BASE}/auctions/25105"] = f"{BASE}/auctions/25105"               # a loop
    with pytest.raises(RuntimeError, match="redirect"):
        list(a.discover(max_auctions=1))


def test_refetch_reads_the_final_price_off_the_lot_page(make_lot):
    a, s = _adapter({f"{BASE}/auctions/25098/lot/631346": LOT})
    ids = synth_ids("rollerauction", "25098/631346", ordinal=20)
    stored = make_lot(asset_id=ids[0], account_id=ids[1], auction_id=ids[2],
                      site="rollerauction", native_id="25098/631346")
    assert a.refetch([ids]) == {}                                   # unknown id → nothing, no request
    a.remember([stored, make_lot(site="txauction", native_id="1/2")])
    snap = a.refetch([ids])[lot_key(*ids)]
    assert (snap.bid_count, snap.current_bid, snap.status) == (15, 100.0, "CLO")
    assert s.urls == [f"{BASE}/auctions/25098/lot/631346"]
    assert a.fetch_gallery(ids[0], ids[1])[0].startswith("https://d3j17a2r8lnfte.cloudfront.net/rol/")
    assert lot_to_snapshot(parse_lot_page(LOT), tenant=T).end_utc == datetime(2026, 12, 1, 21, 16, tzinfo=timezone.utc)


# ── registry ─────────────────────────────────────────────────────────────────

def test_registered_with_ordinal_20(make_lot):      # switched on 2026-12-30
    from deals import sites
    spec = sites.SITES["rollerauction"]
    assert spec.ordinal == 20 and spec.enabled is True and "rollerauction" in sites.enabled_sites()
    assert isinstance(spec.make_adapter(), AuctioneerSoftwareAdapter) and spec.make_adapter().site == "rollerauction"
    url = "https://bid.rollerauction.com/auctions/25098/lot/631346"
    assert sites.lot_url(make_lot(site="rollerauction", native_id="25098/631346")) == url
    assert sites.lot_url({"asset_id": 7, "account_id": -20, "auction_id": 0, "native_id": "25098/631346"}) == url
    assert sites.star_key("rollerauction", "25098/631346") == "ra:631346"
    assert sites.star_key_from_link(url + "-13-metal-stacking-chairs") == "ra:631346"
    with pytest.raises(ValueError):
        asw.lot_url(T, "631346")


# ── stress-test fixes (2026-12-30): what the stress file does not hold ────────

def test_a_past_end_flag_that_is_not_a_boolean_is_not_read_as_ended():
    card = dict(_cards(UPCOMING)[0], bid_count=3, winning_bid_amount=40)
    assert card_to_lot(card, tenant=T).status == "STA"
    for flag in ("false", 1, "abc", []):
        with pytest.raises(ValueError, match="is_past_end_time"):
            card_to_lot(dict(card, is_past_end_time=flag), tenant=T)
    for code in (None, "100", 150, True):
        with pytest.raises(ValueError, match="auction_lot_status"):
            card_to_lot(dict(card, auction_lot_status=code), tenant=T)


def test_a_card_whose_ids_are_not_ascii_numbers_is_refused():
    card = _cards(UPCOMING)[0]
    for field in ("auction_id", "auction_lot_id"):
        for bad in ("../api", "12a", "١٢", "1/2", True):
            with pytest.raises(ValueError, match="numeric ids"):
                card_to_lot(dict(card, **{field: bad}), tenant=T)


def test_a_redirect_to_a_robots_disallowed_path_is_not_followed():
    for target in ("/api/graphql", "/auctions?search=chairs", "/asset/1.jpg", "/admin"):
        a, s = _adapter({BASE + "/auctions": INDEX})
        s.redirects[BASE + "/auctions"] = target
        with pytest.raises(RuntimeError, match="disallowed"):
            list(a.discover())
        assert s.urls == [BASE + "/auctions"]


def test_a_401_and_a_login_page_stop_the_run_as_a_block():
    a, s = _adapter({BASE + "/auctions": INDEX}, {BASE + "/auctions": 401})
    with pytest.raises(RuntimeError, match="401"):
        list(a.discover())
    login = '<html><body><form action="/login"><input name="p" type="password"></form></body></html>'
    a, s = _adapter({BASE + "/auctions": login})
    with pytest.raises(RuntimeError, match="login page"):
        list(a.discover())
    assert len(s.urls) == 1
    for real in (INDEX, CLOSED, UPCOMING, LOT):               # a real page is never a refusal
        assert "__APOLLO_STATE__" in real


def test_a_catalog_that_announces_lots_and_lists_none_raises():
    state = asw.extract_apollo_state(UPCOMING)
    for k, v in state.items():
        if k.startswith("Auction."):
            for q in [q for q in v if q.startswith("lots(")]:
                v[q] = {"total": 31, "lots": []}
    empty = f"<script>window.__APOLLO_STATE__ = {json.dumps(state)};</script>"
    a, _ = _adapter({BASE + "/auctions": INDEX, BASE + "/auctions/": empty})
    with pytest.raises(ValueError, match="lists none"):
        list(a.discover(max_auctions=1))


def test_the_index_walk_stops_at_its_page_budget(capsys):
    def index(n):
        auctions = {f"Auction.{n * 1000 + i}": {"auction_id": str(n * 1000 + i), "front_visible_lot_count": 0}
                    for i in range(asw.AUCTIONS_PAGE_SIZE)}
        state = {"ROOT_QUERY": {"auctions({})": {"total": 10 ** 6}}, **auctions}
        return f"<script>window.__APOLLO_STATE__ = {json.dumps(state)};</script>"
    a, s = _adapter({BASE + "/auctions": index(1), BASE + "/auctions?page=": index(2)})
    assert len(a.locations()) == 2 * asw.AUCTIONS_PAGE_SIZE
    assert len(s.urls) == asw.MAX_INDEX_PAGES == 2
    assert "index has more than 2 pages" in capsys.readouterr().err
