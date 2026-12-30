"""Stress tests for the four recorder sources newly on the public feed
(HiBid, Wisconsin Surplus, MNBid, iBid Illinois): automation/web/deals_sources.py
and automation/web/deal_lot_urls.py.

A test marked `# BUG:` FAILS on purpose: it shows a defect. Every other test guards a
property that holds. Random tests are seeded. No database, no network.
"""
import copy
import importlib
import json
import logging
import random
import re
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from automation import platform_email
from automation.web import deal_lot_urls, deals_sources as ds, public_deals as pd
from recorder.sources import hibid, ibid_il, maxanet, mnbid
from recorder.sources.wisconsin_surplus import WisconsinSurplusSource

FIXTURES = Path(__file__).resolve().parents[1] / "recorder" / "fixtures"
NOW = datetime.now(timezone.utc)
NO_PICKS = pd.OperatorPicks()
DIGIT_SOURCES = ("hibid", "mnbid", "ibid_il")
WI_ID = "Td3S/RakzGOM8R8WS+oT3w==|PVqjzd9/IdqBuTSuGRD4dQ=="


def _hibid_lot(name="lot_active.json") -> dict:
    return json.loads((FIXTURES / "hibid" / name).read_text())["data"]["lot"]["lot"]


def _hibid(lot=None):
    return hibid._to_observation(lot or _hibid_lot(), now=NOW)


def _wisconsin():
    items, _pages, _total = maxanet.parse_search((FIXTURES / "maxanet/search_current_chairs.html").read_text())
    return WisconsinSurplusSource()._observation_from_card(items[0], status="active")


def _mnbid():
    body = json.loads((FIXTURES / "mnbid/single_16477.json").read_text())
    return mnbid._to_observation(body["data"]["responseData"]["records"][0], 3)


def _ibid_il():
    return ibid_il._to_observation(ibid_il.parse_item((FIXTURES / "ibid_il/item_active_418064.html").read_text()))


OBS = {"hibid": _hibid, "wisconsin_surplus": _wisconsin, "mnbid": _mnbid, "ibid_il": _ibid_il}


def _row(obs, **kw) -> dict:
    fields = ds.extract(obs.source, obs.raw)
    assert fields is not None, obs.source
    return {"source": obs.source, "source_lot_id": obs.source_lot_id, "current_bid": obs.current_bid,
            "bid_count": obs.bid_count, "end_date": obs.end_date or NOW + timedelta(days=2),
            "first_seen": NOW, **fields, **kw}


def _rec(source: str, **kw) -> dict | None:
    return ds.normalise(_row(OBS[source](), **kw), "open", NO_PICKS)


@pytest.fixture(autouse=True)
def _no_geo(monkeypatch):
    """City pins are not under test here; keep the geo table (and any first-use load) out."""
    monkeypatch.setattr(ds, "city_point", lambda city, state: None)


# ── B1: safe_photo_url is a security boundary ───────────────────────────────

