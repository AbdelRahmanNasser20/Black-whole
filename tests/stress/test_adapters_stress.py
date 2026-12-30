"""Stress tests for the deals/ adapters new on BLACKWHOLE-35-feature-sources-live-2:
AuctionMethod (auctionsinternational, bidrl), Auctioneer Software (txauction,
rollerauction, bookerauction, jeffmartin), GCSurplus, the registry (deals/sites.py),
scripts/run_discovery.sh and the `deals.cli discover --dry-run` path.

A test marked `# BUG:` FAILS on purpose: it shows a defect. Every other test guards a
property that holds. Random tests are seeded. No database, no network: every adapter
gets a fake session, and the clock is a fake one.
"""
import copy
import json
import math
import random
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
import requests

import deals.adapters.auctioneersoftware as asw
import deals.adapters.auctionmethod as am
import deals.adapters.auctionsinternational as ai
import deals.adapters.bidrl as br
import deals.adapters.gcsurplus as gc
import deals.adapters.txauction as tx
from deals import sites
from tests.deals.adapter_contract import check_lots

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "deals" / "fixtures"
UTC = timezone.utc
SEED = 20261230

BIDRL_PAGE = json.loads((FIX / "bidrl/getitems_ending_soonest.json").read_text())
BIDRL_OPEN = json.loads((FIX / "bidrl/itemdata_open.json").read_text())
AI_PAGE = json.loads((FIX / "auctionsinternational/getitems_page.json").read_text())
ROLLER = asw.TENANTS["rollerauction"]
ROLLER_BASE = ROLLER.base_url
ROLLER_HOST = urlsplit(ROLLER_BASE).netloc
ROLLER_CARDS = asw.parse_catalog((FIX / "rollerauction/catalog_upcoming.html").read_text())[1]
GC_LISTING = (FIX / "gcsurplus/listing_page.html").read_text()
GC_LISTING_2 = (FIX / "gcsurplus/listing_page_2.html").read_text()

LOGIN_PAGE = ('<!doctype html><html lang="en"><head><title>Sign in</title></head><body>'
              '<form action="/login" method="post"><input name="email"><input name="password" type="password">'
              '</form></body></html>')
CHALLENGE_PAGE = ('<!DOCTYPE html><html lang="en"><head><title>Just a moment...</title></head><body>'
                  '<div id="challenge-error-text">Enable JavaScript and cookies to continue</div>'
                  '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script></body></html>')
BROKEN_DOCS = {
    "login page": LOGIN_PAGE, "challenge page": CHALLENGE_PAGE,
    "200 with an error body": '{"result":"error","message":"Internal Server Error"}',
    "empty JSON": "{}", "JSON null": "null", "JSON array": "[]", "empty body": "",
}


class Runaway(BaseException):
    """The fake site was asked more often than any budget allows. A BaseException,
    so no `except Exception` in an adapter can hide it."""


class Clock:
    """Stands in for the `time` module of an adapter: no real sleep."""

    def __init__(self):
        self.t, self.sleeps = 1000.0, []

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class Resp:
    def __init__(self, text="", status=200, headers=None):
        self.text, self.status_code, self.headers = text, status, headers or {}
        self.content = text.encode() if isinstance(text, str) else text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error")

    def json(self):
        return json.loads(self.text)


class Session:
    """handler(url, kw, n) -> Resp, or raises. Records every call with the fake time."""

    def __init__(self, handler, clock=None, limit=80):
        self.handler, self.clock, self.limit, self.calls = handler, clock, limit, []

    def _do(self, method, url, **kw):
        self.calls.append(SimpleNamespace(method=method, url=url, kw=kw, t=self.clock.t if self.clock else 0.0))
        if len(self.calls) > self.limit:
            raise Runaway(f"{len(self.calls)} requests — no budget holds")
        ua = (kw.get("headers") or {}).get("User-Agent", "")
        assert not re.search(r"(?i)blackwhole|black-whole|surpluslens|abdel|nasser|@", ua), "operator named in a header"
        assert not {"Authorization", "Cookie"} & set(kw.get("headers") or {}), "logged-out only"
        return self.handler(url, kw, len(self.calls))

    def get(self, url, **kw):
        return self._do("GET", url, **kw)

    def post(self, url, **kw):
        return self._do("POST", url, **kw)

    @property
    def urls(self):
        return [c.url for c in self.calls]

    def gaps(self):
        return [b.t - a.t for a, b in zip(self.calls, self.calls[1:])]


def lot_problem(lot, site) -> str | None:
    try:
        check_lots([lot], site=site)
    except AssertionError as e:
        return str(e) or "adapter contract failed"
    if not math.isfinite(lot.current_bid) or not math.isfinite(lot.opening_bid):
        return f"non-finite price {lot.current_bid!r}/{lot.opening_bid!r}"
    if not isinstance(lot.bid_count, int) or isinstance(lot.bid_count, bool) or lot.bid_count < 0:
        return f"bad bid_count {lot.bid_count!r}"
    return None


def raises_loud(fn) -> BaseException | None:
    """The exception fn() raised, or None when it returned (after draining a generator)."""
    try:
        out = fn()
        if hasattr(out, "__next__"):
            list(out)
    except Runaway:
        raise
    except Exception as e:  # noqa: BLE001
        return e
    return None


# ── fake AuctionMethod site ──────────────────────────────────────────────────

def am_record(template: dict, n: int, **over) -> dict:
    rec = copy.deepcopy(template)
    rec["id"], rec["item_id"] = str(900000 + n), str(900000 + n)
    rec.update(over)
    return rec


def am_page(records, total=None, pages=1) -> str:
    return json.dumps({"items": records, "total": len(records) if total is None else total, "total_pages": pages})


def bidrl(handler, clock=None, delay_s=0.0, limit=80):
    s = Session(handler, clock, limit)
    return br.BidrlAdapter(session=s, delay_s=delay_s), s


# ── fake Auctioneer Software site ────────────────────────────────────────────

def apollo(state: dict) -> str:
    return f"<html><body><script>window.__APOLLO_STATE__ = {json.dumps(state)};</script></body></html>"


def asw_card(n: int, auction_id="501", **over) -> dict:
    card = copy.deepcopy(ROLLER_CARDS[0])
    card.pop("_location", None)
    card.update(auction_lot_id=str(700000 + n), auction_id=str(auction_id), auction={"__ref": f"Auction.{auction_id}"})
    card.update(over)
    return card


def asw_auction(auction_id="501", base=ROLLER_BASE, host=ROLLER_HOST, lots=5, url=True, **over) -> dict:
    a = {"__typename": "Auction", "auction_id": str(auction_id), "title": f"Auction {auction_id}",
         "end_time": "2027-01-13T16:00:00.000Z", "auction_status": 100, "front_visible_lot_count": lots,
         "public_url": f"{base}/auctions/{auction_id}-slug" if url else None, "public_domain": host,
         "auction_location": {"city": "Denver", "state": {"abbreviation": "CO"}, "zip_code": "80229"}}
    a.update(over)
    return a


def asw_index(auctions, total=None) -> str:
    state = {"ROOT_QUERY": {'auctions({"pagination":{"page":1}})': {"total": len(auctions) if total is None else total}}}
    state.update({f"Auction.{a['auction_id']}": a for a in auctions})
    return apollo(state)


def asw_catalog(auction_id, cards, total=None) -> str:
    auction = asw_auction(auction_id)
    auction['lots({"filter":{}})'] = {"total": len(cards) if total is None else total,
                                      "lots": [{"__ref": f"AuctionLot.{c['auction_lot_id']}"} for c in cards]}
    state = {"ROOT_QUERY": {}, f"Auction.{auction_id}": auction}
    state.update({f"AuctionLot.{c['auction_lot_id']}": c for c in cards})
    return apollo(state)


def roller(handler, clock=None, delay_s=0.0, limit=80, tenant=ROLLER):
    s = Session(handler, clock, limit)
    return asw.AuctioneerSoftwareAdapter(tenant, delay_s=delay_s, session=s), s


def roller_site(cards=None, index=None):
    """A one-auction site: /auctions, then the catalog."""
    cards = [asw_card(i) for i in range(4)] if cards is None else cards
    index = asw_index([asw_auction("501")]) if index is None else index

    def handler(url, kw, n):
        return Resp(index if urlsplit(url).path == "/auctions" else asw_catalog("501", cards))
    return handler


def gcsurplus(handler, clock=None, delay_s=0.0, limit=80):
    s = Session(handler, clock, limit)
    return gc.GcSurplusAdapter(session=s, delay_s=delay_s), s


# ═════════════════════════════════════════════════════════════════════════════
# 1. Mutation of fixtures
# ═════════════════════════════════════════════════════════════════════════════

