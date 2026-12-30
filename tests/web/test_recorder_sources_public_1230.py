"""Recorder sources published 2026-12-30 through `deals_sources.SOURCES`: Utah State
Surplus, NC State Surplus and RestaurantEquipment.Bid (Maxanet). And the two that are
NOT published, with the reason: Restaurant Auction Company and Obenauf record no city
or state, so `normalise` would drop every row.

Same shape as tests/web/test_recorder_sources_public.py: the REAL recorder fixture goes
through the adapter's own observation builder, then `extract` + `normalise`. DB-free."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation.web import deal_lot_urls, deal_sitemap, lot_pages, platform_api
from automation.web import deals_sources as ds
from automation.web import public_deals as pd
from deals.fees import SITE_BUYER_PREMIUM
from recorder.sources import maxanet, nc_surplus, utah_surplus
from recorder.sources.obenauf import ObenaufSource
from recorder.sources.restaurant_auction_company import RestaurantAuctionCompanySource
from recorder.sources.restaurant_equipment_bid import RestaurantEquipmentBidSource

FIXTURES = Path(__file__).resolve().parents[1] / "recorder" / "fixtures"
NOW = datetime.now(timezone.utc)
NO_PICKS = pd.OperatorPicks()
NEW = ("utah_surplus", "nc_surplus", "restaurant_equipment_bid")
NOT_PUBLISHED = ("restaurant_auction_company", "obenauf", "usgovbid", "propertyroom")


def _utah_table() -> list[dict]:
    body = json.loads((FIXTURES / "utah_surplus/lots_open.json").read_text())
    return (json.loads(body) if isinstance(body, str) else body)["Table"]


def _utah():
    return utah_surplus._to_observation(next(r for r in _utah_table() if str(r["LotID"]) == "34427"))


def _nc_cards() -> list[dict]:
    home = nc_surplus.parse_home((FIXTURES / "nc_surplus/home.html").read_text())
    return nc_surplus.parse_cards((FIXTURES / "nc_surplus/cards_all.json").read_text(), home["columns"])[0]


def _nc():
    return nc_surplus._card_observation(next(c for c in _nc_cards() if str(c["AUCTION_ID"]) == "65822"))


def _nc_item():
    return nc_surplus._item_observation("66076", nc_surplus.parse_item(
        (FIXTURES / "nc_surplus/item_active_bid_66076.html").read_text()))


def _maxanet(cls, fixture, status):
    items, _pages, _total = maxanet.parse_search((FIXTURES / "maxanet" / fixture).read_text())
    return [cls()._observation_from_card(it, status=status) for it in items]


def _reb():
    return _maxanet(RestaurantEquipmentBidSource, "restaurant_equipment_bid_search_current_chairs.html", "active")[0]


OBS = {"utah_surplus": _utah, "nc_surplus": _nc, "restaurant_equipment_bid": _reb}


def _row(obs, **kw) -> dict:
    """What the SQL hands `normalise` for one recorded observation."""
    fields = ds.extract(obs.source, obs.raw)
    assert fields is not None, obs.source
    return {"source": obs.source, "source_lot_id": obs.source_lot_id, "current_bid": obs.current_bid,
            "bid_count": obs.bid_count, "end_date": obs.end_date, "first_seen": NOW, **fields, **kw}


def _rec(source: str, **kw) -> dict | None:
    return ds.normalise(_row(OBS[source](), **kw), "open", NO_PICKS)


REB_ID = "diG+YQ6CZHScZwhYJCtKUQ==|EHiIOUW8tYFtyhbwzBTIGA=="
EXPECTED = {
    "utah_surplus": dict(
        name="Utah State Surplus", lot_id="34427", title="Lot of 6 Tan Office Chairs", city="Taylorsville",
        state="UT", category="Chair", bids=0,
        url="https://spoaucv2.dts.utah.gov/Mobile/AuctionLot?id=34427", photo_host="spoaucv2.dts.utah.gov"),
    "nc_surplus": dict(
        name="NC State Surplus", lot_id="65822", title="Baldwin Upright Piano, Winston Salem, NC",
        city="Winston Salem", state="NC", category="MUSICAL EQUIPMENT", bids=None,
        url="https://recoup.bid.assetworks.com/bid/f?p=2501:4001::::4001:AI_STORE,P4001_BPN,P4001_AUCTION_ID:NCS,4000,65822",
        photo_host=None),
    "restaurant_equipment_bid": dict(
        name="RestaurantEquipment.Bid", lot_id=REB_ID, title="Folding Chairs And Ladder - Lot of 4",
        city="Fort Worth", state="TX", category=None, bids=None,
        url=RestaurantEquipmentBidSource().detail_url(REB_ID), photo_host="s3.amazonaws.com"),
}


# ── one real fixture per source ─────────────────────────────────────────────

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
    assert rec["current_bid"] == float(obs.current_bid) and rec["bid_count"] == want["bids"]
    assert rec["currency_code"] == "USD" and obs.raw["currency"] == "USD"
    assert obs.end_date is not None and rec["end_utc"] == obs.end_date      # the recorder's own column
    assert source not in SITE_BUYER_PREMIUM                                 # no premium number we were not given
    assert ds.SITES[source] == want["name"] == lot_pages.SOURCE_NAMES[source]
    if want["photo_host"]:
        assert rec["photo_url"] == obs.raw["image_url"]
        assert rec["photo_url"].startswith(f"https://{want['photo_host']}/")
    else:
        assert rec["photo_url"] is None


def test_the_link_is_the_one_the_recorder_itself_builds():
    assert EXPECTED["utah_surplus"]["url"] == _utah().raw["url"]
    assert EXPECTED["nc_surplus"]["url"] == _nc().raw["url"] == nc_surplus.item_url("65822")
    # ...but it is built from the validated id, never copied from `raw.url`
    for source in NEW:
        spec = ds.SOURCES[source]
        assert "url" not in spec.ref_a + spec.ref_b, source
    row = _row(_utah())
    assert ds.normalise({**row, "ref_a": "https://evil.example/x"}, "open", NO_PICKS)["url"] == EXPECTED["utah_surplus"]["url"]


@pytest.mark.parametrize("source,bad", [
    ("utah_surplus", "34427&x=1"), ("utah_surplus", "34427/../1"), ("utah_surplus", "٣٤"),
    ("nc_surplus", "65822,1"), ("nc_surplus", "65822:9"), ("nc_surplus", "65822\n"),
    ("restaurant_equipment_bid", "diG+YQ6CZHScZwhYJCtKUQ=="),
    ("restaurant_equipment_bid", "diG+YQ6CZHScZwhYJCtKUQ==|a&AuctionId=1"),
])
def test_an_id_that_does_not_validate_gets_no_link(source, bad):
    rec = _rec(source, source_lot_id=bad)
    assert rec is not None and rec["url"] is None


def test_sql_has_a_branch_per_new_source_and_never_selects_raw_whole():
    for source in NEW:
        assert f"WHEN '{source}' THEN s.raw->'title'" in ds._SQL, source
        assert f"WHEN '{source}' THEN s.raw->'currency'" in ds._SQL, source
    for nested in ("'utah_surplus'->", "'card'", "'item'->", "LotLocationLine", "P4001_", "CARD_TITLE1"):
        assert nested not in ds._SQL, nested


@pytest.mark.parametrize("source", NEW)
def test_a_lot_not_priced_in_usd_is_left_out(source):
    assert _rec(source, currency="CAD") is None and _rec(source, currency="USD") is not None


# ── the state: the row's own, the site's default only when the row has none ─

def test_state_default_is_used_only_when_the_row_has_none():
    assert _rec("utah_surplus", state=None)["state"] == "UT" and _rec("nc_surplus", state=None)["state"] == "NC"
    assert _rec("utah_surplus", state="ID")["state"] == "ID"          # the recorder parsed another state
    assert ds.SOURCES["utah_surplus"].state_const is None and ds.SOURCES["nc_surplus"].state_const is None
    # a Maxanet tenant that sells in many states has NO default: no state, no city = no row
    assert ds.SOURCES["restaurant_equipment_bid"].state_default is None
    assert _rec("restaurant_equipment_bid", state=None, city=None) is None
    assert {o.raw["state"] for o in _maxanet(RestaurantEquipmentBidSource,
                                             "restaurant_equipment_bid_search_current_chairs.html", "active")} >= {"TX", "NJ"}


def test_nc_lot_page_row_keeps_its_city_in_title_case():
    rec = ds.normalise(_row(_nc_item()), "open", NO_PICKS)
    assert (rec["city"], rec["state"], rec["title"]) == ("Raleigh", "NC", "Credenza, Item #8, Raleigh, NC")


# ── photos ──────────────────────────────────────────────────────────────────

def test_no_nc_photo_link_ever_leaves():
    """nc.gov Terms of Use: "Use of any photos or images appearing on any State of North
    Carolina website is strictly prohibited." The recorder stores the link; the web layer
    does not even read it."""
    spec = ds.SOURCES["nc_surplus"]
    assert spec.photo == () and "WHEN 'nc_surplus' THEN s.raw->'image_url'" not in ds._SQL
    seen = 0
    for obs in [nc_surplus._card_observation(c) for c in _nc_cards()] + [_nc_item()]:
        assert obs.raw["image_url"]                                    # the recorder has one
        rec = ds.normalise(_row(obs), "open", NO_PICKS)
        if rec is not None:
            seen += 1
            assert rec["photo_url"] is None and "assetworks" not in json.dumps(
                {k: v for k, v in rec.items() if k != "url"}, default=str)
    assert seen > 300
    # even a row that somehow carried the link: the host is on no allow-list
    link = _nc().raw["image_url"]
    assert link.startswith("https://s3.amazonaws.com/opsimages.promote.assetworks.com/")
    assert ds.safe_photo_url(link) is None and ds.normalise(_row(_nc(), photo=link), "open", NO_PICKS)["photo_url"] is None


def test_photo_hosts_are_exact_for_utah_and_the_maxanet_bucket():
    assert ds.safe_photo_url("https://spoaucv2.dts.utah.gov/Mobile/ShowThumbImage/260429")
    for url in ("https://utah.gov/a.jpg", "https://dts.utah.gov/a.jpg", "https://evil.spoaucv2.dts.utah.gov.example/a.jpg",
                "http://spoaucv2.dts.utah.gov/Mobile/ShowThumbImage/1",
                "https://s3.amazonaws.com/opsimages.promote.assetworks.com/NC/a.jpg",
                "https://s3.amazonaws.com/prod.maxanet.auction/../other/a.jpg"):
        assert ds.safe_photo_url(url) is None, url
    assert _rec("restaurant_equipment_bid")["photo_url"].startswith("https://s3.amazonaws.com/prod.maxanet.auction/Res509/")


# ── lot pages and the sitemap ───────────────────────────────────────────────

@pytest.mark.parametrize("source,token", [("utah_surplus", "utahsurplus"), ("nc_surplus", "ncsurplus")])
def test_lot_page_path_round_trips(source, token):
    rec = _rec(source)
    path = rec["viewer_url"]
    assert path and f"-{token}-{rec['source_lot_id']}" in path
    assert deal_lot_urls.parse(path[len(deal_lot_urls.PREFIX):]) == (source, rec["source_lot_id"])


def test_restaurant_equipment_bid_has_no_lot_page():
    # its lot id is two base64 tokens joined by "|" (as on Wisconsin Surplus): the card links
    # to the source site and no page path is invented
    rec = _rec("restaurant_equipment_bid")
    assert rec["viewer_url"] is None and rec["url"] and "restaurant_equipment_bid" not in deal_lot_urls.TOKENS


def test_a_closed_utah_lot_has_no_title_so_its_page_is_not_in_the_sitemap(monkeypatch):
    sold = utah_surplus._sold_observation({"LotID": 34427, "Price": 20}, {"source_lot_id": "34427"})
    assert sold.raw["title"] is None                                   # the sold feed has no title
    assert ds.normalise(_row(sold), "closed", NO_PICKS) is None        # so the lot leaves the feed at close
    assert "utah_surplus" in deal_sitemap.NO_SITEMAP_SOURCES and "nc_surplus" not in deal_sitemap.NO_SITEMAP_SOURCES
    live = [{**_rec(s), "end_utc": NOW + timedelta(days=3)} for s in NEW]
    monkeypatch.setattr(deal_sitemap.db, "fetch_all", lambda sql, params=(): [])
    monkeypatch.setattr(ds, "lots", lambda *a, **k: live)
    paths = [p for p, _day in deal_sitemap.collect()]
    assert len(paths) == 1 and "-ncsurplus-65822" in paths[0]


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


# ── the site list: live only when rows are published ────────────────────────

def test_site_list_names_the_three_and_keeps_the_rest_planned_or_absent():
    kinds = {"utah_surplus": "government", "nc_surplus": "government", "restaurant_equipment_bid": "commercial"}
    for key in NEW:
        assert platform_api.SITES[key] == (ds.SITES[key], kinds[key]) and key not in platform_api.PLANNED_SITES
        assert platform_api.has_adapter(key) and key not in platform_api.deal_site_keys()   # 24 h window
    rows = [{"source": "utah_surplus", "lots": 9, "last_seen": NOW - timedelta(hours=2)},
            {"source": "obenauf", "lots": 600, "last_seen": NOW},
            {"source": "restaurant_auction_company", "lots": 80, "last_seen": NOW},
            {"source": "usgovbid", "lots": 5, "last_seen": NOW}]
    by = {s["key"]: s for s in platform_api.sites(lambda: rows)}
    assert (by["utah_surplus"]["status"], by["utah_surplus"]["lots"]) == ("live", 9)
    assert (by["nc_surplus"]["status"], by["nc_surplus"]["lots"]) == ("paused", 0)
    for key in ("obenauf", "restaurant_auction_company", "propertyroom"):
        assert (by[key]["status"], by[key]["lots"]) == ("planned", None), key      # recorded, not published
    assert "usgovbid" not in by                                                    # the site answers 403 to us
    for key in NOT_PUBLISHED:
        assert key not in ds.SOURCES and key not in platform_api.SITES and key not in deal_lot_urls.TOKENS


def test_the_two_maxanet_tenants_without_a_place_would_publish_nothing():
    """Why Restaurant Auction Company and Obenauf are not in `SOURCES`: their auction titles
    name no "City, ST", so every recorded row has no city and no state. Proved by running
    their fixtures through the published Maxanet spec."""
    spec = ds.SOURCES["restaurant_equipment_bid"]
    for cls, fixture, status in (
            (RestaurantAuctionCompanySource, "restaurant_auction_company_search_past_chairs.html", "closed"),
            (ObenaufSource, "obenauf_search_current_chairs.html", "active"),
            (ObenaufSource, "obenauf_search_past_chairs.html", "closed")):
        observations = _maxanet(cls, fixture, status)
        assert observations
        for obs in observations:
            assert obs.raw["city"] is None and obs.raw["state"] is None
            row = {"source": "restaurant_equipment_bid", "source_lot_id": obs.source_lot_id,
                   "current_bid": obs.current_bid, "bid_count": obs.bid_count, "end_date": obs.end_date,
                   "first_seen": NOW, **{f: next((obs.raw[k] for k in getattr(spec, f) if obs.raw.get(k) is not None), None)
                                         for f in ds._FIELDS}}
            assert ds.normalise(row, "open" if status == "active" else "closed", NO_PICKS) is None


# ── privacy: a bidder or staff field in a stored row never reaches a public row ──

PERSONAL = ("Jane Q Bidder", "424242", "staff.person@example.gov", "B-4242", "555-123-4567")


@pytest.mark.parametrize("source", ("nc_surplus", "utah_surplus"))
def test_a_stored_bidder_or_staff_field_never_reaches_a_public_row(source):
    """Even if `listing_snapshots` still holds a row written before the adapters dropped these
    fields (NC stored every `P4001_*` item of the lot page until 2026-12-30): the feed reads
    the spec's own top-level keys only, never the nested payload and never another key."""
    obs = _nc_item() if source == "nc_surplus" else _utah()
    person = {"P4001_CURRENT_BIDDER": "Jane Q Bidder", "P4001_CURRENT_BIDDER_ID": "424242",
              "P4001_CREATOR": "staff.person@example.gov", "P4001_CREATOR_ID": "424242",
              "BidderNumber": "B-4242", "HighBidderName": "Jane Q Bidder", "WinnerPhone": "555-123-4567",
              "bidder": "Jane Q Bidder", "winner": "Jane Q Bidder", "email": "staff.person@example.gov"}
    old_raw = {**obs.raw, **person,
               "item": {**obs.raw.get("item", {}), **person},
               "card": dict(person), "utah_surplus": {**obs.raw.get("utah_surplus", {}), **person},
               "utah_surplus_sold": dict(person), "bid_history": [dict(person)]}
    fields = ds.extract(source, old_raw)
    assert set(fields) == set(ds._FIELDS)
    rec = ds.normalise({"source": source, "source_lot_id": obs.source_lot_id, "current_bid": obs.current_bid,
                        "bid_count": obs.bid_count, "end_date": obs.end_date, "first_seen": NOW, **fields},
                       "open", NO_PICKS)
    assert rec is not None and tuple(rec) == ds.ROW_KEYS
    blob = json.dumps(rec, default=str) + json.dumps(fields, default=str)
    for secret in PERSONAL:
        assert secret not in blob, secret
    # the keys the SQL may read for this source: the recorder's own stable top-level keys
    spec = ds.SOURCES[source]
    read = {k for f in ds._FIELDS for k in getattr(spec, f)}
    assert read <= {"title", "category", "city", "state", "currency", "image_url"}
    assert not any(k in read for k in ("item", "card", "images", "utah_surplus", "utah_surplus_sold", "url"))


def test_the_adapters_no_longer_put_those_fields_in_raw():
    item = _nc_item()
    assert set(item.raw["item"]) <= set(nc_surplus.ITEM_KEEP)
    assert not any(k in json.dumps(item.raw) for k in ("CURRENT_BIDDER", "P4001_CREATOR", "bidder_redacted"))
    assert not any(utah_surplus._PRIVATE_KEY_RE.search(k) for k in _utah().raw["utah_surplus"])