BUCKET = "https://s3.amazonaws.com/prod.maxanet.auction/"
PHOTO_REJECT = [
    "https://s3.amazonaws.com@evil.test/prod.maxanet.auction/x.jpg",          # userinfo
    "https://s3.amazonaws.com.evil.test/prod.maxanet.auction/x.jpg",          # host suffix
    "https://evil.test/https://s3.amazonaws.com/prod.maxanet.auction/x.jpg",
    BUCKET + "../evil-bucket/x.jpg", BUCKET + "%2e%2e/evil/x.jpg", BUCKET + ".%2E/evil/x.jpg",
    BUCKET + "a/%2E%2E/%2E%2E/evil/x.jpg", BUCKET + "x.jpg?a=..", BUCKET + "a\\..\\b.jpg",
    "https://S3.AMAZONAWS.COM/prod.maxanet.auction/x.jpg",                   # not the exact prefix
    "https://s3.amazonaws.com:443/prod.maxanet.auction/x.jpg",                # port
    "https://s3.amazonaws.com/prod.maxanet.auction-evil/x.jpg",               # a longer bucket name
    "https://s3.amazonaws.com/prod.maxanet.auctionevil/x.jpg",
    "https://s3.amazonaws.com/prod.maxanet.auction",                          # no trailing slash
    "https://s3.amazonaws.com//prod.maxanet.auction/x.jpg",
    "https://s3.amazonaws.com/./prod.maxanet.auction/x.jpg",
    "https://s3.amazonaws.com/evil/?u=https://s3.amazonaws.com/prod.maxanet.auction/x.jpg",
    "https://s3.amazonaws.com/evil/x.jpg#https://s3.amazonaws.com/prod.maxanet.auction/",
    BUCKET + "x.jpg#https://evil.test/", "http://s3.amazonaws.com/prod.maxanet.auction/x.jpg",
    "//s3.amazonaws.com/prod.maxanet.auction/x.jpg", BUCKET + "x y.jpg", BUCKET + "x\ny.jpg",
    BUCKET + "x\ty.jpg", BUCKET + "x\x00.jpg", "https://s3.amazonaws.com/ibidimages.incircuit.com.evil/x.jpg",
    "https://evilhibid.com/x.jpg", "https://hibid.com.evil.test/x.jpg", "https://hibid.com@evil.test/x.jpg",
    "https://evil.test/cdn.hibid.com/x.jpg", "https://cdn.hibid.com./x.jpg", "https://cdn.hibid.com:8443/x.jpg",
    "https://minnbidapi-prod.ecommerce.auction.evil.test/x.jpg", "https://ecommerce.auction/x.jpg",
    "https://evil.ecommerce.auction/x.jpg", "https://x.r2.dev/a.jpg", "https://a.supabase.co/x.jpg",
    "https://black-whole.com/api/deal-photos/k", "javascript:alert(1)", "data:image/png;base64,AAAA",
    "https://hibid.com/" + "a" * 5_000_000, "https://ｈｉｂｉｄ.com/x.jpg", "https://hibid。com/x.jpg",
    5, 5.5, None, True, ["https://cdn.hibid.com/x.jpg"], b"https://cdn.hibid.com/x.jpg", {"u": 1}, "",
]


@pytest.mark.parametrize("value", PHOTO_REJECT, ids=lambda v: repr(v)[:60])
def test_photo_link_outside_the_source_bucket_is_refused(value):
    assert ds.safe_photo_url(value) is None


@pytest.mark.parametrize("value", [
    BUCKET + "Wis571/Inventory16387453.jpg", "https://s3.amazonaws.com/ibidimages.incircuit.com/a/b.jpg",
    "https://cdn.hibid.com/img.axd?id=8441697066&wid=&rwl=false&p=&ext=&w=0&h=0&t=&lp=&c=true",
    "https://minnbidapi-prod.ecommerce.auction/uploads/product/file_upload-1.jpg",
])
def test_photo_link_on_the_source_bucket_passes(value):
    assert ds.safe_photo_url(value) == value


def test_photo_fuzz_only_allowed_hosts_and_buckets_pass():
    rng = random.Random(3)
    seeds = [BUCKET + "Wis571/Inv1.jpg", "https://s3.amazonaws.com/ibidimages.incircuit.com/a/b.jpg",
             "https://cdn.hibid.com/img.axd?id=1&w=0", "https://minnbidapi-prod.ecommerce.auction/uploads/x.jpg"]
    frag = ["@", "evil.test", "/", "//", "/./", "/../", "..", "%2e%2e", "%2E", "%2f", "%5c", "\\", ":443", ":",
            "#", "?", "https://", "http://", "s3.amazonaws.com", "prod.maxanet.auction", "-evil", ".evil.test",
            "\t", "\n", " ", "\x00", "。", "S3.AMAZONAWS.COM", ";", "&", "=", "~", "r2.dev", "x.supabase.co"]
    accepted = 0
    for _ in range(40_000):
        s = rng.choice(seeds)
        for _ in range(rng.randrange(1, 4)):
            i = rng.randrange(len(s) + 1)
            s = s[:i] + rng.choice(frag) + s[i + (rng.randrange(0, 6) if rng.random() < 0.5 else 0):]
        out = ds.safe_photo_url(s)
        if out is None:
            continue
        accepted += 1
        u = urlsplit(out)
        host = u.hostname or ""
        on_host = any(host == h or host.endswith("." + h) for h in ds.PHOTO_HOSTS)
        in_bucket = host == "s3.amazonaws.com" and out.startswith(ds.PHOTO_PREFIXES) and ".." not in out
        assert u.scheme == "https" and not u.username and u.port is None and (on_host or in_bucket), (s, out)
        assert not any(host == h or host.endswith("." + h) for h in ds.PHOTO_HOSTS_NEVER), out
    assert accepted > 1_000          # the fuzz does reach the accept path


