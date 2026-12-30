"""Stress tests for the recorder sources new on BLACKWHOLE-35-feature-sources-live-2:
Utah State Surplus, NC State Surplus (Oracle APEX) and the Maxanet changes with the
tenants RestaurantEquipment.Bid, Restaurant Auction Company and Obenauf.

A test marked `# BUG:` FAILS on purpose: it shows a defect. Every other test guards a
property that holds. Random tests are seeded. No database, no network: the HTTP layer
(`requests.Session.request`) is replaced by a fake site, so the real `polite_get` /
`polite_post` (throttle, 429 window) run on a fake clock.
"""
import copy
import json
import random
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
import requests

from recorder import canary
from recorder.sources import base, maxanet as mx, nc_surplus as nc, utah_surplus as ut
from recorder.sources.base import FURNITURE_TERMS, SourceFetchFailed
from recorder.sources.obenauf import ObenaufSource
from recorder.sources.restaurant_auction_company import RestaurantAuctionCompanySource
from recorder.sources.restaurant_equipment_bid import RestaurantEquipmentBidSource
from recorder.sources.wisconsin_surplus import WisconsinSurplusSource
from tests.recorder.test_maxanet import as_served

FIX = Path(__file__).resolve().parents[1] / "recorder" / "fixtures"
UTC = timezone.utc
SEED = 20261230

UT_ROWS = json.loads(json.loads((FIX / "utah_surplus/lots_open.json").read_text()))["Table"]
UT_SOLD = json.loads(json.loads((FIX / "utah_surplus/lots_sold.json").read_text()))["Table"]
UT_CHAIR = next(r for r in UT_ROWS if r["LotID"] == 34427)
UT_LOT_PAGE = (FIX / "utah_surplus/lot_34427.html").read_text()
UT_THIRD_PARTY = (FIX / "utah_surplus/lot_34416_third_party.html").read_text()
NC_HOME = (FIX / "nc_surplus/home.html").read_text()
NC_TOKENS = nc.parse_home(NC_HOME)
NC_CARDS = nc.parse_cards((FIX / "nc_surplus/cards_all.json").read_text(), NC_TOKENS["columns"])[0]
NC_ITEM = (FIX / "nc_surplus/item_active_bid_66076.html").read_text()
# CHANGED with the fix (2026-12-30): this fixture is hand-trimmed — it says "Showing 1 - 44 of
# 44 entries" and holds 12 cards, with the pager block after the list cut off. The adapter now
# refuses a page whose card count differs from its own count line (the truncation and
# renamed-link bugs below), so the trimmed file is read `as_served`: "1 - 12 of 44" plus the
# pager input, i.e. a page that is complete for the cards it holds. The file is not changed.
MX_SEARCH = as_served((FIX / "maxanet/search_current_chairs.html").read_text())
MX_DETAIL = (FIX / "maxanet/item_detail_15590736.html").read_text()
OB_SEARCH = (FIX / "maxanet/obenauf_search_current_chairs.html").read_text()

LOGIN_PAGE = '<html lang="en"><body><form action="/login"><input name="password" type="password"></form></body></html>'
CHALLENGE_PAGE = ('<html lang="en"><head><title>Just a moment...</title></head><body>'
                  '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script></body></html>')
BROKEN_DOCS = {"login page": LOGIN_PAGE, "challenge page": CHALLENGE_PAGE,
               "200 with an error body": '{"error":"Internal Server Error"}', "empty JSON": "{}",
               "JSON null": "null", "JSON array": "[]", "empty body": "", "JSON string": '"oops"'}


class Runaway(BaseException):
    """More requests than any budget allows. A BaseException: nothing can swallow it."""


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Resp:
    def __init__(self, text="", status=200, headers=None, url="", history=None):
        self.text, self.status_code, self.headers = text, status, headers or {}
        self.content, self.url, self.history = text.encode(), url, history or []

    def json(self):
        return json.loads(self.text)


class Net:
    """The fake internet. handler(method, url, kw, n) -> Resp or raises."""

    def __init__(self, monkeypatch, handler, limit=400):
        self.calls, self.clock, self.handler, self.limit = [], Clock(), handler, limit
        monkeypatch.setattr(base, "time", self.clock)
        monkeypatch.delenv(base.PROXY_HOSTS_ENV, raising=False)
        base._rate_limited_until.clear()
        base._last_request_at.clear()
        net = self

        def request(_session, method, url, **kw):
            return net._do(method.upper(), url, kw)
        monkeypatch.setattr(requests.sessions.Session, "request", request)

    def _do(self, method, url, kw):
        if kw.get("params"):
            url = url + ("&" if "?" in url else "?") + "&".join(f"{k}={v}" for k, v in kw["params"].items())
        self.calls.append((method, url, kw, self.clock.t))
        if len(self.calls) > self.limit:
            raise Runaway(f"{len(self.calls)} requests")
        ua = (kw.get("headers") or {}).get("User-Agent", "")
        assert not re.search(r"(?i)blackwhole|black-whole|surpluslens|abdel|nasser|@", ua), "operator named in a header"
        resp = self.handler(method, url, kw, len(self.calls))
        resp.url = resp.url or url
        return resp

    def to(self, part):
        return [c for c in self.calls if part in c[1]]

    def gaps(self, host):
        times = [c[3] for c in self.calls if urlsplit(c[1]).netloc == host]
        return [b - a for a, b in zip(times, times[1:])]


def problems(obs) -> list[str]:
    try:
        return canary.observation_problems(obs.source, [obs])
    except Exception as e:  # noqa: BLE001
        return [f"the canary's own check crashed: {type(e).__name__}"]


# ── fake Utah site ───────────────────────────────────────────────────────────

def ut_body(rows) -> str:
    return json.dumps(json.dumps({"Table": rows}))


def ut_row(n, **over):
    return dict(UT_CHAIR, LotID=40000 + n, LotName=f"Lot of {n + 2} Tan Office Chairs", **over)


