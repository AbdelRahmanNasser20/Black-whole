"""Michener Allen Auctioneering (www.maauctions.com): an Auctioneer Software tenant priced
in CAD with three yards. Saved pages only."""
import copy
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import deals.adapters.auctioneersoftware as asw
from automation.web import deals_sources
from deals import sites
from tests.deals.adapter_contract import check_lots

FIX = Path(__file__).parent / "fixtures/michenerallen"
T = asw.TENANTS["michenerallen"]


def _cards(name):
    return asw.parse_catalog((FIX / name).read_text())[1]


def _lots(name):
    return [asw.card_to_lot(c, tenant=T) for c in _cards(name)]


def _set_yard(card, value):
    card = copy.deepcopy(card)
    next(f for f in card["dynamic_fields"] if f["label"] == "Location")["data"] = {"value": value}
    return card


@pytest.mark.parametrize("page", ["catalog_live.html", "catalog_mixed_yards.html", "catalog_offsite.html"])
def test_every_page_meets_the_contract_in_cad(page):
    lots = _lots(page)
    check_lots(lots, site="michenerallen")
    assert {l.currency_code for l in lots} == {"CAD"} and {l.account_id for l in lots} == {-24}
    assert any(l.hero_image_url for l in lots)
    for l in (x for x in lots if x.hero_image_url):       # a new lot can have no photo yet
        assert deals_sources.deal_photo_url("michenerallen", l.hero_image_url) == l.hero_image_url


def test_a_winnipeg_lot_is_in_manitoba_although_the_site_says_ab():
    cards = _cards("catalog_live.html")
    assert {c["front_lot_location"]["state"]["abbreviation"] for c in cards} == {"AB"}      # the site's default
    assert {(l.city, l.state) for l in _lots("catalog_live.html")} == {("Winnipeg", "MB")}


def test_one_catalog_holds_lots_of_three_yards():
    assert {(l.city, l.state) for l in _lots("catalog_mixed_yards.html")} == \
        {("Edmonton", "AB"), ("Calgary", "AB"), ("Winnipeg", "MB")}


def test_an_offsite_lot_uses_its_own_city():
    assert {(l.city, l.state) for l in _lots("catalog_offsite.html")} == {("Winnipeg", "MB")}


def test_an_unknown_yard_gets_no_place_not_the_company_default():
    lot = asw.card_to_lot(_set_yard(_cards("catalog_live.html")[0], "Regina"),
                          {"25342": {"city": "", "state": "AB", "zip": ""}}, tenant=T)
    assert (lot.city, lot.state) == ("", "")


def test_price_and_bids_and_a_garbled_price_raises():
    lot = _lots("catalog_live.html")[0]
    assert (lot.native_id, lot.current_bid, lot.bid_count) == ("25342/256024", 8.0, 8)
    with pytest.raises(ValueError):
        asw.card_to_lot({**_cards("catalog_live.html")[0], "winning_bid_amount": "8,0 $"}, tenant=T)


def test_lot_page_reads_like_its_card():
    lot = asw.card_to_lot(asw.parse_lot_page((FIX / "lot_page.html").read_text()), tenant=T)
    assert (lot.native_id, lot.city, lot.state) == ("25342/256024", "Winnipeg", "MB")


def test_discover_never_opens_an_affiliate_site():
    pages = {"/auctions": "auctions_index.html"}
    asked = []

    class Resp:
        status_code, headers = 200, {}

        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            pass

    class Session:
        def get(self, url, **kw):
            asked.append(url)
            return Resp((FIX / pages.get(urlsplit(url).path, "catalog_live.html")).read_text())

    hosts = {a["host"] for a in asw.parse_auction_index((FIX / "auctions_index.html").read_text()).values()}
    assert {"www.jardineauctioneers.com", "www.northtorontoauction.com"} <= hosts
    lots = list(asw.AuctioneerSoftwareAdapter(T, delay_s=0, session=Session()).discover(max_auctions=1, max_lot_pages=1))
    assert lots and {urlsplit(u).netloc for u in asked} == {"www.maauctions.com"}


def test_other_tenants_are_not_changed():
    assert [k for k, t in asw.TENANTS.items() if t.yards] == ["michenerallen"]


def test_registry():
    spec = sites.SITES["michenerallen"]
    assert spec.enabled and "michenerallen" in sites.daily_sites()
    url = sites.lot_url({"site": "michenerallen", "native_id": "25342/256024"})
    assert url == "https://www.maauctions.com/auctions/25342/lot/256024"
    assert sites.star_key_from_link(url) == "ma:256024"