# ── B2: the link builders take only the expected token ──────────────────────

BAD_IDS = ["", " ", "12/3", "12?x=1", "12#a", "..", "../1", "-123", "+123", "1.5", "1e3", "0x1f", " 123", "123 ",
           "1" * 13, "1" * 5_000, "12\n3", "\n123", "123\r", "123\x00", "abc", "1;2", "1&id=2", "1%0a"]


@pytest.mark.parametrize("source", DIGIT_SOURCES)
@pytest.mark.parametrize("lot_id", BAD_IDS, ids=lambda v: repr(v)[:20])
def test_digit_link_builder_refuses_a_hostile_id(source, lot_id):
    assert ds.SOURCES[source].url(lot_id, {}) is None


@pytest.mark.parametrize("source", DIGIT_SOURCES)
@pytest.mark.parametrize("lot_id", ["１２３", "١٢٣", "१२३", "12３"], ids=["fullwidth", "arabic", "devanagari", "mixed"])
def test_digit_link_builder_refuses_unicode_digits(source, lot_id):
    # BUG: _DIGITS_RX is r"^\d{1,12}$" on a str, and \d matches every Unicode decimal digit, so
    # a non-ASCII id becomes a link ("https://hibid.com/lot/１２３"). Same class as the
    # str.isdigit trap in normalize_phone. Needs [0-9] (or re.ASCII).
    assert ds.SOURCES[source].url(lot_id, {}) is None


@pytest.mark.parametrize("source", DIGIT_SOURCES)
def test_digit_link_builder_refuses_a_trailing_newline(source):
    # BUG: "$" also matches just before a final "\n", so "123\n" passes _DIGITS_RX and the
    # newline lands in the href. Needs \Z or fullmatch.
    assert ds.SOURCES[source].url("123\n", {}) is None


@pytest.mark.parametrize("lot_id", ["a|b", "|", "ab==|", "|cd==", "ab==|cd==|ef==", "ab==|c d==", "ab==|../x",
                                    "ab==|cd==?x=1", "ab==|cd==#f", "ab==|cd===", "ab\n==|cd==", "ab==",
                                    "A" * 90 + "|cd==", "ab==|" + "B" * 5_000])
def test_wisconsin_link_builder_refuses_a_hostile_id(lot_id):
    assert ds.SOURCES["wisconsin_surplus"].url(lot_id, {}) is None


@pytest.mark.parametrize("lot_id", ["ab==|cd==\n", "ab==\n|cd=="])
def test_wisconsin_link_builder_refuses_a_trailing_newline(lot_id):
    # BUG: same "$" hole in _B64_RX: a token that ends in "\n" passes and the link carries %0A.
    assert ds.SOURCES["wisconsin_surplus"].url(lot_id, {}) is None


def test_wisconsin_link_is_fully_percent_encoded():
    url = ds.SOURCES["wisconsin_surplus"].url("a+b/c=|d+e/f==", {})
    assert url and re.fullmatch(r"https://bid\.wisconsinsurplus\.com/Public/Auction/AuctionItemDetail\?[A-Za-z0-9=&%]+", url)
    assert "AuctionItemId=d%2Be%2Ff%3D%3D&AuctionId=a%2Bb%2Fc%3D" in url


# ── B3: public policy — what leaves a row ───────────────────────────────────