def ut_site(rows, *, lot_page=None, sold=None, bids=None, feed=None):
    def handler(method, url, kw, n):
        if url.startswith(ut.LOTS_URL):
            return Resp(ut_body(rows)) if feed is None else feed
        if url.startswith(ut.SOLD_URL):
            return Resp(ut_body(sold or []))
        if url.startswith(ut.BIDHISTORY_URL):
            return bids or Resp(ut_body([{"BidID": 1, "BidderNumber": "B-4242", "IndivID": 99}]))
        if url.startswith(ut.LOT_URL):
            if lot_page is not None:
                return lot_page
            lot_id = parse_qs(urlsplit(url).query)["id"][0]
            return Resp(f'<html><input type="hidden" id="LotID" value="{lot_id}" /></html>')
        raise AssertionError(f"unexpected request {url}")
    return handler


# ── fake NC site ─────────────────────────────────────────────────────────────

NC_ORDER = sorted(NC_TOKENS["columns"], key=NC_TOKENS["columns"].get)


def nc_cards_body(cards, total=None) -> str:
    values = [[c.get(name) for name in NC_ORDER] for c in cards]
    return '"fetchedData":' + json.dumps({"values": values, "firstRow": 1,
                                          "totalRows": len(cards) if total is None else total})


def nc_card(n, **over):
    return dict(NC_CARDS[0], AUCTION_ID=str(70000 + n), CARD_DESC=f"Lot of {n + 2} stacking chairs, Raleigh, NC",
                CARD_TEXT="FURNITURE", **over)


def nc_site(cards_answer, *, home=None, item=None):
    def handler(method, url, kw, n):
        if url.startswith(nc.AJAX_URL):
            return cards_answer(kw, n) if callable(cards_answer) else cards_answer
        if ":4001:" in url:
            return item if item is not None else Resp(NC_ITEM)
        if url.startswith(nc.HOME_URL):
            return home if home is not None else Resp(NC_HOME)
        raise AssertionError(f"unexpected request {url}")
    return handler


# ── fake Maxanet site ────────────────────────────────────────────────────────

def mx_site(search, *, landing=None, detail=None):
    def handler(method, url, kw, n):
        path = urlsplit(url).path
        if path == "/Public":
            return landing or Resp("<html>ok</html>")
        if "GetGlobalSearchResults" in path:
            return search(url, n) if callable(search) else search
        if "AuctionItemDetail" in path:
            return detail or Resp(MX_DETAIL)
        raise AssertionError(f"unexpected request {url}")
    return handler


MX_TENANTS = [RestaurantEquipmentBidSource, RestaurantAuctionCompanySource, ObenaufSource, WisconsinSurplusSource]


# ═════════════════════════════════════════════════════════════════════════════
# 1. Mutation of fixtures
# ═════════════════════════════════════════════════════════════════════════════

DELETE = object()
VALUES = [DELETE, None, "", [], {}, "abc", 5, 3.7, True, 10 ** 30, "<b>x</b>", -5, "N/A",
          "$1,234.50 CAD", "1.234,50", float("nan"), "NaN", "9" * 400]


def _row_violations(rec, to_obs, skip=()) -> list[str]:
    """A mutated row must become a well-formed Observation (the canary's own check)
    or raise SourceFetchFailed. Any other exception ends the source's whole run."""
    out = []
    for key in sorted(rec):
        if key in skip:
            continue
        for value in VALUES:
            m = copy.deepcopy(rec)
            if value is DELETE:
                m.pop(key)
            else:
                m[key] = value
            shown = "<deleted>" if value is DELETE else repr(value)[:20]
            try:
                obs = to_obs(m)
            except SourceFetchFailed:
                continue
            except Exception as e:  # noqa: BLE001
                out.append(f"{key}={shown}: {type(e).__name__}")
                continue
            found = problems(obs)
            if found:
                out.append(f"{key}={shown}: {found[0][:70]}")
            elif obs.current_bid is not None and (obs.current_bid.is_nan() or obs.current_bid.is_infinite()):
                out.append(f"{key}={shown}: price {obs.current_bid}")
            elif obs.source_lot_id in ("None", "", "[]", "{}") or not obs.source_lot_id.isascii():
                out.append(f"{key}={shown}: lot id {obs.source_lot_id!r}")
    return out


def _report(bad) -> str:
    return f"{len(bad)} bad outcome(s); first: " + " | ".join(bad[:10])


def test_utah_row_mutations_give_an_observation_or_a_fetch_failure():
    # BUG: _to_observation() raises KeyError (no LotID), TypeError (LotLocationLine3 not a
    # string) on a changed row — discover() and poll() do not catch them, so one row ends the
    # run; `CurrentPrice` "NaN" becomes Decimal('NaN'), which also crashes the canary's check;
    # a negative price and `NumberOfBids: true` go through as they are.
    bad = _row_violations(UT_CHAIR, ut._to_observation)
    assert not bad, _report(bad)


def test_nc_card_mutations_give_an_observation_or_a_fetch_failure():
    # BUG: _card_observation() raises TypeError when CARD_DESC or CARD_PRICE is not a string
    # (APEX can send a number), KeyError without AUCTION_ID, and stores a null AUCTION_ID as
    # the lot id "None". discover() catches none of it.
    bad = _row_violations(NC_CARDS[0], nc._card_observation)
    assert not bad, _report(bad)


@pytest.mark.parametrize("doc", sorted(BROKEN_DOCS))
def test_utah_broken_feed_is_a_fetch_failure(doc, monkeypatch):
    net = Net(monkeypatch, ut_site([], feed=Resp(BROKEN_DOCS[doc])))
    with pytest.raises(SourceFetchFailed):
        ut.UtahSurplusSource().discover()
    assert len(net.calls) == 1


def test_utah_truncated_feed_is_a_fetch_failure(monkeypatch):
    rng = random.Random(SEED)
    body = ut_body(UT_ROWS)
    for cut in sorted(rng.sample(range(1, len(body) - 1), 40)):
        Net(monkeypatch, ut_site([], feed=Resp(body[:cut])))
        with pytest.raises(SourceFetchFailed):
            ut.UtahSurplusSource().discover()


def test_utah_clean_empty_feed_is_an_empty_answer(monkeypatch):
    Net(monkeypatch, ut_site([]))
    assert ut.UtahSurplusSource().discover() == []


