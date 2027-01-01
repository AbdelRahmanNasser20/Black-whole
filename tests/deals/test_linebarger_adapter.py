"""Linebarger Tax Sales: saved list answers only, no network."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from deals import sites
from deals.adapters import linebarger as lb
from tests.deals.adapter_contract import check_lots

FIX = Path(__file__).parent / "fixtures/linebarger"
PAGES = {"Scheduled for Auction": json.loads((FIX / "scheduled.json").read_text()),
         "Scheduled for Online Auction": json.loads((FIX / "online.json").read_text())}
REC = PAGES["Scheduled for Auction"]["results"][0]


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise lb.requests.HTTPError(str(self.status_code))


class Session:
    def __init__(self, pages=PAGES, status=200):
        self.pages, self.status, self.urls = pages, status, []

    def get(self, url, params=None, **kw):
        self.urls.append(url)
        return Resp(self.pages[params["status"]], self.status)


def _adapter(**kw):
    s = Session(**kw)
    return lb.LinebargerAdapter(delay_s=0, session=s), s


def test_contract_and_a_sale_without_a_minimum_bid_is_skipped(capsys):
    lots = list(_adapter()[0].discover())
    check_lots(lots, site="linebarger")
    total = sum(len(p["results"]) for p in PAGES.values())
    assert len(lots) == total - 1 and "skipping bad linebarger lot" in capsys.readouterr().err
    assert {l.canonical_category for l in lots} == {"real_estate"}


def test_sale_time_is_the_county_wall_time():
    at = lambda **kw: lb.sale_time({**REC, "sale_date": "2027-01-05T10:00:00", **kw}).astimezone(timezone.utc)
    assert at(state="TX", county="HARRIS COUNTY") == datetime(2027, 1, 5, 16, tzinfo=timezone.utc)
    assert at(state="TX", county="EL PASO COUNTY") == datetime(2027, 1, 5, 17, tzinfo=timezone.utc)
    assert at(state="PA", county="PHILADELPHIA COUNTY") == datetime(2027, 1, 5, 15, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        at(state="CA")


@pytest.mark.parametrize("bad", [{"minimum_bid": None}, {"minimum_bid": "12,5"}, {"sale_date": None},
                                 {"uid": "1/2"}, {"status": "Cancelled"}, {"county": None}])
def test_a_garbled_record_raises(bad):
    with pytest.raises(ValueError):
        lb.record_to_lot({**REC, **bad})


def test_never_asks_for_the_detail_route_and_stores_no_case_data():
    a, s = _adapter()
    lots = list(a.discover())
    snaps = a.refetch([(l.asset_id, l.account_id, l.auction_id) for l in lots])
    assert len(snaps) == len(lots)
    assert set(s.urls) == {"https://taxsales.lgbs.com/api/property_sales/"}
    assert not {"cause_nbr", "case_style", "account_nbr"} & {k for l in lots for k in l.raw}


def test_blocked_is_a_runtime_error_and_a_new_shape_is_a_value_error():
    with pytest.raises(RuntimeError):
        list(_adapter(status=403)[0].discover())
    for data in ({"items": []}, {"count": 9, "results": []}):
        with pytest.raises(ValueError):
            list(_adapter(pages={k: data for k in PAGES})[0].discover())


def test_off_and_not_on_the_public_site():
    assert not sites.SITES["linebarger"].enabled and "linebarger" not in sites.wired_sites()