SECRETS = {
    "bidder_name": "SECRET-BIDDER Jane Roe", "high_bidder": "SECRET-BIDDER-2", "seller_email": "secret-seller@example.test",
    "coEmail": "secret-co@example.test", "coPhone": "555-010-9999", "seller_contact": "SECRET-CONTACT",
    "archived_hero_url": "https://x.r2.dev/SECRET-ARCHIVE.jpg", "gallery_urls": ["https://x.r2.dev/SECRET-G.jpg"],
    "street_address": "SECRET-STREET 1 Main St", "lat": 12.3456, "lng": -65.4321, "url": "https://evil.test/SECRET-URL",
    "description": "<script>SECRET-DESC</script>", "bidCloseDateTime": "2099-01-01T00:00:00",
    "verdict": "SECRET-VERDICT", "home_distance": 9999,
}


@pytest.mark.parametrize("source", list(OBS))
def test_only_allow_listed_keys_leave_a_stuffed_raw_row(source):
    obs = OBS[source]()
    raw = {**copy.deepcopy(obs.raw), **SECRETS}
    for nested in ("hibid", "maxanet", "mnbid", "ibid_il"):
        if isinstance(raw.get(nested), dict):
            raw[nested] = {**raw[nested], **SECRETS}
    fields = ds.extract(source, raw)
    assert set(fields) == set(ds._FIELDS)
    row = {"source": source, "source_lot_id": obs.source_lot_id, "current_bid": obs.current_bid,
           "bid_count": obs.bid_count, "end_date": NOW + timedelta(days=1), "first_seen": NOW, **fields,
           **{k: v for k, v in SECRETS.items() if k != "url"}}          # even if the SQL row carried them
    rec = ds.normalise(row, "open", NO_PICKS)
    assert rec is not None and set(rec) == set(ds.ROW_KEYS)
    out = pd.enrich_snapshot(dict(rec))
    assert set(out) - set(ds.ROW_KEYS) == {"quantity", "quantity_source", "unit_bid", "landed_cost", "unit_landed"}
    blob = json.dumps(out, default=str)
    assert "SECRET" not in blob and "secret-" not in blob and "555-010" not in blob and "r2.dev" not in blob
    assert "2099" not in blob and "12.3456" not in blob and "evil.test" not in blob


def test_script_in_a_title_stays_text_and_templates_autoescape():
    rec = _rec("hibid", title='<script>alert(1)</script> Chairs <img src=x onerror=alert(2)> "q"')
    assert rec["title"].startswith("<script>")       # stored as typed: escaping is the renderer's job
    env = importlib.import_module("automation.web.app").templates.env
    auto = env.autoescape("deal_lot.html") if callable(env.autoescape) else env.autoescape
    assert auto is True
    html = env.from_string("{% autoescape true %}<h1>{{ t }}</h1>{% endautoescape %}").render(t=rec["title"])
    assert "<script>" not in html and "&lt;script&gt;" in html
    _subject, _text, body = platform_email._build({"keyword": "chairs"}, [rec], "https://x.test/u")
    assert "<script>" not in body and "onerror=alert(2)>" not in body
    js = (Path(ds.__file__).parent / "static/deals/views.js").read_text()
    assert "esc(row.title" in js and "${row.title" not in js


@pytest.mark.parametrize("title", ["Chairs call (555)123-4567", "Chairs call 5551234567"])
def test_phone_number_in_a_title_is_removed(title):
    # BUG: (also on main, but HiBid titles are typed by auctioneers) _PHONE_RX needs a separator
    # after the area code and between the groups, so "(555)123-4567" and "5551234567" stay in
    # the public title. Seller contact must never reach /deals.
    rec = _rec("hibid", title=title)
    assert not re.search(r"\d{3}\D{0,2}\d{3}\D?\d{4}", rec["title"]), rec["title"]


def test_email_and_dashed_phone_in_a_title_are_removed():
    rec = _rec("hibid", title="Chairs - ask bob.smith+x@seller.example.com or 555-123-4567 / +1 555.123.4567 / 555 123 4567")
    assert "@" not in rec["title"] and "4567" not in rec["title"]


# ── B4: money — a "$" is USD or nothing ─────────────────────────────────────

@pytest.mark.parametrize("source", list(OBS))
@pytest.mark.parametrize("currency", ["CAD", "usd", "Usd", "US$", "$", "EUR", "USD ", " USD", "MXN", 840, ["USD"]])
def test_a_row_that_is_not_exactly_usd_never_leaves(source, currency):
    assert _rec(source, currency=currency) is None