def test_utah_feed_with_renamed_keys_is_not_a_clean_empty_result(monkeypatch):
    # BUG: discover() keeps a row only when it has `LotID` and matches the furniture terms on
    # `LotName`/`ItemName`/`LotDescription`. When the site renames those keys, every one of
    # the 67 rows is dropped and discover() returns [] — "fetched fine, 0 matches". The
    # breaker counts it as a success; utah_surplus is not in the canary's EXPECT_LOTS.
    for old, new in (("LotID", "LotId"), ("LotName", "Title")):
        rows = [{(new if k == old else k): v for k, v in ut_row(i).items()} for i in range(67)]
        if old == "LotName":
            for r in rows:
                r.update(ItemName="", LotDescription="")
        Net(monkeypatch, ut_site(rows))
        with pytest.raises(SourceFetchFailed):
            ut.UtahSurplusSource().discover()


def test_utah_duplicate_rows_are_read_once(monkeypatch):
    # BUG: the open feed is not de-duplicated. A lot listed twice costs two lot-page requests
    # and comes back as two Observations with the same source_lot_id.
    net = Net(monkeypatch, ut_site([ut_row(1), ut_row(1), ut_row(2)]))
    out = ut.UtahSurplusSource().discover()
    assert len(net.to(ut.LOT_URL)) == 2 and len({o.source_lot_id for o in out}) == len(out) == 2


@pytest.mark.parametrize("doc", sorted(BROKEN_DOCS))
def test_nc_broken_landing_page_or_cards_answer_is_a_fetch_failure(doc, monkeypatch):
    Net(monkeypatch, nc_site(Resp(nc_cards_body([nc_card(1)])), home=Resp(BROKEN_DOCS[doc])))
    with pytest.raises(SourceFetchFailed):
        nc.NCSurplusSource().discover()
    net = Net(monkeypatch, nc_site(Resp(BROKEN_DOCS[doc])))
    with pytest.raises(SourceFetchFailed):
        nc.NCSurplusSource().discover()
    assert len(net.calls) == 2


def test_nc_truncated_cards_answer_is_a_fetch_failure(monkeypatch):
    rng = random.Random(SEED)
    body = nc_cards_body([nc_card(i) for i in range(30)])
    for cut in sorted(rng.sample(range(1, len(body) - 1), 40)):
        Net(monkeypatch, nc_site(Resp(body[:cut])))
        with pytest.raises(SourceFetchFailed):
            nc.NCSurplusSource().discover()


def test_nc_a_missing_card_column_is_a_fetch_failure(monkeypatch):
    for column in nc.CARD_COLUMNS:
        Net(monkeypatch, nc_site(Resp(nc_cards_body([nc_card(1)])), home=Resp(NC_HOME.replace(f'"{column}"', '"X"'))))
        with pytest.raises(SourceFetchFailed):
            nc.NCSurplusSource().discover()


def test_nc_cards_fetch_is_a_form_post_on_one_session(monkeypatch):
    net = Net(monkeypatch, nc_site(Resp(nc_cards_body([nc_card(i) for i in range(3)]))))
    out = nc.NCSurplusSource().discover()
    assert len(out) == 3 and all(not problems(o) for o in out)
    (method, url, kw, _t), = net.to(nc.AJAX_URL)
    assert method == "POST" and kw.get("json") is None and set(kw["data"]) >= {"p_flow_id", "p_instance", "p_json"}
    assert json.loads(kw["data"]["p_json"])["regions"][0]["fetchData"]["maxRows"] == nc.PAGE_SIZE
    assert urlsplit(url).netloc == nc.HOST and not {"Authorization", "Cookie"} & set(kw["headers"])


def test_nc_row_count_that_never_arrives_is_a_bounded_fetch_failure(monkeypatch):
    net = Net(monkeypatch, nc_site(lambda kw, n: Resp(nc_cards_body([nc_card(n * 1000 + i) for i in range(100)],
                                                                    total=10 ** 9))))
    with pytest.raises(SourceFetchFailed):
        nc.NCSurplusSource().discover()
    assert len(net.calls) == 1 + nc.MAX_PAGES
    net = Net(monkeypatch, nc_site(Resp(nc_cards_body([], total=365))))
    with pytest.raises(SourceFetchFailed):
        nc.NCSurplusSource().discover()
    assert len(net.calls) == 2


def test_nc_the_same_page_served_again_is_not_the_whole_catalog(monkeypatch):
    # BUG: _fetch_catalog() counts rows, not lots. A server that ignores `firstRow` and serves
    # the same 100 cards every time (the adapter's own notes say this server ignores maxRows)
    # reaches totalRows=365 after four pages: discover() returns 100 lots four times over and
    # reports the catalog as complete. 265 lots are missing and nothing says so.
    page = Resp(nc_cards_body([nc_card(i) for i in range(100)], total=365))
    Net(monkeypatch, nc_site(page))
    try:
        out = nc.NCSurplusSource().discover()
    except SourceFetchFailed:
        return
    ids = [o.source_lot_id for o in out]
    assert len(ids) == len(set(ids)) == 365, f"{len(ids)} observations, {len(set(ids))} distinct lots of 365"


def test_maxanet_page_that_is_not_a_search_result_is_a_fetch_failure(monkeypatch):
    for doc in BROKEN_DOCS.values():
        Net(monkeypatch, mx_site(Resp(doc)))
        with pytest.raises(SourceFetchFailed):
            ObenaufSource().discover()


@pytest.mark.parametrize("cls", [RestaurantEquipmentBidSource, ObenaufSource])
def test_maxanet_cards_that_no_longer_parse_are_not_a_clean_empty_result(cls, monkeypatch):
    # BUG: a search page keeps its `search-listitem` wrapper and its "Showing 1 - 44 of 44
    # entries" line, but the cards' detail link changed (`AuctionItemDetail` renamed).
    # parse_search() returns 0 items and the entry count it parsed is thrown away
    # (`items, total_pages, _ = …`): discover() prints a WARNING and returns [] — a clean
    # "0 matches" to the breaker, and `ok` to the canary (not in EXPECT_LOTS).
    page = MX_SEARCH.replace("AuctionItemDetail", "ItemDetail2")
    assert mx.parse_search(page)[2] == 44 and mx.parse_search(page)[0] == []
    Net(monkeypatch, mx_site(Resp(page)))
    with pytest.raises(SourceFetchFailed):
        cls().discover()