DELETE = object()
VALUES = [DELETE, None, "", [], {}, "abc", 5, 3.7, True, 10 ** 30, "<b>x</b>", -5, "N/A",
          "$1,234.50 CAD", "1.234,50", float("nan"), "9" * 400]


def _mutations(rec: dict, rng: random.Random, keys=None):
    for key in sorted(keys or rec):
        for value in VALUES:
            m = copy.deepcopy(rec)
            if value is DELETE:
                m.pop(key, None)
            else:
                m[key] = value
            yield key, value, m
    for _ in range(40):                              # two random fields at once
        m = copy.deepcopy(rec)
        picked = rng.sample(sorted(rec), 2)
        for key in picked:
            m[key] = rng.choice(VALUES[1:])
        yield "+".join(picked), "random pair", m


def _is_count(v) -> bool:
    if isinstance(v, bool) or v is DELETE:
        return False
    return (isinstance(v, int) and v >= 0) or (isinstance(v, str) and v.isascii() and v.isdigit())


def _violations(rec, to_lot, site, rng, *, price_keys, keys=None) -> list[str]:
    """Each mutated record must become a well-formed Lot or raise ValueError.
    Anything else is listed: an undocumented exception (the CLI does not catch it,
    so one such lot ends the site's whole run), a malformed Lot, a changed price
    although no price field was touched, a garbled bid count read as a number."""
    base = to_lot(copy.deepcopy(rec))
    out = []
    for key, value, m in _mutations(rec, rng, keys):
        shown = "<deleted>" if value is DELETE else repr(value)[:24]
        try:
            lot = to_lot(m)
        except ValueError:
            continue
        except Exception as e:  # noqa: BLE001
            out.append(f"{key}={shown}: {type(e).__name__}")
            continue
        problem = lot_problem(lot, site)
        if problem:
            out.append(f"{key}={shown}: malformed Lot ({problem})")
        elif "+" not in key and key not in price_keys and lot.current_bid != base.current_bid:
            out.append(f"{key}={shown}: price moved {base.current_bid} -> {lot.current_bid}")
        elif key == "bid_count" and not _is_count(value):
            out.append(f"bid_count={shown}: garbled bid count read as {lot.bid_count}, price {lot.current_bid}")
    return out


def _report(violations) -> str:
    kinds = sorted({v.split(": ", 1)[1].split(" ")[0] for v in violations})
    return f"{len(violations)} bad outcome(s), kinds {kinds}; first: " + " | ".join(violations[:10])


AM_PRICE_KEYS = {"bid_count", "current_bid", "starting_bid"}
ASW_PRICE_KEYS = {"bid_count", "winning_bid_amount", "starting_bid"}


@pytest.mark.parametrize("name,tenant,rec", [
    ("bidrl", br.TENANT, BIDRL_PAGE["items"][0]),
    ("bidrl lot record", br.TENANT, BIDRL_OPEN),
    ("auctionsinternational", ai.TENANT, AI_PAGE["items"][0]),
])
def test_auctionmethod_record_mutations_give_a_lot_or_a_value_error(name, tenant, rec):
    # BUG: `images` as a string or a list of strings raises AttributeError in _hero(), and an
    # `end_time` of 10**30 raises OverflowError: discover() catches ValueError only, so ONE
    # such record ends the whole site run (deals.cli has no handler around discover()).
    bad = _violations(rec, tenant.record_to_lot, tenant.site, random.Random(SEED), price_keys=AM_PRICE_KEYS)
    assert not bad, _report(bad)


@pytest.mark.parametrize("site,tenant", [("rollerauction", ROLLER), ("txauction", tx.TENANT),
                                         ("jeffmartin", asw.TENANTS["jeffmartin"])])
def test_auctioneersoftware_card_mutations_give_a_lot_or_a_value_error(site, tenant):
    # BUG: card_to_lot() raises AttributeError/TypeError on a wrong-typed title, category,
    # primary_image, front_lot_location, dynamic_fields, end_time or bid_count (the CLI does
    # not catch them: one lot ends the site run), accepts a missing / null / negative
    # bid_count as "no bids" and prices the lot at its starting bid, and lets NaN through.
    card = dict(asw_card(1), _location={"city": "Denver", "state": "CO", "zip": "80229"})
    bad = _violations(card, lambda c: asw.card_to_lot(c, tenant=tenant), site, random.Random(SEED),
                      price_keys=ASW_PRICE_KEYS,
                      keys=[k for k in card if k not in ("__typename", "auction", "_location")])
    assert not bad, _report(bad)


def test_gcsurplus_row_mutations_give_a_lot_or_a_value_error():
    """Every <dd> and <span> text of the first listing row is replaced in turn."""
    row = gc._ROW_RE.findall(GC_LISTING)[0]
    base = {r["lcn"]: gc.row_to_lot(r) for r in gc.parse_listing(GC_LISTING)["rows"]}
    spots = [m.span(1) for m in re.finditer(r"<(?:dd|span)\b[^>]*>(.*?)</(?:dd|span)>", row, re.S)]
    assert len(spots) >= 8
    bad = []
    for a, b in spots:
        for text in ("", "N/A", "<b>x</b>", "-5", "$1,234.50 CAD", "1.234,50", "9" * 400, "0", "null",
                     "31-décembre-2026 @ 16 h 45", "$0.00"):
            html = GC_LISTING.replace(row, row[:a] + text + row[b:])
            try:
                rows = gc.parse_listing(html)["rows"]
            except ValueError:
                continue
            for r in rows:
                try:
                    lot = gc.row_to_lot(r)
                except ValueError:
                    continue
                problem = lot_problem(lot, "gcsurplus")
                assert lot.currency_code == "CAD"
                if problem:
                    bad.append(f"{row[a:b].strip()[:20]!r} -> {text[:12]!r}: {problem}")
                elif r["lcn"] != "783749" and lot.current_bid != base[r["lcn"]].current_bid:
                    bad.append(f"{text[:12]!r}: another row's price moved")
    assert not bad, _report(bad)


@pytest.mark.parametrize("doc", sorted(BROKEN_DOCS))
def test_a_broken_document_is_never_an_empty_answer(doc):
    """Login page, challenge page, error body, {}, null, []: discover() raises on
    every adapter base, at the first request, and asks nothing more."""
    body = BROKEN_DOCS[doc]
    for make in (bidrl, roller, gcsurplus):
        adapter, s = make(lambda url, kw, n: Resp(body))
        err = raises_loud(lambda: adapter.discover(max_pages=3))
        assert isinstance(err, (RuntimeError, ValueError)), f"{adapter.site}: {doc} -> {err!r}"
        assert len(s.calls) == 1, f"{adapter.site}: {len(s.calls)} requests after a {doc}"


def test_a_truncated_json_answer_raises_at_every_cut():
    rng = random.Random(SEED)
    text = json.dumps(BIDRL_PAGE)
    for cut in sorted(rng.sample(range(1, len(text) - 1), 60)):
        adapter, s = bidrl(lambda url, kw, n: Resp(text[:cut]))
        assert isinstance(raises_loud(lambda: adapter.discover(max_pages=2)), RuntimeError), cut
        assert len(s.calls) == 1


def test_a_truncated_auctioneersoftware_page_raises_or_is_whole():
    rng = random.Random(SEED)
    cards = [asw_card(i) for i in range(6)]
    page = asw_catalog("501", cards)
    for cut in sorted(rng.sample(range(1, len(page) - 1), 60)):
        try:
            got = asw.parse_catalog(page[:cut])[1]
        except ValueError:
            continue
        assert len(got) == len(cards), f"cut {cut}: {len(got)} of {len(cards)} lots, no error"


def test_gcsurplus_truncated_listing_is_not_read_as_a_short_page():
    # BUG: a listing cut off after the "N records" heading parses as a short page with no
    # "Next" link: discover() yields the first few lots and ends cleanly. The page itself
    # says 128 records at 25 a page, so fewer than 25 rows with no next link is a broken page.
    rng = random.Random(SEED)
    start = GC_LISTING.index("records</h2>") + 200
    silent = []
    for cut in sorted(rng.sample(range(start, len(GC_LISTING) - 200), 40)):
        adapter, _ = gcsurplus(lambda url, kw, n, cut=cut: Resp(GC_LISTING[:cut]))
        try:
            lots = list(adapter.discover(max_pages=4))
        except (ValueError, RuntimeError):
            continue
        if len(lots) < 25:
            silent.append((cut, len(lots)))
    assert not silent, f"{len(silent)} of 40 cuts read as a clean short page (cut, lots): {silent[:6]}"