@pytest.mark.parametrize("source", list(OBS))
def test_a_row_marked_usd_leaves_with_usd(source):
    rec = _rec(source, currency="USD")
    assert rec["currency_code"] == "USD"


def test_hibid_recorder_does_not_invent_usd_when_hibid_sends_no_currency():
    # BUG: recorder/sources/hibid.py writes `currencyAbbreviation or "USD"`, so a lot whose auction
    # carries no currency is stored as USD and the web layer (which also reads missing as USD) shows
    # its bid with a "$". HiBid lists Canadian auctions; only the search's countryName filter keeps
    # them out. "USD exactly" needs the recorder to store None and the web layer to drop None for
    # a source that declares a currency key.
    lot = _hibid_lot()
    lot["auction"]["currencyAbbreviation"] = None
    obs = _hibid(lot)
    rec = ds.normalise(_row(obs), "open", NO_PICKS)
    assert obs.raw["currency"] != "USD" and rec is None


# ── B5: time — HiBid's own naive datetimes never reach a public row ──────────

def test_hibid_close_time_is_the_recorder_end_date_only():
    lot = _hibid_lot()
    base = ds.normalise(_row(_hibid(lot)), "open", NO_PICKS)
    for k in ("bidCloseDateTime", "eventDateEnd", "bidOpenDateTime", "eventDateBegin"):
        lot["auction"][k] = "2099-12-31T23:59:59"
    lot["endDateTime"] = lot["closeTime"] = "2099-12-31T23:59:59"
    obs = _hibid(lot)
    again = ds.normalise(_row(obs), "open", NO_PICKS)
    assert again["end_utc"] == base["end_utc"] == obs.end_date and again["end_utc"].tzinfo is not None
    fields = ds.extract("hibid", obs.raw)
    assert "2099" not in json.dumps(fields, default=str)
    assert not any("date" in k.lower() or "time" in k.lower() for spec in (ds.SOURCES["hibid"],)
                   for f in ds._FIELDS for k in getattr(spec, f))


def test_row_without_a_close_time_is_never_live_and_never_breaks_a_sort():
    rec = ds.normalise({**_row(_hibid()), "end_date": None}, "open", NO_PICKS)
    assert rec is not None and rec["end_utc"] is None
    live = ds.normalise(_row(_hibid()), "open", NO_PICKS)
    ds.clear_cache()
    try:
        ds._store("open", {"public": [rec, live], "seating": []})
        ds._store("closed", {"public": [], "seating": []})
        assert [r["end_utc"] for r in ds.lots("active", now=NOW)] == [live["end_utc"]]     # dropped from "open"
        assert ds.find("hibid", rec["source_lot_id"], now=NOW)["end_utc"] == live["end_utc"]
    finally:
        ds.clear_cache()
    assert ds.apply_filters([rec, live], ending_within=10_000, now=NOW) == [live]
    assert pd._merge_sorted([rec, live], "end_utc", "asc") == [live, rec]                # NULLS LAST
    assert pd._merge_sorted([rec, live], "end_utc", "desc") == [live, rec]
    assert "end_date > now()" in ds._PICK["open"] and "end_date > now() -" in ds._PICK["closed"]


def test_closed_hibid_lot_has_no_end_date__so_it_is_in_neither_feed():
    """Documents a gap (not a failure of this branch's own rule): HiBid's recorder stores
    end_date=None once a lot closes, and both `_PICK` clauses need `end_date > ...`, so a
    closed HiBid lot is on neither the open nor the closed feed and its lot page leaves
    the snapshot memo at close."""
    obs = hibid._to_observation(_hibid_lot("lot_closed.json"), now=NOW)
    assert obs.status == "closed" and obs.end_date is None


# ── B6: scale — ROW_CAP and the in-process cost ─────────────────────────────

class _Snapshots:
    """`db.connect()` stand-in that applies the SAME steps as deals_sources._SQL to a list
    of latest snapshots: the USA/USD rule -> pick (status + end_date, ordered) -> LIMIT
    ROW_CAP. Other statements (the operator-pick reads) answer no rows."""

    def __init__(self, latest: list[dict]):
        self.latest, self.picked = latest, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        rows: list[dict] = []
        if "listing_snapshots" in sql:
            cap = params[-1]
            kept = [r for r in self.latest if (r.get("country") or "USA") == "USA" and (r.get("currency") or "USD") == "USD"]
            live = sorted((r for r in kept if r["end_date"] and r["end_date"] > NOW), key=lambda r: r["end_date"])
            rows = live[:cap]
            self.picked = len(rows)
        return type("Cur", (), {"fetchall": lambda _self: rows})()