def test_maxanet_truncated_search_page_is_not_a_short_result(monkeypatch):
    # BUG: same cause. A search page cut off in the middle still has `search-listitem`; the
    # pager input is gone, so total_pages falls back to 1 and the sweep stops. The page said
    # "of 44 entries"; a handful are read and no failure is recorded.
    full = len(mx.parse_search(MX_SEARCH)[0])
    silent = []
    for cut in (len(MX_SEARCH) // 4, len(MX_SEARCH) // 2):
        page = MX_SEARCH[:cut]
        assert "search-listitem" in page
        Net(monkeypatch, mx_site(Resp(page)))
        try:
            got = WisconsinSurplusSource().discover()
        except SourceFetchFailed:
            continue
        if len(got) < full:
            silent.append((cut, len(got), full))
    assert not silent, f"(cut, lots read, lots on the whole page): {silent}"


def test_every_fixture_observation_passes_the_canarys_check():
    obs = [ut._to_observation(r) for r in UT_ROWS] + [nc._card_observation(c) for c in NC_CARDS[:60]]
    obs.append(nc._item_observation("66076", nc.parse_item(NC_ITEM)))
    for cls, html in ((WisconsinSurplusSource, MX_SEARCH), (ObenaufSource, OB_SEARCH)):
        obs += [cls()._observation_from_card(i) for i in mx.parse_search(html)[0]]
    assert len(obs) > 70
    for o in obs:
        assert problems(o) == [], o.source_lot_id
        assert o.end_date is None or o.end_date.tzinfo is not None
        json.dumps(o.raw)


# ═════════════════════════════════════════════════════════════════════════════
# 2. HTTP behaviour: stop rules, pace, budgets
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_utah_discover_stops_at_the_first_refusal(status, monkeypatch):
    net = Net(monkeypatch, ut_site([ut_row(i) for i in range(6)], feed=Resp("no", status)))
    with pytest.raises(SourceFetchFailed):
        ut.UtahSurplusSource().discover()
    assert len(net.calls) == 1
    net = Net(monkeypatch, ut_site([ut_row(i) for i in range(6)], lot_page=Resp("no", status)))
    with pytest.raises(SourceFetchFailed):
        ut.UtahSurplusSource().discover()
    assert len(net.calls) == 2


@pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError])
def test_utah_and_nc_do_not_retry_a_timeout_or_a_reset(exc, monkeypatch):
    def handler(method, url, kw, n):
        raise exc("reset")
    for source in (ut.UtahSurplusSource(), nc.NCSurplusSource()):
        net = Net(monkeypatch, handler)
        with pytest.raises(SourceFetchFailed):
            source.discover()
        assert len(net.calls) == 1


def test_a_429_ends_every_further_request_to_the_host(monkeypatch):
    """The shared 429 window (recorder/sources/base.py) holds for the new sources."""
    lots = [{"source_lot_id": str(50000 + i), "end_date": None} for i in range(8)]
    limited = Resp("slow down", 429, {"Retry-After": "120"})
    net = Net(monkeypatch, ut_site([], sold=[dict(UT_SOLD[0], LotID=50000 + i) for i in range(8)], bids=limited))
    ut.UtahSurplusSource().poll(lots)
    assert len(net.to(ut.BIDHISTORY_URL)) == 1
    net = Net(monkeypatch, nc_site(None, item=limited))
    nc.NCSurplusSource().poll(lots)
    assert len(net.to(":4001:")) == 1
    net = Net(monkeypatch, mx_site(limited))
    with pytest.raises(SourceFetchFailed):
        ObenaufSource().discover()
    assert len(net.to("GetGlobalSearchResults")) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_utah_poll_stops_asking_after_a_refusal(status, monkeypatch):
    # BUG: poll() asks the bid-history route once per sold lot and ignores the answer's
    # status (`_bid_count` returns None, the loop goes on). After a 401/403 it sends one more
    # refused request per lot — 8 here, one per tracked lot that closed in a real run.
    lots = [{"source_lot_id": str(50000 + i), "end_date": None} for i in range(8)]
    net = Net(monkeypatch, ut_site([], sold=[dict(UT_SOLD[0], LotID=50000 + i) for i in range(8)],
                                   bids=Resp("no", status)))
    ut.UtahSurplusSource().poll(lots)
    assert len(net.to(ut.BIDHISTORY_URL)) == 1, f"{len(net.to(ut.BIDHISTORY_URL))} requests after HTTP {status}"


@pytest.mark.parametrize("answer", ["401", "403", "challenge page"])
def test_nc_poll_stops_asking_after_a_refusal(answer, monkeypatch):
    # BUG: poll() leans on PollBudget alone: 10 failures in a row before it stops. So a 401,
    # a 403 or a challenge page on the first lot page is followed by 9 more requests.
    item = Resp(CHALLENGE_PAGE) if answer == "challenge page" else Resp("no", int(answer))
    lots = [{"source_lot_id": str(66000 + i), "end_date": None} for i in range(30)]
    net = Net(monkeypatch, nc_site(None, item=item))
    nc.NCSurplusSource().poll(lots)
    assert len(net.calls) == 1, f"{len(net.calls)} requests after a {answer}"


@pytest.mark.parametrize("cls", [RestaurantEquipmentBidSource, RestaurantAuctionCompanySource, ObenaufSource])
@pytest.mark.parametrize("answer", ["401", "403", "challenge page", "login page"])
def test_maxanet_sweep_stops_asking_after_a_refusal(cls, answer, monkeypatch):
    # BUG: _sweep() runs one search per FURNITURE_TERMS entry and `break`s only out of the
    # CURRENT term when a search fails. A 401/403 or a challenge page on the first search is
    # followed by one more search per remaining term (6 in all) before discover() raises.
    page = {"challenge page": Resp(CHALLENGE_PAGE), "login page": Resp(LOGIN_PAGE)}.get(answer) or Resp("no", int(answer))
    net = Net(monkeypatch, mx_site(page))
    with pytest.raises(SourceFetchFailed):
        cls().discover()
    assert len(net.to("GetGlobalSearchResults")) == 1, \
        f"{len(net.to('GetGlobalSearchResults'))} searches after a {answer}"


