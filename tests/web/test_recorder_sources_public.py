"""Recorder sources that reach the public feed through `deals_sources.SOURCES`:
HiBid, Wisconsin Surplus (Maxanet), MNBid and iBid Illinois.

Each case runs the REAL recorder fixture through the adapter's own observation
builder, then through `deals_sources.extract` + `normalise` (the pure twin of the
SQL). DB-free. What must hold per source: the title, the place, the source's own
link (built from validated ids only), the source's own photo link, a USD price,
and the close time the recorder stored.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation.web import deal_lot_urls, lot_pages, platform_api
from automation.web import deals_sources as ds
from automation.web import public_deals as pd
from deals.fees import SITE_BUYER_PREMIUM
from recorder.sources import hibid, ibid_il, maxanet, mnbid
from recorder.sources.wisconsin_surplus import WisconsinSurplusSource

FIXTURES = Path(__file__).resolve().parents[1] / "recorder" / "fixtures"
NOW = datetime.now(timezone.utc)
NO_PICKS = pd.OperatorPicks()
NEW = ("hibid", "wisconsin_surplus", "mnbid", "ibid_il")


def _hibid():
    lot = json.loads((FIXTURES / "hibid/lot_active.json").read_text())["data"]["lot"]["lot"]
    return hibid._to_observation(lot, now=NOW)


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
    """What the SQL hands `normalise` for one recorded observation."""
    fields = ds.extract(obs.source, obs.raw)
    assert fields is not None, obs.source
    return {"source": obs.source, "source_lot_id": obs.source_lot_id, "current_bid": obs.current_bid,
            "bid_count": obs.bid_count, "end_date": obs.end_date, "first_seen": NOW, **fields, **kw}


def _rec(source: str, **kw) -> dict | None:
    return ds.normalise(_row(OBS[source](), **kw), "open", NO_PICKS)


# ── one real fixture per source ─────────────────────────────────────────────

WI_ID = "Td3S/RakzGOM8R8WS+oT3w==|PVqjzd9/IdqBuTSuGRD4dQ=="
EXPECTED = {
    "hibid": dict(
        name="HiBid", lot_id="325447181", title="Folding Table & Two Folding Chairs", city="Avilla", state="IN",
        category="Furniture - Chairs / Stools", bid=0.0, bids=0, url="https://hibid.com/lot/325447181",
        photo="https://cdn.hibid.com/img.axd?id=8441697066&wid=&rwl=false&p=&ext=&w=0&h=0&t=&lp=&c=true"
              "&wt=false&sz=MAX&checksum=xLkf0fHrQs7XKm2qYA6JEL2KrtvjGC4u"),
    "wisconsin_surplus": dict(
        name="Wisconsin Surplus", lot_id=WI_ID, title="Lot of 60 Metal Folding Chairs with Cart",
        city="Camp Douglas", state="WI", category=None, bid=165.0, bids=None,
        url=WisconsinSurplusSource().detail_url(WI_ID),
        photo="https://s3.amazonaws.com/prod.maxanet.auction/Wis571/Inventory16307929/"
              "19_29-6e35c9ae-2f84-4946-aa50-59fb62b792f1.jpg"),
    "mnbid": dict(
        name="MNBid", lot_id="16477", title="2022 CHRYSLER VOYAGER LX", city=None, state="MN",
        category=None, bid=295.0, bids=3, url="https://mnbid.mn.gov/productView/16477",
        photo="https://minnbidapi-prod.ecommerce.auction/uploads/product/file_upload-1791485205395_892755.jpeg"),
    "ibid_il": dict(
        name="iBid Illinois", lot_id="418064", title='Lot # 21095 - UNTESTED Lot of 7 VIZIO 40" Smart TV',
        city="Springfield", state="IL", category="Computer Equipment and Accessories", bid=202.5, bids=9,
        url="https://ibid.illinois.gov/item.php?id=418064",
        photo="https://s3.amazonaws.com/ibidimages.incircuit.com/uploaded/2026-09/418064/"
              "001processed18B3D075CA1E417392B0AC5998F89C97.jpg"),
}


@pytest.mark.parametrize("source", NEW)
def test_recorded_fixture_becomes_a_public_row(source):
    obs, want = OBS[source](), EXPECTED[source]
    assert obs.source == source and obs.source_lot_id == want["lot_id"]
    rec = _rec(source)
    assert rec is not None and tuple(rec) == ds.ROW_KEYS
    assert (rec["source"], rec["source_name"], rec["id"]) == (source, want["name"], f"{source}:{want['lot_id']}")
    assert (rec["title"], rec["city"], rec["state"]) == (want["title"], want["city"], want["state"])
    assert rec["native_category_name"] == want["category"] and rec["canonical_category"] is None
    assert rec["url"] == want["url"] and rec["url"].startswith("https://")
    assert rec["photo_url"] == want["photo"]
    assert (rec["current_bid"], rec["bid_count"], rec["currency_code"]) == (want["bid"], want["bids"], "USD")
    # the close time is the recorder's own `end_date` column, nothing re-read from `raw`
    assert obs.end_date is not None and rec["end_utc"] == obs.end_date
    assert source not in SITE_BUYER_PREMIUM                    # no premium number we were not given
    assert ds.SITES[source] == want["name"] == lot_pages.SOURCE_NAMES[source]


def test_hibid_close_time_is_the_recorder_clock_never_the_naive_field():
    obs = _hibid()
    lot = obs.raw["hibid"]
    assert lot["auction"]["bidCloseDateTime"] == "2026-10-25T18:00:00"        # naive, auctioneer-local
    want = NOW + timedelta(seconds=lot["lotState"]["timeLeftSeconds"])
    rec = _rec("hibid")
    assert abs(rec["end_utc"] - want) <= timedelta(minutes=1)
    assert rec["end_utc"] != datetime(2026, 10, 25, 18, tzinfo=timezone.utc)
    # a lot the recorder gave no clock (closed, webcast-only) has no close time here either
    assert _rec("hibid", end_date=None)["end_utc"] is None
    # and the spec names no datetime key at all
    assert not any("date" in k.lower() or "time" in k.lower()
                   for f in ds._FIELDS for k in getattr(ds.SOURCES["hibid"], f))


def test_sql_has_a_branch_per_new_source_and_never_selects_raw_whole():
    for source in NEW:
        assert f"WHEN '{source}' THEN s.raw->'title'" in ds._SQL, source
        assert f"WHEN '{source}' THEN s.raw->'image_url'" in ds._SQL, source
        assert f"WHEN '{source}' THEN s.raw->'currency'" in ds._SQL, source
    for nested in ("'hibid'->", "'maxanet'", "'mnbid'->", "'ibid'", "bidCloseDateTime", "eventAddress", "seller"):
        assert nested not in ds._SQL, nested
    assert "title" in ds.title_keys()


# ── "$" is USD or nothing ───────────────────────────────────────────────────

@pytest.mark.parametrize("source", NEW)
def test_a_lot_not_priced_in_usd_is_left_out(source):
    assert _rec(source, currency="CAD") is None
    assert _rec(source, currency="USD") is not None


# ── links: validated ids only ───────────────────────────────────────────────

@pytest.mark.parametrize("source,bad", [
    ("hibid", "325447181/../x"), ("hibid", "lot-1"), ("mnbid", "16477?x=1"), ("ibid_il", "418064&id=2"),
    ("wisconsin_surplus", "Td3S/RakzGOM8R8WS+oT3w=="),                     # one token only
    ("wisconsin_surplus", "Td3S/RakzGOM8R8WS+oT3w==|a&AuctionId=1"),       # not a base64 token
    ("wisconsin_surplus", "|PVqjzd9/IdqBuTSuGRD4dQ=="),
])
def test_an_id_that_does_not_validate_gets_no_link(source, bad):
    rec = _rec(source, source_lot_id=bad)
    assert rec is not None and rec["url"] is None


def test_the_link_is_built_from_the_id_not_copied_from_raw():
    # a stored `url` is never trusted: the spec does not read it
    for source in NEW:
        spec = ds.SOURCES[source]
        assert "url" not in spec.ref_a + spec.ref_b, source
    row = _row(_hibid())
    assert ds.normalise({**row, "ref_a": "https://evil.example/lot/1"}, "open", NO_PICKS)["url"] == EXPECTED["hibid"]["url"]


@pytest.mark.parametrize("source,token", [("hibid", "hibid"), ("mnbid", "mnbid"), ("ibid_il", "ibidil")])
def test_lot_page_path_round_trips(source, token):
    rec = _rec(source)
    path = rec["viewer_url"]
    assert path and f"-{token}-{rec['source_lot_id']}" in path
    assert deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (source, rec["source_lot_id"])


def test_wisconsin_surplus_has_no_lot_page_yet():
    # its lot id is two base64 tokens joined by "|": the lot-page URL codec cannot carry it,
    # so the card links to the source site and no page path is invented
    rec = _rec("wisconsin_surplus")
    assert rec["viewer_url"] is None and rec["url"]


# ── photos: the source's own link, a named host or a named bucket ───────────

def test_photo_hosts_cover_what_the_recorder_stores_and_nothing_wider():
    for source in NEW:
        assert ds.safe_photo_url(EXPECTED[source]["photo"]) == EXPECTED[source]["photo"], source
    for url in (
        "https://s3.amazonaws.com/some-other-bucket/a.jpg",                     # shared host, not their bucket
        "https://s3.amazonaws.com/prod.maxanet.auction/../some-other-bucket/a.jpg",
        "https://s3.amazonaws.com/ibidimages.incircuit.com.evil/a.jpg",
        "https://s3.amazonaws.com/ibidimages.incircuit.com/%2e%2e/some-other-bucket/a.jpg",
        "https://evil.s3.amazonaws.com/prod.maxanet.auction/a.jpg",
        "https://other-tenant.ecommerce.auction/uploads/a.jpg",                 # the vendor's other tenants
        "http://cdn.hibid.com/img.axd?id=1",
        "https://hibid.com.evil.example/a.jpg",
    ):
        assert ds.safe_photo_url(url) is None, url
    assert ds.safe_photo_url("https://macdiscount-images.s3.amazonaws.com/a.jpg")   # unchanged


# ── operator picks stay hidden ──────────────────────────────────────────────

@pytest.mark.parametrize("source", NEW)
def test_a_starred_lot_is_hidden_by_id_by_link_or_by_title(source):
    want = EXPECTED[source]
    for picks in (pd.OperatorPicks(ids={want["lot_id"]}),
                  pd.OperatorPicks(urls={pd._norm_url(want["url"])}),
                  pd.OperatorPicks(titles={pd._norm_title(want["title"])})):
        row = _row(OBS[source]())
        assert ds.normalise(row, "open", picks) is None
        assert ds.normalise(row, "open", NO_PICKS) is not None


# ── the site list ───────────────────────────────────────────────────────────

def test_site_list_is_live_only_by_the_recorder_rows():
    for key in NEW:
        assert key in platform_api.SITES and key not in platform_api.PLANNED_SITES
        assert platform_api.has_adapter(key) and platform_api.SITES[key][0] == ds.SITES[key]
        assert key not in platform_api.deal_site_keys()            # a recorder source, 24 h window
    assert "ibid_illinois" not in platform_api.PLANNED_SITES       # it is `ibid_il` now, and live
    rows = [{"source": "hibid", "lots": 321, "last_seen": NOW - timedelta(hours=2)},
            {"source": "mnbid", "lots": 14, "last_seen": NOW - timedelta(hours=30)},
            {"source": "propertyroom", "lots": 50, "last_seen": NOW}]
    by = {s["key"]: s for s in platform_api.sites(lambda: rows)}
    assert (by["hibid"]["status"], by["hibid"]["lots"]) == ("live", 321)
    assert (by["mnbid"]["status"], by["mnbid"]["lots"]) == ("paused", 14)          # not read for a day
    assert (by["ibid_il"]["status"], by["ibid_il"]["lots"]) == ("paused", 0)       # never observed
    assert by["wisconsin_surplus"]["last_seen"] is None
    # PropertyRoom records no city or state: still planned, never a count
    assert (by["propertyroom"]["status"], by["propertyroom"]["lots"]) == ("planned", None)
    assert "propertyroom" not in ds.SOURCES and "usgovbid" not in ds.SOURCES


# ── the row cap is never silent ─────────────────────────────────────────────

class _Conn:
    def __init__(self, n):
        self.n = n

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        rows = [] if "listing_snapshots" not in sql else [{"source": "hibid", "source_lot_id": str(i)} for i in range(self.n)]
        return type("Cur", (), {"fetchall": lambda _self: rows})()


def test_a_full_row_cap_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(ds, "ROW_CAP", 3)
    monkeypatch.setattr(ds.db, "connect", lambda: _Conn(3))
    with caplog.at_level(logging.WARNING, logger=ds.log.name):
        rows, _picks = ds._read("open")
    assert len(rows) == 3 and "ROW_CAP" in caplog.text and "open" in caplog.text
    caplog.clear()
    monkeypatch.setattr(ds.db, "connect", lambda: _Conn(2))
    with caplog.at_level(logging.WARNING, logger=ds.log.name):
        ds._read("open")
    assert "ROW_CAP" not in caplog.text