def _snap(source, n, hours, **kw):
    lot_id = f"{n}/7" if source == "allsurplus" else str(1_000_000 + n)
    return {"source": source, "source_lot_id": lot_id, "current_bid": 5.0, "bid_count": 1,
            "end_date": NOW + timedelta(hours=hours, seconds=n), "first_seen": NOW,
            "title": f"Lot of {n % 90 + 2} stacking chairs #{n}", "category": "Furniture", "category_code": None,
            "city": "Madison", "state": "WI", "country": None, "currency": "USD", "ref_a": None, "ref_b": None,
            "photo": "https://cdn.hibid.com/img.axd?id=1", **kw}


def _feed(gsa: int):
    """Open lots: HiBid closes soonest, then 800 foreign AllSurplus, then `gsa` GSA lots."""
    hib = [_snap("hibid", i, 1) for i in range(2_500)]
    eur = [_snap("allsurplus", i, 30, country="DEU", currency="EUR") for i in range(800)]
    return hib + eur + [_snap("gsa", i, 200, ref_a=f"https://www.gsaauctions.gov/auctions/preview/{i}") for i in range(gsa)]


def test_foreign_rows_take_no_cap_slot(monkeypatch, caplog):
    # Was a BUG pair: the cap ran BEFORE the USA/USD rule, so 800 EUR lots took cap slots and cut
    # a GSA lot, and the fill warning (which counted the rows left AFTER the rule) could not fire.
    conn = _Snapshots(_feed(701))                                    # 4,001 lots, 3,201 of them USD
    monkeypatch.setattr(ds.db, "connect", lambda: conn)
    with caplog.at_level(logging.WARNING, logger=ds.log.name):
        rows, _picks = ds._read("open")
    by = {s: sum(r["source"] == s for r in rows) for s in ("hibid", "allsurplus", "gsa")}
    assert by == {"hibid": 2_500, "allsurplus": 0, "gsa": 701} and conn.picked == 3_201
    assert "ROW_CAP" not in caplog.text                               # nothing was cut: nothing to report


def test_a_filled_cap_is_logged_even_when_foreign_rows_are_filtered_after_it(monkeypatch, caplog):
    # (name kept from the stress run.) 4,001 USD lots + 800 foreign: the cap fills, the latest
    # to close loses a lot, and the log says so.
    conn = _Snapshots(_feed(1_501))
    monkeypatch.setattr(ds.db, "connect", lambda: conn)
    with caplog.at_level(logging.WARNING, logger=ds.log.name):
        rows, _picks = ds._read("open")
    by = {s: sum(r["source"] == s for r in rows) for s in ("hibid", "allsurplus", "gsa")}
    assert conn.picked == ds.ROW_CAP == 4000 and by == {"hibid": 2_500, "allsurplus": 0, "gsa": 1_500}
    assert "ROW_CAP" in caplog.text


def test_control_a_filled_cap_of_only_usd_rows_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(ds.db, "connect", lambda: _Snapshots([_snap("hibid", i, 1) for i in range(4_001)]))
    with caplog.at_level(logging.WARNING, logger=ds.log.name):
        ds._read("open")
    assert "ROW_CAP" in caplog.text