def test_auctionmethod_page_of_garbled_lots_is_not_a_clean_empty_result():
    # BUG: when EVERY record of a getitems page fails to parse (here: the site renamed
    # `starting_bid`), discover() prints one "skipping" line per lot and returns nothing —
    # the same answer as "0 lots match". `total` on the page says 60 lots exist.
    records = [am_record(BIDRL_PAGE["items"][0], i) for i in range(60)]
    for r in records:
        r["opening_bid"] = r.pop("starting_bid")
    adapter, _ = bidrl(lambda url, kw, n: Resp(am_page(records, total=60)))
    err = raises_loud(lambda: adapter.discover(max_pages=1))
    assert err is not None, "60 unreadable lots of 60 were read as a clean empty result"


def test_auctionmethod_non_record_items_are_not_a_clean_empty_result():
    # BUG: parse_items_page() drops every item that is not an object without a word. A page
    # whose `items` are ids or strings (a shape change) with total=60 yields a clean [].
    adapter, _ = bidrl(lambda url, kw, n: Resp(json.dumps({"items": list(range(60)), "total": 60, "total_pages": 1})))
    assert raises_loud(lambda: adapter.discover(max_pages=1)) is not None


def test_auctioneersoftware_catalog_with_dangling_lot_refs_is_not_a_clean_empty_result():
    # BUG: parse_catalog() resolves a `__ref` that is not in the cache to {} and filters it
    # out. A catalog whose lots() says total=50 and whose 50 refs resolve to nothing (the
    # entity key changed) is read as 0 lots, without an error.
    auction = asw_auction("501")
    auction['lots({"filter":{}})'] = {"total": 50, "lots": [{"__ref": f"Lot:{i}"} for i in range(50)]}
    page = apollo({"ROOT_QUERY": {}, "Auction.501": auction})

    def handler(url, kw, n):
        return Resp(asw_index([asw_auction("501")]) if urlsplit(url).path == "/auctions" else page)
    adapter, _ = roller(handler)
    assert raises_loud(lambda: adapter.discover()) is not None, "50 lots announced, 0 read, no error"


def test_auctioneersoftware_index_that_announces_auctions_but_lists_none_is_not_empty():
    # BUG: an /auctions page whose query says total=12 but holds no `Auction.<id>` entity
    # (the entity was renamed) gives an empty index: discover() returns nothing, cleanly.
    adapter, _ = roller(lambda url, kw, n: Resp(asw_index([], total=12)))
    assert raises_loud(lambda: adapter.discover()) is not None, "12 auctions announced, 0 read, no error"


def test_gcsurplus_listing_with_records_but_no_rows_is_not_a_clean_empty_result():
    # BUG: parse_listing() checks the "N records" heading only. With the row markup changed
    # (`headers="itemInfo"` renamed) it returns rows=[] for a page that says 128 records.
    page = GC_LISTING.replace('headers="itemInfo"', 'headers="item"')
    assert "128 records" in page
    adapter, _ = gcsurplus(lambda url, kw, n: Resp(page))
    assert raises_loud(lambda: adapter.discover(max_pages=1)) is not None, "128 records announced, 0 read"


def test_duplicate_lots_are_emitted_once():
    rec = am_record(BIDRL_PAGE["items"][0], 1)
    adapter, _ = bidrl(lambda url, kw, n: Resp(am_page([rec, copy.deepcopy(rec), rec])))
    assert len(list(adapter.discover(max_pages=1))) == 1
    cards = [asw_card(1), asw_card(1), asw_card(2)]
    adapter, _ = roller(roller_site(cards))
    assert sorted(l.native_id for l in adapter.discover()) == ["501/700001", "501/700002"]
    adapter, _ = gcsurplus(lambda url, kw, n: Resp(GC_LISTING))    # every "next" page = the same page
    assert len(list(adapter.discover(max_pages=3))) == 25


# ═════════════════════════════════════════════════════════════════════════════
# 2. HTTP behaviour
# ═════════════════════════════════════════════════════════════════════════════

def _am_ok(url, kw, n):
    return Resp(am_page([am_record(BIDRL_PAGE["items"][0], n * 100 + i) for i in range(3)], total=10 ** 9, pages=10 ** 9))


def _gc_ok(url, kw, n):
    return Resp(GC_LISTING)


MAKERS = {"bidrl": (bidrl, _am_ok), "rollerauction": (roller, roller_site()), "gcsurplus": (gcsurplus, _gc_ok)}


@pytest.mark.parametrize("site", sorted(MAKERS))
@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_a_refusal_at_the_first_request_stops_the_run(site, status):
    make, _ok = MAKERS[site]
    adapter, s = make(lambda url, kw, n: Resp("denied", status))
    assert raises_loud(lambda: adapter.discover(max_pages=5)) is not None
    assert len(s.calls) == 1, f"{site}: {len(s.calls)} requests after HTTP {status}"


@pytest.mark.parametrize("site", sorted(MAKERS))
@pytest.mark.parametrize("status", [403, 429])
def test_a_block_is_a_runtime_error(site, status):
    make, _ok = MAKERS[site]
    adapter, _ = make(lambda url, kw, n: Resp("denied", status))
    assert type(raises_loud(lambda: adapter.discover(max_pages=5))) is RuntimeError


@pytest.mark.parametrize("site", sorted(MAKERS))
@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_a_refusal_in_the_middle_of_the_run_stops_it(site, status):
    make, ok = MAKERS[site]
    adapter, s = make(lambda url, kw, n: ok(url, kw, n) if n == 1 else Resp("denied", status))
    lots, err = [], None
    try:
        for lot in adapter.discover(max_pages=5):
            lots.append(lot)
    except Exception as e:  # noqa: BLE001
        err = e
    assert err is not None and len(s.calls) == 2, f"{site}: {len(s.calls)} requests, error {err!r}"


@pytest.mark.parametrize("site", sorted(MAKERS))
@pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError])
def test_a_timeout_or_a_reset_is_not_retried(site, exc):
    make, _ok = MAKERS[site]

    def handler(url, kw, n):
        raise exc("connection reset by peer")
    adapter, s = make(handler)
    assert isinstance(raises_loud(lambda: adapter.discover(max_pages=5)), exc)
    assert len(s.calls) == 1


@pytest.mark.parametrize("site", ["rollerauction", "gcsurplus"])
def test_a_challenge_page_is_a_block_not_a_parser_error(site):
    # BUG: the documented contract (.github/scraper-canary-prompt.md, each module docstring)
    # is "a 403/429 or a challenge page raises RuntimeError". Auctioneer Software and
    # GCSurplus raise ValueError for a 200 challenge or login page: the canary files it as
    # `broken` (starts the fix agent on a block page) and refetch() swallows it and goes on.
    make, _ok = MAKERS[site]
    for page in (CHALLENGE_PAGE, LOGIN_PAGE):
        adapter, _ = make(lambda url, kw, n, page=page: Resp(page))
        assert type(raises_loud(lambda: adapter.discover(max_pages=2))) is RuntimeError


def _stored_lots(site, n):
    from deals.models import synth_ids
    ordinal = sites.SITES[site].ordinal
    return [SimpleNamespace(site=site, native_id=f"{600 + i}/{800 + i}",
                            **dict(zip(("asset_id", "account_id", "auction_id"),
                                       synth_ids(site, f"{600 + i}/{800 + i}", ordinal=ordinal)))) for i in range(n)]


@pytest.mark.parametrize("site", ["rollerauction", "gcsurplus"])
@pytest.mark.parametrize("answer", ["401", "challenge page", "login page"])
def test_refetch_stops_at_the_first_refusal(site, answer):
    # BUG: refetch() catches requests.HTTPError and ValueError per lot and goes on. A 401 is
    # an HTTPError on these two adapters and a 200 challenge/login page is a ValueError, so
    # a watch-once pass of 40 lots sends 40 requests to a host that refused the first one.
    # (AuctionMethod raises RuntimeError for both and stops: see the guard below.)
    make, _ok = MAKERS[site]
    resp = {"401": Resp("no", 401), "challenge page": Resp(CHALLENGE_PAGE), "login page": Resp(LOGIN_PAGE)}[answer]
    adapter, s = make(lambda url, kw, n: resp)
    lots = _stored_lots(site, 8)
    adapter.remember(lots)
    raises_loud(lambda: adapter.refetch([(l.asset_id, l.account_id, l.auction_id) for l in lots]))
    assert len(s.calls) == 1, f"{site}: {len(s.calls)} requests after a {answer}"