def test_maxanet_poll_stops_asking_after_a_refusal(monkeypatch):
    # BUG: poll() too: 10 refused detail requests (PollBudget) before it gives up.
    lots = [{"source_lot_id": f"auc{i}|item{i}", "end_date": None} for i in range(30)]
    net = Net(monkeypatch, mx_site(Resp(MX_SEARCH), detail=Resp("no", 403)))
    ObenaufSource().poll(lots)
    assert len(net.to("AuctionItemDetail")) == 1, f"{len(net.to('AuctionItemDetail'))} requests after a 403"


@pytest.mark.parametrize("cls", MX_TENANTS)
def test_maxanet_sweep_is_bounded_on_a_pager_that_never_ends(cls, monkeypatch):
    # CHANGED with the fix: MX_SEARCH now carries a pager input (`as_served`), so the endless
    # pager is written into it instead of appended after it (the first input wins).
    page = MX_SEARCH.replace('id="Pager_TotalPages" value="1"', 'id="Pager_TotalPages" value="1000000000"')
    assert mx.parse_search(page)[1] == 10 ** 9
    net = Net(monkeypatch, mx_site(Resp(page)), limit=200)
    cls().discover()
    assert len(net.calls) == 1 + len(FURNITURE_TERMS) * mx.MAX_SEARCH_PAGES
    host = urlsplit(cls.HOST).netloc
    assert {urlsplit(c[1]).netloc for c in net.calls} == {host}
    assert all(g >= base.host_interval(host) for g in net.gaps(host))


def test_the_pace_holds_between_every_pair_of_requests(monkeypatch):
    net = Net(monkeypatch, ut_site([ut_row(i) for i in range(8)]))
    ut.UtahSurplusSource().discover()
    assert len(net.calls) == 9 and all(g >= 1.0 for g in net.gaps("spoaucv2.dts.utah.gov"))
    net = Net(monkeypatch, nc_site(lambda kw, n: Resp(nc_cards_body([nc_card(n * 1000 + i) for i in range(100)],
                                                                    total=250))))
    nc.NCSurplusSource().discover()
    assert len(net.calls) == 4 and all(g >= 2.0 for g in net.gaps(nc.HOST)), net.gaps(nc.HOST)


def test_utah_discover_has_a_request_budget(monkeypatch):
    # BUG: discover() fetches the lot page of EVERY furniture match to look for the GovDeals
    # mirror text, with no cap. The feed decides the count: 300 matching rows = 301 requests
    # (5 minutes at the 1 s floor), 3,000 rows = 3,001. Nothing bounds it.
    net = Net(monkeypatch, ut_site([ut_row(i) for i in range(300)]), limit=1000)
    ut.UtahSurplusSource().discover()
    assert len(net.calls) <= 100, f"{len(net.calls)} requests in one discover()"


# ═════════════════════════════════════════════════════════════════════════════
# 3. Time
# ═════════════════════════════════════════════════════════════════════════════

def _instants(rng, n=300):
    start = datetime(2026, 3, 1, tzinfo=UTC)
    out = [start + timedelta(minutes=rng.randrange(0, 60 * 24 * 380)) for _ in range(n)]
    for day in (datetime(2026, 3, 8, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC), datetime(2027, 3, 14, tzinfo=UTC)):
        out += [day + timedelta(minutes=30 * k) for k in range(0, 2 * 14)]
    return [i.replace(second=0, microsecond=0) for i in out]


@pytest.mark.parametrize("name,parse,fmt,zone", [
    ("utah", ut._parse_close, "%m/%d/%Y %I:%M %p", "America/Denver"),
    ("nc", nc.parse_site_time, "%m/%d/%Y %H:%M:%S", "America/New_York"),
    ("maxanet card", mx.parse_auc_date, "%m/%d/%Y %H:%M:%S", "America/Chicago"),
    ("maxanet detail", mx.parse_enddate, "%Y-%m-%d %I:%M:%S %p", "America/Chicago"),
])
def test_site_time_is_right_across_a_year_and_both_dst_changes(name, parse, fmt, zone):
    tz = ZoneInfo(zone)
    for instant in _instants(random.Random(SEED)):
        local = instant.astimezone(tz)
        got = parse(local.strftime(fmt))
        if local.fold:                                  # the repeated hour has two answers
            assert got in (instant, instant - timedelta(hours=1))
        else:
            assert got == instant, local.strftime(fmt)
    midnight = datetime(2026, 12, 31, 0, 0, tzinfo=tz)
    noon = datetime(2026, 12, 31, 12, 0, tzinfo=tz)
    assert parse(midnight.strftime(fmt)) == midnight.astimezone(UTC)
    assert parse(noon.strftime(fmt)) == noon.astimezone(UTC)


@pytest.mark.parametrize("parse", [ut._parse_close, nc.parse_site_time, mx.parse_auc_date, mx.parse_enddate],
                         ids=["utah", "nc", "maxanet card", "maxanet detail"])
@pytest.mark.parametrize("text", ["", None, "soon", "Jan 7", "01/07 04:00 PM", "12/28", "13/45/2026 04:00 PM",
                                  "2027-01-07T16:00:00Z", "01/07/27 16:00:00", "7 janvier 2027 16:00:00", "0"])
def test_an_unparseable_or_yearless_time_is_none_never_now(parse, text):
    assert parse(text) is None


@pytest.mark.parametrize("name,parse,text", [
    ("utah", ut._parse_close, "03/08/2026 02:30 AM"),
    ("nc", nc.parse_site_time, "03/08/2026 02:30:00"),
    ("maxanet", mx.parse_auc_date, "03/08/2026 02:30:00"),
])
def test_a_wall_time_that_does_not_exist_is_refused(name, parse, text):
    # BUG: 2:30 a.m. on 8 March 2026 exists in no US zone with DST. Each parser attaches the
    # zone with datetime.replace(tzinfo=…) and returns an instant for it. NC matters most: the
    # site says "Eastern Standard Time", the adapter reads America/New_York (DST-aware) on
    # winter-only evidence. If the server really runs on fixed EST it WILL print such a time
    # in March, and every summer close is then read one hour early — this is the only sign.
    assert parse(text) is None