def test_4000_rows_build_filter_sort_stays_cheap():
    rows = [_snap(("hibid", "mnbid", "ibid_il", "gsa")[i % 4], i, 1 + i % 300) for i in range(4_000)]
    tracemalloc.start()
    t = time.perf_counter()
    built = {"public": ds.build(rows, "open", NO_PICKS), "seating": ds.build(rows, "open", NO_PICKS, seating=True)}
    build_ms = (time.perf_counter() - t) * 1000
    ds.clear_cache()
    try:
        ds._store("open", built)
        t = time.perf_counter()
        for q in (None, "chairs", "blue padded stack banquet chairs church folding lot"):
            items = ds.apply_filters(ds.lots("active", now=NOW), q=q, now=NOW)
            pd._merge_sorted([pd.enrich_snapshot(r) for r in items], "end_utc", "asc")
        req_ms = (time.perf_counter() - t) * 1000 / 3
    finally:
        ds.clear_cache()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"\n4000 rows: build {build_ms:.0f} ms, one request {req_ms:.0f} ms, peak {peak / 1e6:.1f} MB")
    assert len(built["public"]) == 4_000
    assert build_ms < 5_000 and req_ms < 1_000 and peak < 150e6        # tracemalloc slows it ~3x


# ── B7: lot-page URLs ───────────────────────────────────────────────────────

@pytest.mark.parametrize("source", DIGIT_SOURCES)
def test_lot_page_url_round_trips(source):
    rec = _rec(source)
    path = rec["viewer_url"]
    assert path and re.fullmatch(r"/deals/lot/[a-z0-9-]+-[a-z]{2}-[a-z]+-[0-9]+", path)
    assert deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (source, rec["source_lot_id"])


def test_lot_page_url_fuzz_round_trips_or_is_refused():
    rng = random.Random(11)
    alphabet = list("0123456789abcXYZ/-_:.~|+=?#%& \t\\'\"<>") + ["１", "٣", "..", "é", "\x00", "\u202e"]
    for _ in range(30_000):
        source = rng.choice(DIGIT_SOURCES + ("wisconsin_surplus",))
        key = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 14)))
        title = "".join(rng.choice(alphabet + list("-- chairs")) for _ in range(rng.randrange(0, 30)))
        path = deal_lot_urls.build(source, key, title=title, state=rng.choice(("WI", "il", "x", None, "W I")))
        if path is None:
            continue
        assert source != "wisconsin_surplus"
        assert re.fullmatch(r"/deals/lot/[A-Za-z0-9._:~-]+", path), (key, path)
        assert deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (source, key), (key, path)


@pytest.mark.parametrize("key", ["123\n", "12-3\n"])
def test_lot_page_url_refuses_a_key_with_a_trailing_newline(key):
    # BUG: deal_lot_urls._KEY_RX / _ENC_RX end in "$", so a key that ends in "\n" is encoded into
    # the path ("/deals/lot/t-us-hibid-123\n") and parse() accepts it back. Needs \Z / fullmatch.
    assert deal_lot_urls.build("hibid", key, title="t", state="IN") is None
    assert deal_lot_urls.parse("t-in-hibid-123\n") is None


@pytest.mark.parametrize("tail", ["", "-", "--", "x", "hibid", "-hibid-", "x-hibid-", "x-hibid-1/2", "x-hibid-1%0a",
                                  "x-wisconsin_surplus-ab", "x-wisconsinsurplus-ab", "x-us-hibid-" + "9" * 81,
                                  "x-us-hibid-１２３", "a" * 100_000, "x-us-hibid-..", "\x00-hibid-1"])
def test_hostile_lot_page_tail_parses_to_nothing_or_a_clean_key(tail):
    out = deal_lot_urls.parse(tail)
    assert out is None or (out[0] in deal_lot_urls.TOKENS and re.fullmatch(r"[A-Za-z0-9/_:-]{1,80}", out[1]))


def test_wisconsin_row_has_no_lot_page_and_breaks_nothing_downstream():
    rec = _rec("wisconsin_surplus")
    assert rec["source_lot_id"] == WI_ID and rec["viewer_url"] is None
    assert deal_lot_urls.for_row(rec) is None and deal_lot_urls.build("wisconsin_surplus", WI_ID) is None
    assert deal_lot_urls.parse(f"lot-of-chairs-wi-wisconsinsurplus-{WI_ID}") is None      # the route answers 404
    assert rec["url"].startswith("https://bid.wisconsinsurplus.com/Public/Auction/AuctionItemDetail?")
    in_sitemap = [r for r in (rec,) if r.get("viewer_url")]                              # deal_sitemap.collect's guard
    assert in_sitemap == []
    _subject, text, body = platform_email._build({"keyword": "chairs"}, [rec], "https://x.test/u")
    assert rec["url"] in text and "bid.wisconsinsurplus.com" in body
    pin = {k: rec.get(k) for k in ("source_lot_id", "title", "url", "viewer_url", "photo_url")}
    assert json.dumps(pin)