@pytest.mark.parametrize("answer", ["401", "403", "429", "challenge page"])
def test_auctionmethod_refetch_stops_at_the_first_refusal(answer):
    resp = Resp(CHALLENGE_PAGE) if answer == "challenge page" else Resp("no", int(answer))
    adapter, s = bidrl(lambda url, kw, n: resp)
    lots = _stored_lots("bidrl", 8)
    adapter.remember(lots)
    assert type(raises_loud(lambda: adapter.refetch([(l.asset_id, l.account_id, l.auction_id) for l in lots]))) \
        is RuntimeError
    assert len(s.calls) == 1


# -- redirects ---------------------------------------------------------------

def test_auctioneersoftware_redirect_loop_ends_and_every_hop_is_paced(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(asw, "time", clock)
    adapter, s = roller(lambda url, kw, n: Resp("", 301, {"Location": url}), clock, delay_s=ROLLER.min_interval)
    assert type(raises_loud(lambda: adapter.discover())) is RuntimeError
    assert len(s.calls) == asw.MAX_REDIRECTS + 1
    assert all(c.kw.get("allow_redirects") is False for c in s.calls)
    assert all(g >= ROLLER.min_interval for g in s.gaps()), s.gaps()


@pytest.mark.parametrize("location", [
    "https://evil.test/auctions", "//evil.test/auctions", f"https://{ROLLER_HOST}@evil.test/auctions",
    f"https://{ROLLER_HOST}.evil.test/auctions", f"https://evil.test/{ROLLER_HOST}/auctions",
    f"https://{ROLLER_HOST}:8443/auctions", "ftp://evil.test/x"])
def test_auctioneersoftware_never_follows_a_redirect_off_the_host(location):
    adapter, s = roller(lambda url, kw, n: Resp("", 302, {"Location": location}))
    assert type(raises_loud(lambda: adapter.discover())) is RuntimeError
    assert [urlsplit(u).netloc for u in s.urls] == [ROLLER_HOST]


def test_auctioneersoftware_redirect_to_a_login_page_raises_after_one_paced_hop(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(asw, "time", clock)

    def handler(url, kw, n):
        return Resp("", 302, {"Location": "/login?next=/auctions"}) if n == 1 else Resp(LOGIN_PAGE)
    adapter, s = roller(handler, clock, delay_s=3.0)
    assert raises_loud(lambda: adapter.discover()) is not None
    assert len(s.calls) == 2 and s.gaps() == [3.0]


def test_auctioneersoftware_does_not_follow_a_redirect_to_plain_http():
    # BUG: _get() compares the host only. A 301 to http://<same host>/… is followed, so the
    # next request (and every lot URL built from that page) goes out without TLS.
    adapter, s = roller(lambda url, kw, n: Resp("", 301, {"Location": f"http://{ROLLER_HOST}/auctions"})
                        if n == 1 else Resp(asw_index([])))
    raises_loud(lambda: adapter.discover())
    assert all(u.startswith("https://") for u in s.urls), s.urls


@pytest.mark.parametrize("site", ["bidrl", "gcsurplus"])
def test_the_http_client_is_never_left_to_follow_a_redirect(site):
    # BUG: AuctionMethod._post() and GcSurplusAdapter._get() call requests without
    # allow_redirects=False. `requests` then follows a 301/302 by itself: a second request
    # with NO pace (Crawl-delay 5 on bidrl / auctionsinternational), to any host the
    # Location header names. auctioneersoftware._get() was fixed for exactly this.
    make, ok = MAKERS[site]
    adapter, s = make(ok)
    next(iter(adapter.discover(max_pages=1)))
    assert s.calls[0].kw.get("allow_redirects") is False


# -- pace ---------------------------------------------------------------------

@pytest.mark.parametrize("site,module,delay", [("bidrl", am, am.DELAY_S), ("rollerauction", asw, 3.0),
                                               ("jeffmartin", asw, 10.0), ("gcsurplus", gc, gc.DELAY_S)])
def test_the_pace_holds_between_every_pair_of_requests(site, module, delay, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(module, "time", clock)
    if site in ("rollerauction", "jeffmartin"):
        tenant = asw.TENANTS[site]
        base, host = tenant.base_url, urlsplit(tenant.base_url).netloc
        auctions = [asw_auction(str(500 + i), base=base, host=host, url=False) for i in range(3)]

        def handler(url, kw, n):                      # every catalog URL answers a 301 to its slug first
            path = urlsplit(url).path
            if path == "/auctions":
                return Resp(asw_index(auctions))
            if not path.endswith("-slug"):
                return Resp("", 301, {"Location": path + "-slug" + ("?" + urlsplit(url).query if urlsplit(url).query else "")})
            aid = path.split("/")[-1].split("-")[0]
            return Resp(asw_catalog(aid, [asw_card(int(aid) * 10 + n, aid)], total=99))
        s = Session(handler, clock)
        adapter = asw.AuctioneerSoftwareAdapter(tenant, session=s)
        assert adapter.delay_s == delay
        list(adapter.discover(**sites.discover_kwargs(site)))
        assert len(s.calls) == 13                     # the documented worst case
    else:
        make, ok = MAKERS[site]
        adapter, s = make(ok, clock, delay_s=delay)
        list(adapter.discover(**{**sites.discover_kwargs(site), "max_pages": 4}))
        assert len(s.calls) >= 3
    assert all(g >= delay for g in s.gaps()), s.gaps()


def test_the_registry_adapters_keep_their_documented_floor():
    floors = {"bidrl": 5.0, "auctionsinternational": 5.0, "gcsurplus": 3.0, "txauction": 3.0,
              "rollerauction": 3.0, "bookerauction": 3.0, "jeffmartin": 10.0}
    for site, floor in floors.items():
        assert sites.get_adapter(site).delay_s >= floor, site
    assert br.BidrlAdapter(delay_s=0).delay_s == 5.0 and gc.GcSurplusAdapter(delay_s=0).delay_s == 3.0


# -- request budget -----------------------------------------------------------

@pytest.mark.parametrize("site,budget", [("bidrl", 3), ("auctionsinternational", 10)])
def test_auctionmethod_budget_holds_on_a_site_that_never_ends(site, budget):
    """total_pages = 10**9, fresh lots on every page; then the SAME lots on every page."""
    cls = br.BidrlAdapter if site == "bidrl" else ai.AuctionsInternationalAdapter
    template = BIDRL_PAGE["items"][0] if site == "bidrl" else AI_PAGE["items"][0]
    same = am_page([am_record(template, i) for i in range(3)], total=10 ** 9, pages=10 ** 9)
    for handler in (lambda url, kw, n: Resp(am_page([am_record(template, n * 100 + i) for i in range(3)],
                                                    total=10 ** 9, pages=10 ** 9)),
                    lambda url, kw, n: Resp(same)):
        s = Session(handler)
        list(cls(session=s, delay_s=0).discover(**sites.discover_kwargs(site)))
        assert len(s.calls) == budget
        assert all(urlsplit(c.url).path == "/api/getitems" for c in s.calls)


def test_bidrl_sends_its_keyword_on_every_page_and_end_before_never_ends_the_sweep_early():
    adapter, s = bidrl(_am_ok)
    list(adapter.discover(**sites.discover_kwargs("bidrl"), end_before=datetime(2020, 1, 1, tzinfo=UTC)))
    assert [c.kw["data"].get("filters[keyword]") for c in s.calls] == ["chair"] * 3


def test_gcsurplus_budget_holds_on_a_next_link_that_never_ends():
    adapter, s = gcsurplus(_gc_ok)
    list(adapter.discover(**sites.discover_kwargs("gcsurplus")))
    assert len(s.calls) == 4


def test_auctioneersoftware_catalog_budget_holds_on_a_catalog_that_never_ends():
    auctions = [asw_auction(str(500 + i)) for i in range(40)]

    def handler(url, kw, n):
        if urlsplit(url).path == "/auctions":
            return Resp(asw_index(auctions))
        aid = urlsplit(url).path.split("/")[-1].split("-")[0]
        return Resp(asw_catalog(aid, [asw_card(n * 10 + i, aid) for i in range(3)], total=10 ** 9))
    adapter, s = roller(handler)
    list(adapter.discover(**sites.discover_kwargs("rollerauction")))
    assert len(s.calls) == 1 + 3 * 2


def test_auctioneersoftware_index_walk_has_a_request_budget():
    # BUG: locations() walks /auctions?page=N in a `while True` with no page cap. It ends
    # only when a page brings no new auction or the page's own `total` is reached — both are
    # the site's word. An index that keeps serving 50 new auctions with a large total is
    # requested without end (the documented budget is 7 requests, 13 with redirects).
    def handler(url, kw, n):
        return Resp(asw_index([asw_auction(str(n * 1000 + i)) for i in range(asw.AUCTIONS_PAGE_SIZE)], total=10 ** 9))
    adapter, s = roller(handler, limit=40)
    try:
        list(adapter.discover(**sites.discover_kwargs("rollerauction")))
    except (Runaway, ValueError):
        # ValueError: this fake site answers the INDEX page for every URL, so once the index
        # walk stops at its page budget the first catalog request is "not a catalog" (the
        # parser's answer before the fix too). The request count below is the assertion.
        pass
    assert len(s.calls) <= 13, f"{len(s.calls)} requests and still going (stopped by the test)"


def test_auctioneersoftware_skips_an_auction_on_another_host():
    other = asw_auction("777", base="https://bid.other-auctioneer.test", host="bid.other-auctioneer.test")
    index = asw_index([other, asw_auction("501")])

    def handler(url, kw, n):
        return Resp(index if urlsplit(url).path == "/auctions" else asw_catalog("501", [asw_card(1)]))
    adapter, s = roller(handler)
    assert [l.native_id for l in adapter.discover()] == ["501/700001"]
    assert {urlsplit(u).netloc for u in s.urls} == {ROLLER_HOST}


def test_auctioneersoftware_index_url_cannot_send_the_adapter_to_a_robots_disallowed_path():
    # BUG: discover() requests the index's `public_url` as it is when its host matches. The
    # path is not checked: a `public_url` of /api/… or one with a `search` query — both
    # disallowed by the site's robots.txt — is fetched.
    bad = asw_auction("501", public_url=f"{ROLLER_BASE}/api/graphql?search=chairs")
    adapter, s = roller(lambda url, kw, n: Resp(asw_index([bad])) if urlsplit(url).path == "/auctions"
                        else Resp(asw_catalog("501", [asw_card(1)])))
    raises_loud(lambda: adapter.discover())
    assert not [u for u in s.urls if re.search(r"/api|/asset|/admin|[?&](search|filter|sort|pageSize)", u)], s.urls


# ═════════════════════════════════════════════════════════════════════════════
# 3. Time
# ═════════════════════════════════════════════════════════════════════════════

def _year_of_instants(rng, n=400):
    """UTC instants over 2026-03 .. 2027-03, plus every half hour around the four DST
    changes (US 2026: 8 March and 1 November; 2027: 14 March)."""
    start = datetime(2026, 3, 1, tzinfo=UTC)
    out = [start + timedelta(minutes=30 * rng.randrange(0, 2 * 24 * 380)) for _ in range(n)]
    for day in (datetime(2026, 3, 8, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC), datetime(2027, 3, 14, tzinfo=UTC)):
        out += [day + timedelta(minutes=30 * k) for k in range(0, 2 * 14)]
    out += [datetime(2026, 12, 31, 5, 0, tzinfo=UTC), datetime(2027, 1, 1, 5, 0, tzinfo=UTC),   # 12 AM Eastern
            datetime(2026, 12, 30, 17, 0, tzinfo=UTC), datetime(2026, 7, 1, 16, 0, tzinfo=UTC),  # 12 PM
            datetime(2026, 7, 1, 4, 0, tzinfo=UTC)]
    return out


def _same_wall_an_hour_later(instant, zone) -> bool:
    later = (instant + timedelta(hours=1)).astimezone(zone).replace(tzinfo=None)
    return later == instant.astimezone(zone).replace(tzinfo=None)


def _am_list_card(instant, offset):
    wall = instant.astimezone(ai.SITE_TZ)
    return dict(AI_PAGE["items"][0], end_time=str(int(instant.timestamp()) + offset), time_offset=offset,
                display_end_time=wall.strftime("%b %d, %Y %I:%M:%S %p"))


def test_auctionsinternational_end_is_right_across_a_year_and_both_dst_changes():
    for instant in _year_of_instants(random.Random(SEED)):
        assert ai.parse_end(_am_list_card(instant, 3600)) == instant
        if _same_wall_an_hour_later(instant, ai.SITE_TZ):
            continue                                    # the repeated hour: two instants, one display
        late = dict(_am_list_card(instant, 3600), end_time=str(int(instant.timestamp()) + 3600 + 3600))
        with pytest.raises(ValueError):                # one hour off the site's own display
            ai.parse_end(late)


def test_auctionsinternational_epoch_read_as_utc_or_without_the_offset_fails_loud():
    card = _am_list_card(datetime(2026, 7, 1, 16, 0, tzinfo=UTC), 3600)
    for off in (0, -3600, 7200):
        with pytest.raises(ValueError):
            ai.parse_end(dict(card, time_offset=off))
    for off in (None, "", "abc", "3600.0", True, 15 * 3600):
        with pytest.raises(ValueError):
            ai.parse_end(dict(card, time_offset=off))


@pytest.mark.parametrize("offset", [0, -25200, -28800, 3600, -7200, "-7200", " 3600 "])
def test_bidrl_end_is_end_time_minus_time_offset(offset):
    for instant in _year_of_instants(random.Random(SEED), n=60):
        rec = dict(BIDRL_PAGE["items"][0], end_time=str(int(instant.timestamp()) + int(str(offset).strip())),
                   time_offset=offset)
        assert br.parse_end(rec) == instant


@pytest.mark.parametrize("offset", [DELETE, None, "", "abc", "-7200.0", -7200.5, True, [], 10 ** 6])
def test_bidrl_missing_or_garbled_offset_fails_loud(offset):
    rec = dict(BIDRL_PAGE["items"][0])
    if offset is DELETE:
        del rec["time_offset"]
    else:
        rec["time_offset"] = offset
    with pytest.raises(ValueError):
        br.parse_end(rec)


def test_bidrl_lot_record_display_must_agree_with_the_epoch_in_both_seasons():
    la = ZoneInfo("America/Los_Angeles")
    for instant in _year_of_instants(random.Random(SEED), n=120):
        wall = instant.astimezone(la)
        rec = dict(BIDRL_OPEN, end_time=str(int(instant.timestamp()) - 7200), time_offset=-7200,
                   timezone="America/Los_Angeles",
                   end_time_display=wall.strftime("%a, %b %d, %Y at %I:%M:%S %p").replace("AM", "am").replace("PM", "pm")
                   + "  PT")
        assert br.parse_end(rec) == instant
        if _same_wall_an_hour_later(instant, la):
            continue
        with pytest.raises(ValueError):
            br.parse_end(dict(rec, end_time=str(int(instant.timestamp()) - 7200 + 3600)))


def test_auctionmethod_refuses_a_display_time_with_no_year_and_never_reads_now():
    card = _am_list_card(datetime(2027, 1, 7, 19, 25, tzinfo=UTC), 3600)
    for disp in ("Jan 07 02:25:00 PM", "Jan 7", "tomorrow", "07/01/2027 14:25", "Dec 28"):
        with pytest.raises(ValueError):
            ai.parse_end(dict(card, display_end_time=disp))
    for end in (None, "", "soon", "1.5e9", -1):
        with pytest.raises(ValueError):
            br.parse_end(dict(BIDRL_PAGE["items"][0], end_time=end, end_time_unix=end))


@pytest.mark.parametrize("site,zone", [("rollerauction", "America/Denver"), ("bookerauction", "America/Los_Angeles"),
                                       ("jeffmartin", "America/Chicago")])
def test_auctioneersoftware_naive_time_is_the_tenants_zone_in_both_seasons(site, zone):
    tenant = asw.TENANTS[site]
    assert tenant.tz == zone
    for instant in _year_of_instants(random.Random(SEED), n=200):
        local = instant.astimezone(ZoneInfo(zone))
        if local.fold or (local + timedelta(hours=1)).utcoffset() != local.utcoffset() and local.hour in (1, 2):
            continue                                    # the repeated hour has two answers
        naive = local.replace(tzinfo=None).isoformat()
        assert asw.end_utc({"end_time": naive}, zone) == instant, naive
        assert asw.end_utc({"end_time": instant.isoformat().replace("+00:00", "Z")}, zone) == instant
    for garbled in ("", None, "soon", "13/45/2026", "Jan 7"):
        with pytest.raises(ValueError):
            asw.end_utc({"end_time": garbled}, zone)


def test_txauction_naive_time_is_not_read_as_utc():
    # BUG: txauction's Tenant has tz="UTC" ("a time without an offset was always read as UTC
    # here — unchanged"). The auctioneer is in Texas. A naive end time, should the site ever
    # send one, is read 5 or 6 hours early. House rule: a naive site time is never UTC.
    assert tx.TENANT.tz != "UTC"
    got = asw.end_utc({"end_time": "2026-07-01T10:00:00"}, tx.TENANT.tz)
    assert got == datetime(2026, 7, 1, 15, 0, tzinfo=UTC)


def _gc_stamp(local: datetime, months=None) -> str:
    month = (months or list(gc._MONTHS))[local.month - 1].capitalize()
    hour = local.hour % 12 or 12
    return f"{local.day:02d}-{month}-{local.year} @ {hour}:{local.minute:02d} {'p' if local.hour >= 12 else 'a'}.m."


def test_gcsurplus_time_is_eastern_across_a_year_and_both_dst_changes():
    toronto = ZoneInfo("America/Toronto")
    for instant in _year_of_instants(random.Random(SEED)):
        local = instant.astimezone(toronto)
        got = gc.parse_site_time(_gc_stamp(local))
        if local.fold:                                  # 1:00-1:59 a.m. on 1 November happens twice
            assert got in (instant, instant - timedelta(hours=1))
        else:
            assert got == instant, _gc_stamp(local)
    assert gc.parse_site_time("31-December-2026 @ 12:00 a.m.") == datetime(2026, 12, 31, 5, 0, tzinfo=UTC)
    assert gc.parse_site_time("31-December-2026 @ 12:00 p.m.") == datetime(2026, 12, 31, 17, 0, tzinfo=UTC)
    assert gc.parse_site_time("07-January-2027 @ 4:45 p.m.").year == 2027


@pytest.mark.parametrize("stamp", [
    "30-décembre-2026 @ 16 h 45", "30-decembre-2026 @ 4:45 p.m.", "30-janvier-2027 @ 4:45 p.m.",
    "30-février-2027 @ 4:45 p.m.", "30-août-2026 @ 4:45 p.m.", "30-December-2026 @ 16:45",
    "30-December-2026 @ 0:45 a.m.", "30-December-2026 @ 13:45 p.m.", "30-December-2026 @ 4:60 p.m.",
    "31-November-2026 @ 4:45 p.m.", "30-December @ 4:45 p.m.", "7-January @ 4:45 p.m.", "December 28",
    "30-December-2026", "", "30-December-2026 @ 4:45 P.M.", "30-December-26 @ 4:45 p.m."])
def test_gcsurplus_french_garbled_or_yearless_time_raises(stamp):
    with pytest.raises(ValueError):
        gc.parse_site_time(stamp)


def test_a_wall_time_that_does_not_exist_is_refused():
    # BUG: 2:30 a.m. on 8 March 2026 does not exist in Eastern or Mountain time. Both parsers
    # attach the zone with datetime.replace(tzinfo=…), which invents an instant for it (the
    # pre-change offset) instead of raising. A site that prints such a time is not in the
    # zone the adapter assumes — the one signal that the zone proof is wrong is thrown away.
    with pytest.raises(ValueError):
        gc.parse_site_time("08-March-2026 @ 2:30 a.m.")
    with pytest.raises(ValueError):
        asw.end_utc({"end_time": "2026-03-08T02:30:00"}, "America/Denver")


# ═════════════════════════════════════════════════════════════════════════════
# 4. Money
# ═════════════════════════════════════════════════════════════════════════════

MISSING_OR_GARBLED = ["", None, "Free", "-5", "CA$ 120.00", "USD 5", "5 USD", "N/A", "<b>5</b>", "$", "five"]


@pytest.mark.parametrize("value", MISSING_OR_GARBLED + [float("nan"), float("inf"), float("-inf"), True])
def test_auctionmethod_money_fails_loud(value):
    with pytest.raises(ValueError):
        br.TENANT.money(value, what="current_bid", lot_id=1)


def test_auctionmethod_money_reads_us_amounts():
    for text, want in (("$1,250.00", 1250.0), ("1,250", 1250.0), ("1250.5", 1250.5), ("$0", 0.0), ("0.00", 0.0),
                       (10 ** 12, 1e12)):
        assert br.TENANT.money(text, what="x", lot_id=1) == want


@pytest.mark.parametrize("value", MISSING_OR_GARBLED)
def test_auctioneersoftware_money_fails_loud(value):
    with pytest.raises(ValueError):
        asw._money(value, what="winning_bid_amount", lot_id=1)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "nan", "inf", "Infinity"])
def test_auctioneersoftware_money_refuses_nan_and_infinity(value):
    # BUG: _money() checks `f < 0` only. NaN and Infinity come back as the price (json.loads
    # reads the bare tokens NaN / Infinity). AuctionMethod's money() refuses both.
    with pytest.raises(ValueError):
        asw._money(value, what="winning_bid_amount", lot_id=1)


@pytest.mark.parametrize("fn", [lambda v: br.TENANT.money(v, what="x", lot_id=1),
                                lambda v: asw._money(v, what="x", lot_id=1)], ids=["auctionmethod", "auctioneersoftware"])
@pytest.mark.parametrize("value,misread", [("$1.250,00", 1.25), ("120,00 $", 12000.0), ("1.234,50", 1.2345),
                                           ("1e3", 1000.0), ("1_000", 1000.0), ("１２３", 123.0)])
def test_a_foreign_or_odd_number_format_is_garbled_not_a_price(fn, value, misread):
    # BUG: both money parsers strip "$" and "," and hand the rest to float(). A decimal comma
    # is read 100x too high ("120,00 $" -> 12000.0) or 1000x too low ("$1.250,00" -> 1.25);
    # "1e3", "1_000" and full-width digits are accepted too. GCSurplus refuses every one.
    with pytest.raises(ValueError):
        fn(value)


@pytest.mark.parametrize("value", ["1,250", "1250.5", "$0", "0.00", "", None, "Free", "-5", "1e3", "$1.250,00",
                                   "CA$ 120.00", "120,00 $", "USD 5", "5 USD", float("nan"), float("inf"), 10 ** 12,
                                   "$1,25.00", "$12,3456.00", "$ 1 250.00", "1 250,00 $", "$5", "$5.5", "$5.555"])
def test_gcsurplus_money_is_strict(value):
    with pytest.raises(ValueError):
        gc.parse_money(value, what="current bid", lot_id="1/2")


def test_gcsurplus_reads_cad_only_and_never_loses_the_code():
    assert gc.parse_money("$1,250.00", what="x", lot_id=1) == 1250.0
    assert gc.parse_money("$ 15.00", what="x", lot_id=1) == 15.0
    rows = gc.parse_listing(GC_LISTING)["rows"]
    assert {gc.row_to_lot(r).currency_code for r in rows} == {"CAD"}
    for label in ("USD", "EUR", "", "CA"):
        page = GC_LISTING.replace("Current Bid (CAD)", f"Current Bid ({label})" if label else "Current Bid")
        for r in gc.parse_listing(page)["rows"]:
            with pytest.raises(ValueError):
                gc.row_to_lot(r)


def test_gcsurplus_row_with_a_bid_is_never_priced_at_its_minimum_bid():
    by_lcn = {r["lcn"]: r for r in gc.parse_listing(GC_LISTING)["rows"]}
    with_bid, no_bid = by_lcn["783749"], by_lcn["785719"]
    assert gc.row_to_lot(with_bid).current_bid == 51.0 and gc.row_to_lot(with_bid).bid_count == 1
    assert gc.row_to_lot(no_bid).current_bid == 15.0 and gc.row_to_lot(no_bid).bid_count == 0
    page = GC_LISTING.replace('id="bidDateId-783749"', 'id="bidDate-783749"')     # the bid marker is renamed
    row = {r["lcn"]: r for r in gc.parse_listing(page)["rows"]}["783749"]
    with pytest.raises(ValueError):
        gc.row_to_lot(row)


def test_auctionmethod_price_is_the_live_bid_and_never_a_neighbour_field():
    rec = dict(BIDRL_PAGE["items"][0], bid_count="21", current_bid="5.75", starting_bid="1.00")
    noise = dict(minimum_bid="99999", buyer_premium="88888", lot_number="77777", quantity="66666",
                 bid_increment="55555", reserve_price="44444", buy_now="33333")
    assert br.parse_price({**rec, **noise}) == 5.75
    assert br.parse_price({**rec, **noise, "bid_count": "0"}) == 1.00          # no bid: the starting bid
    for count in (None, "", "many", "1.0", -1, True):
        with pytest.raises(ValueError):
            br.parse_price({**rec, "bid_count": count})
    with pytest.raises(ValueError):                                            # bids, but a zero live bid
        br.parse_price({**rec, "current_bid": "0.00"})


def test_auctioneersoftware_price_never_reads_a_neighbour_field():
    card = asw_card(1, bid_count=3, winning_bid_amount=250, starting_bid=5, required_bid=99999,
                    bid_increment=88888, buyer_premium=77777, lot_number="66666", reserve_price=55555)
    assert asw.parse_price(card) == 250.0
    assert asw.parse_price(dict(card, bid_count=0)) == 5.0


@pytest.mark.parametrize("bid_count", [DELETE, None, "", -3])
def test_auctioneersoftware_lot_with_a_live_bid_is_not_priced_at_its_starting_bid(bid_count):
    # BUG: parse_price() does `int(lot.get("bid_count") or 0) > 0`. A missing, null, empty or
    # negative bid_count is "no bids", so a lot the site shows at a $250 winning bid is
    # stored at its $5 starting bid with bid_count 0 (or -3). House rule: no-bid =
    # bid_count == 0 only. AuctionMethod raises on every one of these.
    card = asw_card(1, winning_bid_amount=250, starting_bid=5)
    if bid_count is DELETE:
        card.pop("bid_count")
    else:
        card["bid_count"] = bid_count
    try:
        lot = asw.card_to_lot(card, tenant=ROLLER)
    except ValueError:
        return
    assert (lot.current_bid, lot.bid_count) == (250.0, 0), f"stored ${lot.current_bid} with {lot.bid_count} bids"


def test_auctioneersoftware_lot_with_bids_and_a_zero_winning_bid_fails_loud():
    # BUG: bids > 0 and winning_bid_amount = 0 is stored as a $0.00 lot with bids.
    # AuctionMethod's parse_price() raises for the same record ("lot has bids but ... 0").
    with pytest.raises(ValueError):
        asw.parse_price(asw_card(1, bid_count=4, winning_bid_amount=0, starting_bid=5))


def test_auctioneersoftware_lot_without_a_status_is_not_stored_as_sold():
    # BUG: _status() returns "CLO" for anything that is not exactly status 100. A card whose
    # `auction_lot_status` is missing or null — a live lot on a changed page — is stored as
    # closed, and with bids as is_sold=True: an invented sale at the current bid.
    card = asw_card(1, bid_count=4, winning_bid_amount=250, starting_bid=5)
    card.pop("auction_lot_status")
    try:
        lot = asw.card_to_lot(card, tenant=ROLLER)
    except ValueError:
        return
    assert not lot.is_sold and lot.status == "STA", f"status {lot.status}, is_sold {lot.is_sold}"


# ═════════════════════════════════════════════════════════════════════════════
# Privacy
# ═════════════════════════════════════════════════════════════════════════════

def test_no_user_agent_names_the_operator():
    agents = [am.UA, asw.UA, gc.UA, tx.UA] + [t.user_agent for t in asw.TENANTS.values()]
    for ua in agents:
        assert not re.search(r"(?i)blackwhole|black-whole|surpluslens|abdel|nasser|@|\+http", ua), ua


def test_auctionmethod_keeps_no_bidder_and_no_description():
    rec = dict(BIDRL_OPEN, high_bidder="jane_doe_77", high_bidder_id="424242", winning_bidder="Jane Q Doe",
               bidder_email="jane@example.com", description="Call Bob at 555-867-5309")
    lot = br.record_to_lot(rec)
    blob = json.dumps(lot.raw, default=str) + lot.title + lot.description + lot.seller
    for secret in ("jane_doe_77", "424242", "Jane Q Doe", "jane@example.com", "867-5309"):
        assert secret not in blob
    assert lot.high_bidder == 0


def test_auctioneersoftware_keeps_no_bidder():
    card = asw_card(1, bid_count=2, winning_bid_amount=50, winning_bidder={"first_name": "Jane", "last_name": "Doe"},
                    high_bidder_paddle="P-4242", am_winning=False)
    lot = asw.card_to_lot(card, tenant=ROLLER)
    blob = json.dumps(lot.raw, default=str) + lot.seller
    assert "Jane" not in blob and "P-4242" not in blob and lot.high_bidder == 0


# ═════════════════════════════════════════════════════════════════════════════
# 7. Registry, ids, run_discovery.sh
# ═════════════════════════════════════════════════════════════════════════════

NEW = {"bidrl": 19, "rollerauction": 20, "bookerauction": 21, "jeffmartin": 22, "gcsurplus": 23}
RESERVED = {3, 4, 5, 6, 7, 8, 13, 17}


def test_ordinals_are_unique_and_the_new_five_are_19_to_23():
    ordinals = [s.ordinal for s in sites.SITES.values()]
    assert len(ordinals) == len(set(ordinals)) and not set(ordinals) & RESERVED
    assert {k: sites.SITES[k].ordinal for k in NEW} == NEW
    for key, tenant in asw.TENANTS.items():
        assert sites.SITES[key].ordinal == tenant.ordinal and tenant.site == key
        assert urlsplit(tenant.base_url).netloc.endswith(sites.SITES[key].host)
    assert (br.ORDINAL, gc.ORDINAL, ai.ORDINAL, tx.ORDINAL) == (19, 23, 15, 10)
    daily = re.search(r'DISCOVERY_DAILY_SITES:-([^}]+)}', (ROOT / "scripts" / "run_discovery.sh").read_text()).group(1)
    assert set(NEW) <= set(daily.split()) and all(sites.SITES[k].enabled for k in NEW)   # live since 71df5b6


def test_star_prefixes_are_unique_and_none_starts_another():
    prefixes = list(sites.STAR_PREFIX.values())
    assert len(prefixes) == len(set(prefixes))
    assert all(re.fullmatch(r"[a-z]{2}", p) for p in prefixes)
    assert not [(a, b) for a in prefixes for b in prefixes if a != b and b.startswith(a)]
    for site in NEW:
        key = sites.star_key(site, "12/34")
        assert key and key.split(":", 1)[0] == sites.STAR_PREFIX[site]


@pytest.mark.parametrize("site", sorted(NEW) + ["auctionsinternational"])
def test_lot_url_round_trips_through_its_link_pattern(site):
    rng = random.Random(SEED)
    spec = sites.SITES[site]
    for _ in range(50):
        native = f"{rng.randrange(1, 10 ** 7)}/{rng.randrange(1, 10 ** 9)}"
        url = spec.lot_url(SimpleNamespace(site=site, native_id=native))
        assert urlsplit(url).scheme == "https" and urlsplit(url).netloc.endswith(spec.host)
        assert sites.star_key_from_link(url) == sites.star_key(site, native)
        assert sites.lot_url({"site": site, "native_id": native}) == url


@pytest.mark.parametrize("link", [
    "https://evil.com/?x=bidrl.com/auction/1/item/2",
    "https://notbidrl.com/auction/1/item/2/",
    "https://evil.test/gcsurplus.ca/mn-eng.cfm?scn=1&lcn=2",
    "https://evil.test/r?u=https://bid.rollerauction.com/auctions/1/lot/2",
    "https://fakejeffmartinauctioneers.com/auctions/1/lot/2",
    "https://evil.test/www.bookerauction.co/auctions/1/lot/2",
    "https://xauctionsinternational.com/auction/1/item/2/",
    "https://www.bidrl.com.evil.test/auction/1/item/2/",
])
def test_a_link_on_another_host_never_resolves_to_a_site(link):
    # BUG: star_key_from_link() runs each `_LINK_KEYS` pattern with re.search on the whole
    # string: no scheme, no host boundary. A link on any other host that merely CONTAINS
    # "bidrl.com/auction/1/item/2" (in its path, its query, or as the tail of its host name)
    # resolves to that site's star key.
    assert sites.star_key_from_link(link) is None


@pytest.mark.parametrize("link", ["https://www.bidrl.com/auction/١/item/٢/",
                                  "https://gcsurplus.ca/mn-eng.cfm?snc=wfsav&scn=１&lcn=２"])
def test_a_link_with_non_ascii_digits_does_not_build_a_star_key(link):
    # BUG: `\d` in the link patterns matches every Unicode digit, so "br:١/٢" is a star key.
    # The branch's own public-lot work made ids ASCII-only; these patterns were left out.
    assert sites.star_key_from_link(link) is None


HOSTILE_IDS = ["../../x/y", "1/2/../../../api/graphql", "//evil.test/x", "1/2?search=x", "1/2#frag", "1\n/2",
               "1/2\r\nHost: evil.test", "@evil.test/1", "1/2@evil.test", "1/ 2", "", "/", "1/", "/2", "a/b",
               "1/2/3", "١/٢", "²/³", "1/-2", "1/2%2f..%2f..", "https://evil.test/1/2"]


@pytest.mark.parametrize("site", ["bidrl", "auctionsinternational", "gcsurplus"])
def test_a_hostile_native_id_never_builds_a_url(site):
    spec = sites.SITES[site]
    for nid in HOSTILE_IDS:
        if nid.replace("/", "").isdigit() and nid.count("/") == 1:
            continue                                    # non-ASCII digits: the BUG test below
        with pytest.raises(ValueError):
            spec.lot_url(SimpleNamespace(site=site, native_id=nid))


@pytest.mark.parametrize("site", ["rollerauction", "bookerauction", "jeffmartin", "txauction"])
def test_auctioneersoftware_refuses_a_native_id_that_is_not_two_numbers(site):
    # BUG: auctioneersoftware.lot_url() only checks that both halves are non-empty. "../", "?",
    # "#", a newline and "@" all go into the URL: refetch()/fetch_gallery() would request
    # /api/… or a `search` URL (robots-disallowed) for an id like "1/2/../../../api/graphql",
    # and the public lot link carries whatever the id holds. The host itself cannot change.
    spec = sites.SITES[site]
    built = []
    for nid in HOSTILE_IDS:
        try:
            url = spec.lot_url(SimpleNamespace(site=site, native_id=nid))
        except ValueError:
            continue
        assert urlsplit(url).hostname.endswith(spec.host), f"{nid!r} left the host: {url}"
        built.append(nid)
    assert not built, f"URL built for {built}"


@pytest.mark.parametrize("site", ["bidrl", "auctionsinternational", "gcsurplus"])
def test_native_id_digits_are_ascii(site):
    # BUG: split_native_id() / gcsurplus.lot_url() test the halves with str.isdigit(), which
    # is True for "١", "２" and "²". Such an id builds a lot URL with those characters in it.
    spec = sites.SITES[site]
    for nid in ("١/٢", "１/２", "²/³"):
        with pytest.raises(ValueError):
            spec.lot_url(SimpleNamespace(site=site, native_id=nid))


def test_gcsurplus_next_link_cannot_leave_the_host():
    # BUG: parse_listing() only checks that the next link contains "/mn-eng.cfm?". An absolute
    # or protocol-relative href passes, and discover() requests it: another host, at our pace,
    # with our headers.
    for href in ("https://evil.test/mn-eng.cfm?str=26", "//evil.test/mn-eng.cfm?str=26",
                 "http://gcsurplus.ca/mn-eng.cfm?str=26"):
        page = re.sub(r'(<li class="next\s*">\s*<a href=")[^"]+', lambda m: m.group(1) + href, GC_LISTING)
        assert href in page
        try:
            nxt = gc.parse_listing(page)["next_url"]
        except ValueError:
            continue
        assert nxt.startswith("https://gcsurplus.ca/"), nxt


def test_gcsurplus_category_code_is_digits_only():
    for code in ("7100&x=1", "7100#", "../", "71 00", "abc", "7100\n"):
        with pytest.raises(ValueError):
            gc.listing_url(code)
    assert gc.listing_url("7100").startswith("https://gcsurplus.ca/mn-eng.cfm?")


def test_run_discovery_script_parses_and_quotes_the_site_name():
    script = ROOT / "scripts" / "run_discovery.sh"
    assert subprocess.run(["sh", "-n", str(script)], capture_output=True).returncode == 0
    text = script.read_text()
    uses = re.findall(r"--site (\S+)", text)
    assert uses and all(u == '"$site"' or re.fullmatch(r"[a-z_]+", u) for u in uses), uses
    loop = text[text.index("for site in $DAILY_SITES"):]
    assert loop.count("|| echo") == 3, "every step of a daily site is non-fatal"
    assert "eval" not in text


def test_run_discovery_site_list_is_not_glob_expanded():
    # BUG: `for site in $DAILY_SITES` is unquoted on purpose (word splitting) but that also
    # glob-expands. DISCOVERY_DAILY_SITES="*" runs `deals.cli discover --site <every file>`.
    # Operator-set env only, so a note: `set -f` before the loop closes it.
    text = (ROOT / "scripts" / "run_discovery.sh").read_text()
    head = text[:text.index("for site in $DAILY_SITES")]
    assert re.search(r"^\s*set -f\b|^\s*set -o noglob", head, re.M)


# ═════════════════════════════════════════════════════════════════════════════
# 8. `deals.cli discover --site X --dry-run`, end to end
# ═════════════════════════════════════════════════════════════════════════════

def _good_bidrl(url, kw, n):
    return Resp(am_page([am_record(BIDRL_PAGE["items"][0], i) for i in range(4)]))


def _one_bad_bidrl(url, kw, n):
    recs = [am_record(BIDRL_PAGE["items"][0], i) for i in range(4)]
    recs[2]["current_bid"] = "N/A"
    return Resp(am_page(recs))


def _all_bad_bidrl(url, kw, n):
    return Resp(am_page([am_record(BIDRL_PAGE["items"][0], i, current_bid="N/A") for i in range(4)]))


def _gc_page(mutate=lambda h: h):
    return lambda url, kw, n: Resp(mutate(GC_LISTING.replace('<li class="next ">', '<li class="nxt">')))


E2E = {
    "bidrl": dict(make=bidrl, good=_good_bidrl, one_bad=_one_bad_bidrl, all_bad=_all_bad_bidrl, n=4),
    "rollerauction": dict(
        make=roller, n=4, good=roller_site(),
        one_bad=roller_site([asw_card(0), asw_card(1), asw_card(2, starting_bid="N/A"), asw_card(3)]),
        all_bad=roller_site([asw_card(i, starting_bid="N/A") for i in range(4)])),
    "gcsurplus": dict(
        make=gcsurplus, n=25, good=_gc_page(),
        one_bad=_gc_page(lambda h: h.replace('id="currentBidId-783749">$51.00<', 'id="currentBidId-783749">n/a<')),
        all_bad=_gc_page(lambda h: h.replace("Current Bid (CAD)", "Current Bid"))),
}


def _dry_run(monkeypatch, capsys, site, handler):
    """Runs `deals.cli discover --site <site> --dry-run` in process. Every write path and
    every DB connection raises, so a touched store fails the test."""
    import deals.cli as cli
    import deals.discover as discover
    from automation import db

    def touched(*a, **kw):
        raise AssertionError("--dry-run touched the store")
    for mod, names in ((discover, ("upsert_lot", "set_poll_schedule", "set_archived_images", "archive_lot_images",
                                   "apply_classification")), (db, ("connect",))):
        for name in names:
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, touched)
    monkeypatch.setattr(cli, "run_discovery", touched)
    monkeypatch.delenv("DEALS_PROFILE", raising=False)
    adapter, s = E2E[site]["make"](handler)
    monkeypatch.setattr(sites, "get_adapter", lambda key: adapter)
    monkeypatch.setattr(sys, "argv", ["deals.cli", "discover", "--site", site, "--dry-run"])
    err = None
    try:
        cli.main()
    except SystemExit as e:
        err = e if e.code not in (0, None) else None
    except Exception as e:  # noqa: BLE001
        err = e
    out = capsys.readouterr()
    return err, out.out, out.err, s