# ═════════════════════════════════════════════════════════════════════════════
# 4. Money
# ═════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("value,want", [(120.5, "120.5"), (0, "0"), ("1250.5", "1250.5"), (10 ** 12, "1000000000000"),
                                        ("", None), (None, None), ("Free", None), ("N/A", None), (True, None)])
def test_utah_money_guards(value, want):
    assert ut._money(value) == (Decimal(want) if want is not None else None)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", float("nan"), float("inf"), "-5", -5, "1e3", "sNaN"])
def test_utah_money_refuses_what_is_not_an_amount(value):
    # BUG: _money() is Decimal(str(value)) with no range check. "NaN", "Infinity", a negative
    # number and "1e3" all become the lot's current_bid. Decimal('NaN') cannot be compared, so
    # it also crashes recorder.canary.observation_problems for the whole run.
    got = ut._money(value)
    assert got is None or (got.is_finite() and got >= 0 and "E" not in str(got)), repr(got)


@pytest.mark.parametrize("value", ["$1,250.00", "1,250", "$0", "CA$ 120.00", "USD 5"])
def test_utah_price_the_site_shows_is_not_dropped_without_a_word(value):
    # BUG: the feed sends CurrentPrice as a number today. If it ever sends a formatted string,
    # _money() returns None for every lot: the price is gone, discover() succeeds, nothing is
    # logged. A price that is there but unreadable must fail loud (house rule), not read None.
    row = dict(UT_CHAIR, CurrentPrice=value)
    try:
        obs = ut._to_observation(row)
    except (SourceFetchFailed, ValueError):
        return
    assert obs.current_bid is not None, f"CurrentPrice {value!r} stored as no price"


@pytest.mark.parametrize("text,want", [("$5,005.05", "5005.05"), ("$100.00", "100.00"), ("$0.00", "0.00"),
                                       ("", None), (None, None), ("Free", None), ("N/A", None)])
def test_nc_money_guards(text, want):
    assert nc._money(text) == (Decimal(want) if want is not None else None)


@pytest.mark.parametrize("text,misread", [("-5", "5"), ("1e3", "13"), ("$1.250,00", "1.25000"), ("120,00 $", "12000"),
                                          ("$5,005.05 (3 bids)", "5005.053"), ("$100.00 - $200.00", "100.00200.00"),
                                          ("Lot 12: $5.00", "125.00")])
def test_nc_money_does_not_glue_digits_together(text, misread):
    # BUG: _money() deletes every character that is not a digit or a dot and reads what is
    # left. A minus sign is dropped ("-5" -> 5), "1e3" is 13, a decimal comma is read 100x
    # too high, and any second number in the cell is glued on ("$5,005.05 (3 bids)" ->
    # 5005.053). Same code in maxanet._money. A garbled amount must not become a price.
    assert nc._money(text) is None, f"{text!r} read as {nc._money(text)}"


def _mx_card_price(html):
    item = next(i for i in mx.parse_search(html)[0] if i["lot_number"] == "Lot - 45662")
    return item["price"], item["price_label"]


def test_maxanet_price_is_the_bid_line_and_no_neighbour():
    assert _mx_card_price(MX_SEARCH) == (Decimal("165.00"), "Current")
    for noise in ("Bid Increment : 99999.00 ", "Starting Bid : 88888.00 ", "Buyer's Premium : 77777.00 ",
                  "Min Bid : 66666.00 ", "Next Bid : 55555.00 "):
        assert _mx_card_price(MX_SEARCH.replace("Current Bid : 165.00", noise + "Current Bid : 165.00")) \
            == (Decimal("165.00"), "Current")


def test_maxanet_a_lot_title_cannot_set_the_price():
    # BUG: the price is the FIRST "(Current|Final|High|Winning) Bid : N" anywhere in the
    # card's text, and the title comes before the price line. A title that holds such a phrase
    # ("High Bid: 99999 …" — seller-written text) becomes the lot's price.
    page = MX_SEARCH.replace("Lot of 60 Metal Folding Chairs with Cart",
                             "Folding Chairs - last sale high bid: 99999.00 - with Cart")
    assert _mx_card_price(page)[0] == Decimal("165.00")


@pytest.mark.parametrize("shown", ["$165.00", "USD 165.00"])
def test_maxanet_a_price_in_another_format_is_not_dropped_or_misread(shown):
    # BUG: "Current Bid : $165.00" does not match _MONEY_RE (a digit must follow the colon):
    # the card comes back with price None and no error. "1.250,00" is read as 1.250.
    price, _label = _mx_card_price(MX_SEARCH.replace("Current Bid : 165.00", f"Current Bid : {shown}"))
    assert price in (Decimal("165.00"), Decimal("1250.00")), f"{shown!r} read as {price!r}"


@pytest.mark.parametrize("shown", ["1.250,00", "-5.00"])
def test_maxanet_a_price_that_is_not_a_us_amount_refuses_the_card(shown, monkeypatch):
    # CHANGED with the fix: these two were parameters of the test above, which wanted 165.00 or
    # 1250.00 back. Neither can be right: "-5.00" is no price at all, and "1.250,00" on a US
    # dollar site is ambiguous (1,250.00 or a typo) — reading it as 1250.00 would invent a
    # price. The real rule: a price line that is there but is not one strict US amount refuses
    # the card. It is not stored with price None, and the sweep logs the skipped count.
    page = MX_SEARCH.replace("Current Bid : 165.00", f"Current Bid : {shown}")
    items = mx.parse_search(page)[0]
    assert "Lot - 45662" not in [i["lot_number"] for i in items] and len(items) == 11
    Net(monkeypatch, mx_site(Resp(page)))
    out = WisconsinSurplusSource().discover()
    assert out and all(o.current_bid is not None and o.current_bid >= 0 for o in out)