def test_wisconsin_multi_location_auction_lots_reach_the_public_feed():
    # BUG: on 2026-12-30 all 36 live Wisconsin Surplus lots in production sit under the header
    # "#27-020 - UW System/Wisconsin Technical College - Multi-Location Auction". maxanet._city_state
    # finds no "City, ST" tail, so city and state are both None and normalise() drops every one:
    # the source is "published" and shows 0 lots. MNBid has state_const="MN"; this spec has none.
    header = "#27-020 - UW System/Wisconsin Technical College - Multi-Location Auction"
    assert maxanet._city_state(header) == (None, None)
    rec = _rec("wisconsin_surplus", city=None, state=None, title="Stackable Eggshell Sled Chairs - Lot of 15")
    assert rec is not None and rec["state"] == "WI"


def test_the_wisconsin_state_default_never_replaces_a_parsed_state_and_invents_no_city():
    rec = _rec("wisconsin_surplus", city=None, state=None)
    assert rec["state"] == "WI" and rec["city"] is None                 # a default state, never a city
    assert _rec("wisconsin_surplus", city="Duluth", state="MN")["state"] == "MN"       # a parsed state wins
    assert _rec("wisconsin_surplus", city=None, state="ZZZ") is None    # a state that is there but unusable is not "no state"
    assert _rec("hibid", city=None, state=None) is None                 # no default on a multi-state source


@pytest.mark.parametrize("title", [
    "Chairs call (555)123-4567", "Chairs call 5551234567", "Chairs - call: 1 5551234567", "Chairs (555) 123-4567",
    "Chairs (555)1234567", "Chairs phone 5551234567.", "Text 555.123.4567 for chairs", "Chairs +1 (555)123-4567",
])
def test_phone_shapes_are_removed_from_a_title(title):
    rec = _rec("hibid", title=title)
    assert not re.search(r"\d{3}\D{0,2}\d{3}\D?\d{4}", rec["title"]) and "Chairs" in rec["title"].title(), rec["title"]


@pytest.mark.parametrize("title", [
    "Lot 4147908 stack chairs", "Model 5551234567X chair", "#26-1410 - Chairs", "1,250 chairs", "Chairs Phoenix AZ 85001-1234",
    "2019-2023 Ford F-150 seats", "Asset 5551234567 chairs", "Lot of 5551234567", "Chairs 36x55 (20)", "Chairs SN 1234567890",
    "Call box 12 chairs", "Chairs item 555 1234", "Text book lot 1234567",
])
def test_numbers_that_are_not_phones_stay_in_a_title(title):
    assert _rec("hibid", title=title)["title"] == title


@pytest.mark.parametrize("lot_id", ["１２３/４５", "123\n/45", "123/45\n"])
def test_maestro_link_builder_refuses_unicode_digits_and_newlines(lot_id):
    assert ds.SOURCES["allsurplus"].url(lot_id, {}) is None
    assert ds.SOURCES["allsurplus"].url("123/45/6", {}) == "https://www.allsurplus.com/en/asset/123/45"


def test_ref_and_uuid_link_builders_refuse_a_trailing_newline():
    assert ds.SOURCES["purple_wave"].url("x", {"ref_a": "260115\n", "ref_b": "AB1234"}) is None
    assert ds.SOURCES["purple_wave"].url("x", {"ref_a": "260115", "ref_b": "AB1234\n"}) is None
    assert ds.SOURCES["mibid"].url("0f8fad5b-d9cb-469f-a165-70867728950e\n", {}) is None
    assert ds.SOURCES["gsa"].url("x", {"ref_a": "https://www.gsaauctions.gov/auctions/preview/1\n"}) is None


def test_maestro_photo_link_refuses_a_unicode_account_id():
    assert ds.photo_url("allsurplus", "123/４５", "a.jpg") is None
    assert ds.photo_url("allsurplus", "123/45", "a.jpg") == ds.MAESTRO_PHOTO_BASE + "45/a.jpg"