@pytest.mark.parametrize("site", sorted(E2E))
def test_dry_run_prints_the_lots_and_writes_nothing(site, monkeypatch, capsys):
    err, out, _stderr, _s = _dry_run(monkeypatch, capsys, site, E2E[site]["good"])
    assert err is None
    assert f"[dry-run] {site}: {E2E[site]['n']} lot(s), nothing written" in out
    assert out.count(f"{site}:") >= E2E[site]["n"]


@pytest.mark.parametrize("site", sorted(E2E))
def test_dry_run_on_a_blocked_site_fails_and_says_why(site, monkeypatch, capsys):
    err, out, _stderr, s = _dry_run(monkeypatch, capsys, site, lambda url, kw, n: Resp("denied", 403))
    assert type(err) is RuntimeError and "403" in str(err) and "stopping" in str(err)
    assert "nothing written" not in out and len(s.calls) == 1


@pytest.mark.parametrize("site", sorted(E2E))
def test_dry_run_with_one_garbled_lot_keeps_the_rest_and_names_it(site, monkeypatch, capsys):
    err, out, stderr, _s = _dry_run(monkeypatch, capsys, site, E2E[site]["one_bad"])
    assert err is None
    assert f"[dry-run] {site}: {E2E[site]['n'] - 1} lot(s)" in out
    assert stderr.count("skipping bad") == 1


@pytest.mark.parametrize("site", sorted(E2E))
def test_a_run_where_every_lot_is_garbled_does_not_exit_clean(site, monkeypatch, capsys):
    # BUG: when the adapter skips EVERY lot it read, `deals.cli discover` prints
    # "[dry-run] <site>: 0 lot(s), nothing written" (a real run: DiscoveryReport(discovered=0))
    # and exits 0. run_discovery.sh then prints no FAILED line: the cron is green while the
    # site stores nothing. The adapters count nothing, so the CLI cannot tell "0 lots on the
    # site" from "N lots, none readable".
    err, out, stderr, _s = _dry_run(monkeypatch, capsys, site, E2E[site]["all_bad"])
    assert stderr.count("skipping bad") == E2E[site]["n"]
    assert err is not None, f"exit 0 with: {out.strip().splitlines()[-1]}"