def test_nc_no_bid_lot_is_zero_bids_and_a_card_never_claims_a_count():
    no_bid = nc._item_observation("66011", nc.parse_item((FIX / "nc_surplus/item_active_nobid_66011.html").read_text()))
    assert no_bid.bid_count == 0 and no_bid.current_bid is None
    with_bid = nc._item_observation("66076", nc.parse_item(NC_ITEM))
    assert with_bid.bid_count is None and with_bid.current_bid == Decimal("2.75")
    assert with_bid.current_bid != Decimal(nc.parse_item(NC_ITEM)["fields"]["P4001_CURRENT_BID_INCREMENT"])
    assert nc._card_observation(NC_CARDS[0]).bid_count is None


# ═════════════════════════════════════════════════════════════════════════════
# 5. Scope filters
# ═════════════════════════════════════════════════════════════════════════════

def test_utah_skips_lots_mirrored_to_govdeals(monkeypatch):
    assert ut.THIRD_PARTY_MARKER in UT_THIRD_PARTY and ut.THIRD_PARTY_MARKER not in UT_LOT_PAGE
    rows = [r for r in UT_ROWS]

    def lot_page(method, url, kw, n):
        if url.startswith(ut.LOTS_URL):
            return Resp(ut_body(rows))
        return Resp(UT_THIRD_PARTY if "id=34416" in url else UT_LOT_PAGE.replace('value="34427"', 'value="34427"'))
    Net(monkeypatch, lot_page)
    assert [o.source_lot_id for o in ut.UtahSurplusSource().discover()] == ["34427"]


def test_utah_mirror_text_in_another_case_still_skips_the_lot(monkeypatch):
    # BUG: the GovDeals mirror is found by one exact, case-sensitive sentence. The same page
    # with the sentence in other capitals ("Auctioned on a Third-Party Auction Site") — or
    # with only its govdeals.com button — is kept: a lot the `govdeals` source already owns
    # is stored twice, here at a price that never leaves the starting bid.
    page = UT_THIRD_PARTY.replace("auctioned on a third-party auction site", "Auctioned on a Third-Party Auction Site")
    assert "govdeals.com" in page

    def handler(method, url, kw, n):
        return Resp(ut_body([r for r in UT_ROWS if r["LotID"] == 34416])) if url.startswith(ut.LOTS_URL) else Resp(page)
    Net(monkeypatch, handler)
    assert ut.UtahSurplusSource().discover() == []


@pytest.mark.parametrize("title", ["Chair, stacking, qty 60", "Lot of 40 Folding Chair", "Office Chair",
                                   "Stack Chair (qty 120)", "(25) Conference Room Chair"])
def test_a_chair_lot_named_in_the_singular_is_in_scope(title):
    # BUG: Utah and NC filter with `term in text` over FURNITURE_TERMS — search QUERIES
    # ("chairs", "seating", "banquet", …) used as substrings. "chairs" is not in "Chair,
    # stacking, qty 60": a singular title with a plain category is dropped. On NC the
    # FURNITURE category catches it; on Utah the category name ("Chair") is singular too.
    row = dict(UT_CHAIR, LotName=title, ItemName="Chair", LotDescription="")
    assert ut._is_furniture(row), f"Utah drops {title!r}"


@pytest.mark.parametrize("title", ["2014 Club Car golf cart with rear seating", "Pontoon boat, bench seating for 10",
                                   "Banquet hall building and 2 acres of land", "Bus shelter with seating - real estate",
                                   "2016 Polaris Ranger UTV, seating for 4"])
def test_a_vehicle_or_real_estate_lot_is_out_of_scope(title):
    # BUG: the same substring match keeps anything that says "seating" or "banquet". Utah
    # drops a row only when its VIN field is set (boats, carts, UTVs and buildings have none);
    # NC and Maxanet have no vehicle check at all.
    kept = []
    if ut._is_furniture(dict(UT_CHAIR, LotName=title, ItemName="Vehicle", LotDescription="", VIN="")):
        kept.append("utah")
    if nc._is_furniture_text(title + ", Raleigh, NC"):
        kept.append("nc")
    if RestaurantEquipmentBidSource()._in_scope({"title": title, "lot_number": "A1"}):
        kept.append("maxanet")
    assert not kept, f"{title!r} kept by {kept}"


def test_utah_vin_field_decides_alone():
    assert not ut._is_furniture(dict(UT_CHAIR, VIN="1FTMF1CF5DKF21330"))
    assert ut._is_furniture(dict(UT_CHAIR, VIN="")) and ut._is_furniture(dict(UT_CHAIR, VIN=None))


@pytest.mark.parametrize("vin", ["N/A", "NONE", "0", "-", "n/a"])
def test_utah_placeholder_vin_does_not_drop_a_chair_lot(vin):
    # BUG: `if rec.get("VIN")` — any non-empty text counts as a vehicle. A chair lot whose VIN
    # cell holds a placeholder ("N/A", "0", "-") is dropped. A VIN is 17 characters.
    assert ut._is_furniture(dict(UT_CHAIR, VIN=vin)), f"chair lot with VIN {vin!r} dropped"


def test_maxanet_untitled_cards_are_kept_only_where_the_tenant_says_so():
    untitled = {"title": "", "lot_number": "122.014"}
    assert ObenaufSource()._in_scope(untitled) and ObenaufSource()._in_scope({"title": None, "lot_number": None})
    for cls in (RestaurantEquipmentBidSource, RestaurantAuctionCompanySource, WisconsinSurplusSource):
        assert not cls()._in_scope(untitled)
        assert cls.KEEP_UNTITLED_CARDS is False
    assert not ObenaufSource()._in_scope({"title": "2015 Ford F-150", "lot_number": "9"})     # titled: filtered by it
    assert ObenaufSource()._in_scope({"title": "Lot of 12 banquet chairs", "lot_number": "9"})
    items = mx.parse_search(OB_SEARCH)[0]
    assert items and all(not i["title"] and ObenaufSource()._in_scope(i) for i in items)


def _mx_card(n, inner=""):
    return (f'<div class="bg-white border">{inner}<a href="/Public/Auction/AuctionItemDetail?AuctionId=A{n}&amp;'
            f'AuctionItemId=I{n}">x</a><div class="auction-Itemlist-Title"><a>Lot of {n} chairs</a></div></div>')


