"""MachineryMax (AuctionWorx) adapter — fixture-only. requests.get is
monkeypatched to raise, so any accidental fetch fails the test; the adapter's
own transport is fed a fake session that serves the saved pages."""
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import deals.adapters.machinerymax as mm
from deals.adapters.machinerymax import (MachineryMaxAdapter, check_zone, parse_event_list,
                                         parse_event_page, parse_lot_page, parse_money,
                                         parse_site_time)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/machinerymax")
EVENTS = (FIX / "events_current.html").read_text()
EVENTS_CLOSED = (FIX / "events_closed.html").read_text()
EVENT = (FIX / "event_live.html").read_text()
EVENT_CLOSED = (FIX / "event_closed.html").read_text()
LOT = (FIX / "lot_live.html").read_text()
LOT_CLOSED = (FIX / "lot_closed.html").read_text()
HOME_CARDS = (FIX / "home_cards.html").read_text()
BASE = "https://machinerymax.com"


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(mm.requests, "get", boom)


class _Resp:
    def __init__(self, text="", status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise mm.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by URL prefix (longest first); records every URL."""
    def __init__(self, pages: dict[str, object]):
        self.pages, self.urls = pages, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.urls.append(url)
        ua = headers["User-Agent"]
        assert "BLACKWHOLE" not in ua and "black-whole" not in ua, "User-Agent must stay generic"
        assert "Authorization" not in headers and "Cookie" not in headers
        assert allow_redirects is False, "redirects are followed by hand, at the crawl pace"
        for bad in ("/Account/", "/RealTime/", "/signalr/", "/Listing/History", "/Listing/Action"):
            assert bad not in url, f"robots.txt disallows {bad}"
        for prefix in sorted(self.pages, key=len, reverse=True):
            if url.startswith(prefix):
                page = self.pages[prefix]
                return page if isinstance(page, _Resp) else _Resp(page)
        return _Resp("not found", 404)


def _adapter(pages):
    s = _Session(pages)
    return MachineryMaxAdapter(session=s, delay_s=0), s


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_event_list_and_next_page():
    events, nxt = parse_event_list(EVENTS)
    assert [e["event_id"] for e in events] == ["84636663", "84351508", "84702171"]
    assert events[0]["title"] == "Woodworking Machinery Auction - Pomona, CA"
    assert events[0]["location"]["state"] == "CA" and events[0]["lot_count"] == 41
    assert nxt == "/Events?ViewFilter=Current&page=1"
    closed, nxt = parse_event_list(EVENTS_CLOSED)
    assert closed[0]["event_id"] == "84400529" and nxt == "/Events?ViewFilter=Closed&page=1"


def test_event_page_facts_and_premium_stated_by_the_event():
    page = parse_event_page(EVENT)
    assert page["event_id"] == "84837379" and page["lot_count"] == 14
    assert page["buyer_premium_pct"] == 15.0          # "A 15% Buyer's Premium will be applied"
    assert len(page["cards"]) == 5                    # fixture keeps the first 5 of 14
    c = page["cards"][0]
    assert (c["native_id"], c["listing_id"], c["lot_number"]) == ("84837406", "84837407", "001")
    assert c["bid_count"] == 1 and c["end_text"] == "12/22/2026 09:00:00" and not c["closed"]
    # an event page without the premium block states none — never a guess
    assert parse_event_page(re.sub(r"Buyers Premium</h5>", "x", EVENT))["buyer_premium_pct"] is None


def test_live_cards_pass_the_contract():
    lots, nxt = MachineryMaxAdapter(session=object()).lots_from_event_page(EVENT)
    check_lots(lots, site="machinerymax")
    assert nxt is None and len(lots) == 5
    l = lots[0]
    assert l.title == 'SCMI "Sigma 85 Impact" Beam Saw' and l.native_id == "84837406"
    assert (l.current_bid, l.currency_code, l.bid_count) == (250.0, "USD", 1)
    assert (l.city, l.state) == ("Portland", "OR") and l.status == "STA" and not l.is_sold
    assert l.end_utc == datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)   # 09:00 PT (PST)
    assert (l.asset_id, l.account_id, l.auction_id) == synth_ids("machinerymax", "84837406", ordinal=18)
    assert l.account_id == -18
    assert l.hero_image_url.startswith("https://mmaxstorage.blob.core.windows.net/")
    assert l.raw["buyer_premium_pct"] == 15.0 and l.raw["event_id"] == "84837379"
    assert lots[3].bid_count == 0 and lots[3].current_bid == 50.0   # no bid: the opening price


def test_facts_only_no_description_is_stored():
    for html in (EVENT, EVENT_CLOSED):
        for l in MachineryMaxAdapter(session=object()).lots_from_event_page(html)[0]:
            assert l.description == ""
            assert not any("description" in k for k in l.raw)
            assert all(len(str(v)) <= 120 for v in l.raw.values())


def test_closed_cards_carry_the_final_price():
    lots, _ = MachineryMaxAdapter(session=object()).lots_from_event_page(EVENT_CLOSED)
    check_lots(lots, site="machinerymax")
    assert len(lots) == 9 and all(l.status == "CLO" and l.is_sold for l in lots)
    l = lots[0]
    assert l.native_id == "84516020" and l.current_bid == 4300.0 and l.bid_count == 45
    # the real end (soft close moved it from 10:00 to 10:20:31 PT)
    assert l.end_utc == datetime(2026, 12, 10, 18, 20, 31, tzinfo=timezone.utc)


def test_lot_pages_live_and_closed():
    a = MachineryMaxAdapter(session=object())
    live = parse_lot_page(LOT)
    assert live["native_id"] == "84837406" and live["status_label"] == "Active"
    assert live["reserve"] == "none" and len(live["_gallery"]) == 17
    snap = a.lot_to_snapshot(live, now=datetime(2026, 12, 11, tzinfo=timezone.utc))
    assert (snap.current_bid, snap.bid_count, snap.status) == (250.0, 1, "STA")
    assert snap.end_utc == datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)
    closed = parse_lot_page(LOT_CLOSED)
    assert closed["closed"] and closed["sold"] and closed["status_label"] == "Ended"
    snap = a.lot_to_snapshot(closed)
    assert (snap.current_bid, snap.bid_count, snap.status) == (4300.0, 45, "CLO")   # "Winning Bid"
    assert snap.end_utc == datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)       # scheduled close
    lot = a.card_to_lot(closed)
    assert lot.is_sold and lot.description == "" and lot.raw["event_id"] == "84400529"
    with pytest.raises(ValueError, match="no status label"):
        parse_lot_page(LOT.replace("awe-rt-ColoredStatus status-listing-style", "x"))


# ── time zone ────────────────────────────────────────────────────────────────

def test_time_zone_is_proven_by_the_fixture():
    """The home page cards state one instant twice: data-time (UTC) and
    data-action-time (site time). The site zone must map one to the other."""
    pairs = re.findall(r'data-time="([^"]+)".*?data-action-time="([^"]+)"', HOME_CARDS, re.S)
    assert len(pairs) == 2
    for utc_text, site_text in pairs:
        utc = datetime.strptime(utc_text, "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=timezone.utc)
        assert parse_site_time(site_text) == utc
    for page in (EVENTS, EVENTS_CLOSED, EVENT, EVENT_CLOSED, LOT, LOT_CLOSED, HOME_CARDS):
        assert mm.page_zone_label(page) == "PT"
    assert "timeZone: 'America/Los_Angeles'" in HOME_CARDS


def test_site_time_formats_and_dst():
    assert parse_site_time("12/11/2026 9:00:00 AM PT") == datetime(2026, 12, 11, 17, tzinfo=timezone.utc)
    assert parse_site_time("07/01/2026 09:00:00") == datetime(2026, 7, 1, 16, tzinfo=timezone.utc)  # PDT
    with pytest.raises(ValueError):
        parse_site_time("soon")


def test_wrong_or_missing_zone_label_fails_loud():
    a = MachineryMaxAdapter(session=object())
    with pytest.raises(ValueError, match="zone label"):
        a.lots_from_event_page(EVENT.replace("timeZoneLabel = 'PT'", "timeZoneLabel = 'ET'"))
    with pytest.raises(ValueError, match="zone label"):
        check_zone(EVENT.replace("timeZoneLabel", "x"))


# ── price fails loud ─────────────────────────────────────────────────────────

def test_price_missing_or_garbled_fails_loud_never_zero():
    a = MachineryMaxAdapter(session=object())
    card = parse_event_page(EVENT)["cards"][0]
    for bad in (None, "", "$<span class=\"NumberPart\"></span> USD",
                "$<span class=\"NumberPart\">N/A</span> USD",
                "$<span class=\"NumberPart\">-5.00</span> USD",
                "$<span class=\"NumberPart\">250.00</span>"):
        with pytest.raises(ValueError):
            a.card_to_lot({**card, "price_html": bad})
    with pytest.raises(ValueError):
        parse_money("Call for price", what="t")
    assert parse_money('$<span class="NumberPart">0.00</span> USD', what="t") == (0.0, "USD")


def test_mutilated_fixture_card_is_skipped_not_zeroed(capsys):
    """Empty the first card's price span: that lot is dropped loudly and the
    next card's price is not borrowed."""
    broken = EVENT.replace('<span class="NumberPart">250.00</span> USD', "", 1)
    lots, _ = MachineryMaxAdapter(session=object()).lots_from_event_page(broken)
    assert [l.native_id for l in lots][:1] == ["84838211"] and len(lots) == 4
    assert "skipping bad machinerymax lot" in capsys.readouterr().err
    a = MachineryMaxAdapter(session=object())
    with pytest.raises(ValueError):
        a.lot_to_snapshot(parse_lot_page(
            LOT_CLOSED.replace('<span class="NumberPart">4,300.00</span>', "")))
    for field in ("end_text", "bid_count", "title", "native_id"):
        with pytest.raises(ValueError):
            a.card_to_lot({**parse_event_page(EVENT)["cards"][0], field: None})


# ── adapter over a fake session ──────────────────────────────────────────────

def test_discover_is_bounded_and_remembers_ids():
    a, s = _adapter({f"{BASE}/Events?ViewFilter=Current": EVENTS, f"{BASE}/Event/Details/": EVENT})
    lots = list(a.discover(max_events=1))
    check_lots(lots, site="machinerymax")
    assert s.urls == [f"{BASE}/Events?ViewFilter=Current", f"{BASE}/Event/Details/84636663"]
    key = lot_key(lots[0].asset_id, lots[0].account_id, lots[0].auction_id)
    assert a._native_by_key[key] == "84837406"
    # the same cards from a second event are not yielded twice
    a, s = _adapter({f"{BASE}/Events?ViewFilter=Current": EVENTS, f"{BASE}/Event/Details/": EVENT})
    assert len(list(a.discover(max_events=2, max_pages=1))) == 5 and len(s.urls) == 3
    # default bound: 1 list page + 3 events, never the second list page
    a, s = _adapter({f"{BASE}/Events?ViewFilter=Current": EVENTS, f"{BASE}/Event/Details/": EVENT})
    list(a.discover())
    assert len(s.urls) == 4 and not any("page=" in u for u in s.urls)


def test_discover_filters_and_closed_view():
    pages = {f"{BASE}/Events?ViewFilter=Closed": EVENTS_CLOSED, f"{BASE}/Event/Details/": EVENT_CLOSED}
    a, s = _adapter(pages)
    lots = list(a.discover(closed=True, max_events=1, search_text="edgebander"))
    assert [l.native_id for l in lots] == ["84516020", "84510803"]
    assert s.urls[0] == f"{BASE}/Events?ViewFilter=Closed"
    a, _ = _adapter(pages)
    cut = datetime(2026, 12, 10, 18, 5, tzinfo=timezone.utc)
    assert [l.native_id for l in a.discover(closed=True, max_events=1, end_before=cut)] == ["84510803"]


def test_refetch_follows_the_redirect_by_hand_and_reads_the_final_price():
    a, s = _adapter({
        f"{BASE}/Event/LotDetails/84516020": _Resp(status=302, headers={"Location": "/Event/LotDetails/84516020/slug"}),
        f"{BASE}/Event/LotDetails/84516020/slug": LOT_CLOSED,
        f"{BASE}/Event/LotDetails/84837406": LOT,
    })
    ids = {n: synth_ids("machinerymax", n, ordinal=18) for n in ("84516020", "84837406", "999")}
    a.remember([type("L", (), dict(site="machinerymax", native_id=n, asset_id=i[0], account_id=i[1],
                                   auction_id=i[2]))() for n, i in ids.items()])
    snaps = a.refetch(list(ids.values()) + [(1, -18, 0)])       # 999 = 404, (1,-18,0) = unknown
    assert set(snaps) == {lot_key(*ids["84516020"]), lot_key(*ids["84837406"])}
    assert snaps[lot_key(*ids["84516020"])].current_bid == 4300.0
    assert f"{BASE}/Event/LotDetails/84516020/slug" in s.urls
    assert len(a.fetch_gallery(ids["84837406"][0], -18)) == 17
    assert a.fetch_gallery(5, -18) == []


@pytest.mark.parametrize("resp", [_Resp("Forbidden", 403), _Resp("slow down", 429),
                                  _Resp("<title>Just a moment...</title>", 200),
                                  _Resp("x", 503)])
def test_block_or_challenge_stops_the_run(resp):
    a, s = _adapter({f"{BASE}/Events": resp})
    with pytest.raises(RuntimeError):
        list(a.discover())
    assert len(s.urls) == 1
    a, _ = _adapter({f"{BASE}/Event/LotDetails/": resp})
    ids = synth_ids("machinerymax", "84837406", ordinal=18)
    a._native_by_key[lot_key(*ids)] = "84837406"
    with pytest.raises(RuntimeError):
        a.refetch([ids])
    with pytest.raises(RuntimeError):
        a.fetch_gallery(ids[0], ids[1])


def test_off_site_redirect_is_refused():
    a, _ = _adapter({f"{BASE}/Events": _Resp(status=302, headers={"Location": "https://example.com/x"})})
    with pytest.raises(RuntimeError, match="off-site"):
        list(a.discover())


def test_base_is_reusable_for_another_auctionworx_site():
    a = mm.AuctionWorxAdapter(base_url="https://example.test/", site="other", ordinal=99,
                              tz_name="America/Toronto", tz_label="ET", session=object())
    assert a.lot_url("12") == "https://example.test/Event/LotDetails/12"
    assert a.events_url(closed=True) == "https://example.test/Events?ViewFilter=Closed"
    with pytest.raises(ValueError, match="zone label"):
        a.lots_from_event_page(EVENT)                # a PT page is not read as ET


def test_live_pacing_floor_is_three_seconds():
    assert MachineryMaxAdapter(delay_s=0.1).delay_s == 3.0 and mm.DELAY_S >= 3.0
    assert "BLACKWHOLE" not in mm.UA
