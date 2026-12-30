"""GCSurplus adapter — fixture-only. requests.get is monkeypatched to raise, so any
accidental fetch fails the test; the adapter's own transport is fed a fake
session that serves the saved pages."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import deals.adapters.gcsurplus as gc
from deals import sites
from deals.adapters.gcsurplus import (GcSurplusAdapter, lot_to_snapshot, lot_url, listing_url,
                                      parse_listing, parse_lot_page, parse_money, parse_price,
                                      parse_site_time, parse_sold_rows, row_to_lot)
from deals.models import lot_key, synth_ids
from tests.deals.adapter_contract import check_lots

FIX = Path("tests/deals/fixtures/gcsurplus")
LISTING = (FIX / "listing_page.html").read_text()
LISTING_2 = (FIX / "listing_page_2.html").read_text()
BUY_NOW = (FIX / "listing_buy_now.html").read_text()
CLOSED_BID_EMPTY = (FIX / "listing_closed_bid_empty.html").read_text()
FRENCH = (FIX / "listing_page_fr.html").read_text()
SOLD = (FIX / "sold_page.html").read_text()
LOT = (FIX / "lot_page.html").read_text()
LOT_NO_BID = (FIX / "lot_page_no_bid.html").read_text()
LOT_CLOSED = (FIX / "lot_page_closed.html").read_text()
LOT_ERROR = (FIX / "lot_page_error.html").read_text()

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("fixture test touched the network")
    monkeypatch.setattr(gc.requests, "get", boom)


class _Resp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise gc.requests.HTTPError(str(self.status_code))


class _Session:
    """Serves fixtures by exact URL; records every URL."""
    def __init__(self, pages: dict[str, str], status: dict[str, int] | None = None):
        self.pages, self.status, self.urls = pages, status or {}, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        assert allow_redirects is False, "the HTTP client must never follow a redirect by itself"
        self.urls.append(url)
        assert headers and headers["User-Agent"] == "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: no operator, no project
        assert "/mn-eng.cfm?" in url, "English pages only"
        assert "ouv-log" not in url, "logged-out only"
        if url in self.pages:
            return _Resp(self.pages[url], self.status.get(url, 200))
        return _Resp("", 404)


def _lots(html):
    return [row_to_lot(r) for r in parse_listing(html)["rows"]]


def _row(html, lcn):
    return next(r for r in parse_listing(html)["rows"] if r["lcn"] == lcn)


# ── pure parsing ─────────────────────────────────────────────────────────────

def test_listing_lots_pass_the_contract():
    page = parse_listing(LISTING)
    assert page["total"] == 128 and len(page["rows"]) == 25
    lots = _lots(LISTING)
    check_lots(lots, site="gcsurplus")
    assert all(l.account_id == -23 and l.auction_id == 0 for l in lots)
    assert all(l.status == "STA" and not l.is_sold for l in lots)
    assert all(l.hero_image_url.startswith("https://gcsurplus.ca/") for l in lots)
    assert all(l.native_category_id == "7100" for l in lots)
    assert {l.native_category_name for l in lots} == {"Office furniture and equipment, household furniture"}


def test_every_lot_is_priced_in_cad():
    assert {l.currency_code for l in _lots(LISTING) + _lots(LISTING_2)} == {"CAD"}
    assert row_to_lot(parse_lot_page(LOT)).currency_code == "CAD"


def test_a_price_label_in_another_currency_is_refused():
    bad = LISTING.replace("Current Bid (CAD):", "Current Bid (USD):")
    with pytest.raises(ValueError, match="CAD"):
        _lots(bad)


def test_lot_with_a_bid_reads_the_current_bid():
    lot = row_to_lot(_row(LISTING, "783749"))
    assert lot.native_id == "621451/783749"
    assert lot.title == "3-Piece Height Adjustable Desk Set"
    assert lot.current_bid == 51.0
    assert lot.bid_count == 1 and lot.raw["bid_count_exact"] is False   # the list shows no count
    assert (lot.city, lot.state) == ("Edmonton", "AB")
    assert (lot.asset_id, lot.account_id, lot.auction_id) == synth_ids("gcsurplus", lot.native_id, ordinal=23)


def test_lot_without_a_bid_reads_the_minimum_bid():
    lot = row_to_lot(_row(LISTING, "785860"))
    assert lot.title == "Lot of 16 Assorted Office Chairs"
    assert lot.current_bid == 125.0 and lot.opening_bid == 125.0
    assert lot.bid_count == 0
    assert (lot.city, lot.state) == ("WINNIPEG", "MB")


def test_province_code_goes_where_the_state_goes():
    states = {l.state for l in _lots(LISTING)}
    assert states <= gc.PROVINCES and {"AB", "BC", "QC", "MB", "ON", "NS"} <= states


def test_price_fails_loud_on_a_mutilated_record():
    rec = dict(_row(LISTING, "783749"))
    for bad in (None, "", "n/a", "$", "51", "$51,00", "51,00 $", "$-5.00", "$1,23.00"):
        rec["current_bid_text"] = bad
        with pytest.raises(ValueError):
            parse_price(rec)
        with pytest.raises(ValueError):
            row_to_lot(rec)
    no_bid = dict(_row(LISTING, "785860"))
    no_bid["min_bid_text"] = None
    with pytest.raises(ValueError, match="minimum bid"):
        row_to_lot(no_bid)


def test_money_is_strict_english():
    assert parse_money("$1,025.00", what="x", lot_id="1") == 1025.0
    assert parse_money("$ 15.00", what="x", lot_id="1") == 15.0
    assert parse_money("$0.00", what="x", lot_id="1") == 0.0
    for french in ("1 025,00 $", "15,00 $", "$15,00"):
        with pytest.raises(ValueError):
            parse_money(french, what="x", lot_id="1")


# ── close time: one zone for the whole site (US/Canada Eastern) ──────────────

def test_site_time_is_eastern_winter_and_summer():
    assert parse_site_time("30-December-2026 @ 4:45 p.m.") == datetime(2026, 12, 30, 21, 45, tzinfo=UTC)   # EST = UTC-5
    assert parse_site_time("02-July-2026 @ 9:20 p.m.") == datetime(2026, 7, 3, 1, 20, tzinfo=UTC)          # EDT = UTC-4
    assert parse_site_time("31-December-2026 @ 12:59 a.m.") == datetime(2026, 12, 31, 5, 59, tzinfo=UTC)
    assert parse_site_time("31-December-2026 @ 12:33 p.m.") == datetime(2026, 12, 31, 17, 33, tzinfo=UTC)


def test_close_time_matches_the_pages_own_countdown():
    """The proof that an Edmonton (Mountain) lot's close is printed in Eastern
    time: the page was fetched at 20:58:38 UTC and said "46 minutes 22 seconds"
    remaining for a lot that closes "4:45 p.m."."""
    fetched = datetime(2026, 12, 30, 20, 58, 38, tzinfo=UTC)
    lot = row_to_lot(_row(LISTING, "783749"))
    assert lot.state == "AB"
    assert lot.end_utc == datetime(2026, 12, 30, 21, 45, tzinfo=UTC)
    assert lot.end_utc - fetched == timedelta(minutes=46, seconds=22)


@pytest.mark.parametrize("page", [LOT, LOT_NO_BID, LOT_CLOSED])
def test_lot_page_close_matches_the_servers_own_clock(page):
    """Every lot page carries the close and the server's "now" as naive local
    stamps. Fetch time (UTC) minus the server "now" is the site's UTC offset;
    the parsed close must agree with it."""
    fetched = datetime.strptime(re.search(r"fetched ([\d-]+ [\d:]+) UTC", page).group(1),
                                "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    sysdate = datetime.strptime(re.search(r"hSysdate\" value=\"\{ts '([^']+)'", page).group(1), "%Y-%m-%d %H:%M:%S")
    closing = datetime.strptime(re.search(r'hClosingDt" value="([\d-]+ [\d:]+)', page).group(1), "%Y-%m-%d %H:%M:%S")
    offset = fetched.replace(tzinfo=None) - sysdate
    assert abs(offset - timedelta(hours=5)) < timedelta(seconds=5)          # December: EST
    assert gc._end_utc(parse_lot_page(page)) == (closing + timedelta(hours=5)).replace(tzinfo=UTC)


def test_garbled_or_french_time_raises():
    for bad in ("", "30-décembre-2026 @ 16 h 45", "30-December-2026", "2026-12-30 16:45", "30-December-2026 @ 16:45 p.m."):
        with pytest.raises(ValueError):
            parse_site_time(bad)


# ── French pages are never read as English ───────────────────────────────────

def test_french_page_is_refused():
    with pytest.raises(ValueError, match="English"):
        parse_listing(FRENCH)
    with pytest.raises(ValueError, match="English"):
        parse_lot_page(LOT.replace('lang="en"', 'lang="fr"'))


# ── other sale types, empty and error pages ──────────────────────────────────

def test_buy_now_rows_are_not_auction_lots():
    rows = parse_listing(BUY_NOW)["rows"]
    assert len(rows) == 3 and {r["kind"] for r in rows} == {"Buy Now"}
    for r in rows:
        with pytest.raises(ValueError, match="Open Bidding"):
            row_to_lot(r)


def test_an_empty_result_is_empty_but_a_page_without_results_raises():
    page = parse_listing(CLOSED_BID_EMPTY)
    assert page == {"total": 0, "rows": [], "next_url": None}
    with pytest.raises(ValueError, match="no listing markup"):
        parse_listing(LOT_ERROR)
    with pytest.raises(ValueError, match="no listing markup"):
        parse_listing("<html lang=\"en\"><body>Access denied</body></html>")


def test_the_sites_error_page_is_not_a_lot():
    with pytest.raises(ValueError, match="error page"):
        parse_lot_page(LOT_ERROR)


# ── lot page ─────────────────────────────────────────────────────────────────

def test_lot_page_with_a_bid():
    rec = parse_lot_page(LOT)
    assert rec["native_id"] == "622604/784961"
    assert rec["title"] == "3 Matching Stackable Reception Chairs"
    assert parse_price(rec) == 15.0 and rec["has_bid"] is True and rec["closed"] is False
    assert gc._end_utc(rec) == datetime(2027, 1, 3, 2, 20, tzinfo=UTC)
    assert rec["quantity"] == "3 (each)"
    assert "Stackable" in rec["description"]
    assert len(rec["_gallery"]) == 4 and all(u.startswith("https://gcsurplus.ca/ic-ci/images/") for u in rec["_gallery"])
    lot = row_to_lot(rec)
    check_lots([lot], site="gcsurplus")
    assert (lot.city, lot.state, lot.zip) == ("Winnipeg", "MB", "R3C 3G8")
    assert lot.opening_bid == 15.0 and lot.hero_image_url == rec["_gallery"][0]


def test_lot_page_without_a_bid_reads_the_minimum_bid():
    rec = parse_lot_page(LOT_NO_BID)
    assert rec["native_id"] == "623463/785860" and rec["has_bid"] is False
    assert parse_price(rec) == 125.0
    snap = lot_to_snapshot(rec, now=datetime(2026, 12, 30, 21, 0, 9, tzinfo=UTC))
    assert (snap.asset_id, snap.account_id, snap.auction_id) == synth_ids("gcsurplus", "623463/785860", ordinal=23)
    assert (snap.bid_count, snap.current_bid, snap.status) == (0, 125.0, "STA")
    assert snap.end_utc == datetime(2026, 12, 31, 17, 33, tzinfo=UTC)


def test_closed_lot_page_keeps_the_final_bid():
    rec = parse_lot_page(LOT_CLOSED)
    assert rec["closed"] is True and parse_price(rec) == 21.0
    lot = row_to_lot(rec)
    assert lot.status == "CLO" and lot.is_sold and lot.end_utc == datetime(2026, 12, 30, 21, 0, tzinfo=UTC)


def test_lot_page_price_fails_loud():
    with pytest.raises(ValueError):
        row_to_lot(parse_lot_page(LOT.replace('class="blueBold">$15.00<', 'class="blueBold"><')))
    with pytest.raises(ValueError):
        row_to_lot(parse_lot_page(LOT.replace('class="blueBold">$15.00<', 'class="blueBold">15,00 $<')))


# ── sold list (parser only; not wired to a store) ────────────────────────────

def test_sold_list_states_the_price_in_cad():
    rows = parse_sold_rows(SOLD)
    assert len(rows) == 8
    by = {r["lcn"]: r for r in rows}
    assert by["785207"] == {"lcn": "785207", "title": "5 Storage Cabinets", "price": 50.0, "currency": "CAD",
                            "in_progress": False, "sold_on": "2026-12-30", "category_id": "7100",
                            "city": "CALGARY", "state": "AB"}
    assert by["785617"]["price"] == 16.0 and by["785617"]["in_progress"] is True


# ── URLs + registry ──────────────────────────────────────────────────────────

def test_urls():
    assert listing_url() == ("https://gcsurplus.ca/mn-eng.cfm?snc=wfsav&sc=ach-shop&vndsld=0&sf=ferm-clos"
                             "&so=ASC&saleType=OB&hpcs=&str=1&sr=1&rpp=25")
    assert "&hpcs=7100&" in listing_url("7100")
    assert lot_url("622604/784961") == ("https://gcsurplus.ca/mn-eng.cfm?snc=wfsav&sc=enc-bid&scn=622604&lcn=784961"
                                        "&lct=L&srchtype=&lci=&str=1&lotnf=1&frmsr=1&sf=ferm-clos&saleType=A")
    for bad in ("", "784961", "a/b", "622604/"):
        with pytest.raises(ValueError):
            lot_url(bad)
    with pytest.raises(ValueError):
        listing_url("71; drop")


def test_registered_with_ordinal_23():              # switched on 2026-12-30
    spec = sites.SITES["gcsurplus"]
    assert spec.ordinal == 23 and spec.enabled is True and "gcsurplus" in sites.enabled_sites()
    assert spec.archive is False and spec.classify is False
    assert isinstance(sites.get_adapter("gcsurplus"), GcSurplusAdapter)
    lot = row_to_lot(_row(LISTING, "783749"))
    assert sites.lot_url(lot) == lot_url("621451/783749")
    assert sites.star_key("gcsurplus", lot.native_id) == "gc:621451/783749"
    assert sites.star_key_from_link(sites.lot_url(lot)) == "gc:621451/783749"


# ── adapter over a fake session ──────────────────────────────────────────────

def _adapter(pages, status=None):
    s = _Session(pages, status)
    return GcSurplusAdapter(session=s, delay_s=0), s


def test_discover_follows_the_pages_own_next_link():
    page1 = parse_listing(LISTING)
    a, s = _adapter({listing_url(): LISTING, page1["next_url"]: LISTING_2})
    lots = list(a.discover(max_pages=2))
    check_lots(lots, site="gcsurplus")
    assert len(lots) == 30 and s.urls == [listing_url(), page1["next_url"]]
    assert page1["next_url"].startswith("https://gcsurplus.ca/mn-eng.cfm?") and "str=26" in page1["next_url"]


def test_discover_honours_max_pages_category_and_end_before():
    a, s = _adapter({listing_url("7100"): LISTING})
    lots = list(a.discover(category_ids="7100", max_pages=1))
    assert len(lots) == 25 and s.urls == [listing_url("7100")]
    a, _ = _adapter({listing_url(): LISTING})
    early = list(a.discover(max_pages=1, end_before=datetime(2026, 12, 31, 0, 0, tzinfo=UTC)))
    assert [l.native_id.split("/")[1] for l in early] == ["783749", "785719"]


def test_discover_skips_non_auction_rows_and_bad_rows(capsys):
    bad = LISTING.replace('<span id="currentBidId-783749">$51.00</span>', '<span id="currentBidId-783749">n/a</span>')
    a, _ = _adapter({listing_url(): bad})
    lots = list(a.discover(max_pages=1))
    assert len(lots) == 24 and "783749" not in {l.native_id.split("/")[1] for l in lots}
    assert "skipping bad gcsurplus lot 621451/783749" in capsys.readouterr().err
    a, _ = _adapter({listing_url(): BUY_NOW})
    assert list(a.discover(max_pages=1)) == []


def test_a_block_or_a_failed_fetch_is_never_an_empty_answer():
    for code in (403, 429):
        a, s = _adapter({listing_url(): LISTING}, {listing_url(): code})
        with pytest.raises(RuntimeError, match=str(code)):
            list(a.discover(max_pages=1))
        assert len(s.urls) == 1                                   # no retry around a block
    a, _ = _adapter({listing_url(): LISTING}, {listing_url(): 500})
    with pytest.raises(gc.requests.HTTPError):
        list(a.discover(max_pages=1))
    a, _ = _adapter({listing_url(): LOT_ERROR})
    with pytest.raises(ValueError):
        list(a.discover(max_pages=1))
    a, _ = _adapter({listing_url(): FRENCH})
    with pytest.raises(ValueError, match="English"):
        list(a.discover(max_pages=1))


def test_refetch_reads_the_lot_pages():
    a, s = _adapter({listing_url(): LISTING, lot_url("623463/785860"): LOT_NO_BID,
                     lot_url("622604/784961"): LOT_ERROR})
    lots = {l.native_id: l for l in a.discover(max_pages=1)}
    keys = [(l.asset_id, l.account_id, l.auction_id) for l in (lots["623463/785860"], lots["622604/784961"])]
    snaps = a.refetch(keys + [(1, -23, 0)])                       # unknown key: skipped, not fetched
    assert set(snaps) == {lot_key(*keys[0])}                      # the error page is skipped, never a 0
    assert snaps[lot_key(*keys[0])].current_bid == 125.0
    assert sorted(s.urls[1:]) == sorted([lot_url("623463/785860"), lot_url("622604/784961")])


def test_refetch_in_a_fresh_process_needs_remember():
    lot = row_to_lot(_row(LISTING, "785860"))
    key = (lot.asset_id, lot.account_id, lot.auction_id)
    a, s = _adapter({lot_url(lot.native_id): LOT_NO_BID})
    assert a.refetch([key]) == {} and s.urls == []
    a.remember([lot])
    assert lot_key(*key) in a.refetch([key])


def test_gallery_comes_from_the_lot_page():
    lot = row_to_lot(parse_lot_page(LOT))
    a, _ = _adapter({lot_url(lot.native_id): LOT})
    assert a.fetch_gallery(lot.asset_id, lot.account_id) == []
    a.remember([lot])
    assert len(a.fetch_gallery(lot.asset_id, lot.account_id)) == 4


# ── stress-test fixes (2026-12-30): what the stress file does not hold ────────

def test_digits_that_are_not_ascii_are_garbled():
    with pytest.raises(ValueError):
        parse_money("$１２.００", what="x", lot_id=1)
    with pytest.raises(ValueError):
        parse_site_time("３０-December-2026 @ 4:45 p.m.")


class _RedirectSession:
    def __init__(self, code):
        self.code, self.urls = code, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True):
        self.urls.append(url)
        r = _Resp("", self.code)
        r.headers = {"Location": "https://evil.test/mn-eng.cfm?x=1"}
        return r


def test_a_redirect_or_a_401_is_a_refusal_and_is_never_followed():
    for code in (301, 302, 307, 401):
        s = _RedirectSession(code)
        with pytest.raises(RuntimeError, match=str(code)):
            list(GcSurplusAdapter(session=s, delay_s=0).discover(max_pages=3))
        assert len(s.urls) == 1


def test_a_cut_off_lot_page_is_refused_and_real_pages_are_never_a_block():
    with pytest.raises(ValueError, match="cut off"):
        gc.parse_lot_page(LOT[:-200])
    for page in (LISTING, LISTING_2, BUY_NOW, CLOSED_BID_EMPTY, SOLD, LOT, LOT_NO_BID, LOT_CLOSED, LOT_ERROR):
        assert gc._OWN_MARKUP_RE.search(page) and gc.refusal_page(page) is None


def test_a_row_we_cannot_read_and_an_image_on_another_host():
    with pytest.raises(ValueError, match="readable"):         # one row lost its lot link
        parse_listing(LISTING.replace("lcn=783749", "lot=783749"))
    src = re.search(r'<img[^>]*\bsrc="(/[^"]+)"', gc._ROW_RE.findall(LISTING)[0]).group(1)
    rows = parse_listing(LISTING.replace(f'src="{src}"', 'src="//evil.test/x.jpg"', 1))["rows"]
    assert rows[0]["image"] == "" and all("evil.test" not in r["image"] for r in rows)


def test_a_list_of_buy_now_rows_only_is_an_empty_answer_not_a_changed_site():
    a, _ = _adapter({listing_url(): BUY_NOW})
    assert list(a.discover(max_pages=1)) == [] and (a.read, a.skipped) == (0, 0)