def _mx_titles(html):
    return {i["item_token"]: i["auction_title"] for i in mx.parse_search(html)[0]}


def test_maxanet_auction_title_of_a_card():
    page = ('<div class="search-listitem">' + _mx_card(0)                                # before any header
            + '<h4>Auction : #1 - <b>Parks</b> - Madison, WI</h4>' + _mx_card(1, "<h4>Lot - 77</h4>") + _mx_card(2)
            + '<h4>Auction : #2 - Old</h4><h4>Auction : #3 - New - Peoria, IL</h4>' + _mx_card(3)   # repeated header
            + '<div><h4>Auction : #4 - Nested - Gary, IN</h4></div>' + _mx_card(4) + "</div>")
    assert _mx_titles(page) == {"I0": None, "I1": "#1 - Parks - Madison, WI", "I2": "#1 - Parks - Madison, WI",
                                "I3": "#3 - New - Peoria, IL", "I4": "#4 - Nested - Gary, IN"}


def test_maxanet_card_in_a_group_without_a_header_takes_no_other_groups_auction():
    # BUG: _auction_title() walks back through the WHOLE document (find_all_previous). A card
    # in a result group that has no "Auction :" header takes the header of the group before
    # it — another auction — and with it that auction's city and state.
    page = ('<div class="search-listitem"><h4>Auction : #1 - Parks - Madison, WI</h4>' + _mx_card(1) + "</div>"
            '<div class="search-listitem">' + _mx_card(2) + "</div>")
    assert _mx_titles(page) == {"I1": "#1 - Parks - Madison, WI", "I2": None}


def test_maxanet_a_lot_label_cannot_pose_as_the_auction_header():
    # BUG: any earlier <h4> whose text starts with "Auction :" is taken as the header. A
    # card's own lot label is an <h4> (seller-written on RestaurantEquipment.Bid: a bare
    # code). A label "Auction : … - Miami, FL" on one card renames the auction of every card
    # after it in the group.
    page = ('<div class="search-listitem"><h4>Auction : #1 - Parks - Madison, WI</h4>'
            + _mx_card(1, "<h4>Auction : fake - Miami, FL</h4>") + _mx_card(2) + "</div>")
    assert _mx_titles(page)["I2"] == "#1 - Parks - Madison, WI"


# ═════════════════════════════════════════════════════════════════════════════
# Privacy and ids
# ═════════════════════════════════════════════════════════════════════════════

def test_utah_keeps_the_bid_count_and_no_bidder(monkeypatch):
    lots = [{"source_lot_id": "50001", "end_date": None}]
    Net(monkeypatch, ut_site([], sold=[dict(UT_SOLD[0], LotID=50001)]))
    obs, = ut.UtahSurplusSource().poll(lots)
    assert obs.bid_count == 1 and obs.raw["bid_history_total"] == 1
    assert "B-4242" not in json.dumps(obs.raw) and "IndivID" not in json.dumps(obs.raw)


def test_nc_does_not_store_the_bidder_or_a_staff_address():
    # BUG: poll() stores EVERY `P4001_*` input of the lot page under raw["item"]: the leading
    # bidder's display name (`P4001_CURRENT_BIDDER`), the bidder's id
    # (`P4001_CURRENT_BIDDER_ID`) and a staff e-mail address (`P4001_CREATOR`). The test
    # fixtures were redacted by hand for exactly these fields; the adapter stores them as they
    # come. Utah keeps the bid COUNT only "because rows hold bidder ids" — same rule, not kept.
    page = NC_ITEM.replace("bidder_redacted", "Jane Q Bidder").replace('value="000000"', 'value="424242"')
    assert "Jane Q Bidder" in page
    obs = nc._item_observation("66076", nc.parse_item(page))
    blob = json.dumps(obs.raw)
    leaked = [s for s in ("Jane Q Bidder", "424242", "nc@assetworks.com") if s in blob]
    assert not leaked, f"stored in raw: {leaked}"


def test_nc_lot_id_is_a_number_before_it_goes_into_a_url():
    # BUG: discover() puts the card's AUCTION_ID into raw["url"] as it comes (poll() checks
    # isdigit(), discover() does not). In an APEX `f?p=` link, ":" and "," separate the page
    # arguments, so an id such as "1:NO::P4001_X:1" rewrites the request. The host is fixed.
    for bad in ("1:NO::P4001_AUCTION_ID:2", "1,2", "66011&p_debug=YES", "../x", "66011\n", "٦٦٠١١"):
        try:
            obs = nc._card_observation(dict(NC_CARDS[0], AUCTION_ID=bad))
        except (SourceFetchFailed, ValueError):
            continue
        assert urlsplit(obs.raw["url"]).netloc == nc.HOST
        assert re.fullmatch(r"[0-9]+", obs.source_lot_id), f"lot id {obs.source_lot_id!r} -> {obs.raw['url']}"


def test_urls_stay_on_the_sources_own_host():
    for lot_id in ("34427", "1&x=1", "../../x", "//evil.test", "1#f"):
        assert urlsplit(ut._lot_url(lot_id)).netloc == "spoaucv2.dts.utah.gov"
        assert urlsplit(nc.item_url(lot_id)).netloc == nc.HOST
    src = ObenaufSource()
    for lot_id in ("a|b", "//evil.test|x", "a|//evil.test/", "a|b&AuctionId=c", "a|b#f", "a|b\n"):
        url = src.detail_url(lot_id)
        assert urlsplit(url).netloc == "bid.obenaufauctionsonline.com"
        assert parse_qs(urlsplit(url).query)["AuctionItemId"] == [lot_id.split("|", 1)[1]]
    assert src.detail_url("no-separator") is None and src.detail_url("|x") is None


def test_maxanet_lot_id_round_trips():
    for item in mx.parse_search(MX_SEARCH)[0] + mx.parse_search(OB_SEARCH)[0]:
        lot_id = mx.lot_id_for(item["auction_token"], item["item_token"])
        assert mx.split_lot_id(lot_id) == (item["auction_token"], item["item_token"])
