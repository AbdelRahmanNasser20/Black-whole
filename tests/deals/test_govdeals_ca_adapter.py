"""GovDeals Canada adapter — offline, parses only the saved fixture (see
tests/deals/fixtures/govdeals_ca/SOURCE.md)."""
import copy
import json
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from auction_extractors.end_dates import parse_end_date
from deals.adapters.govdeals import GovDealsAdapter
from deals.adapters.govdeals_ca import GovDealsCaAdapter, is_canadian, to_ca_lot
from deals.mapping import asset_to_lot
from tests.deals.adapter_contract import check_lots

FIXTURE = json.loads(Path("tests/deals/fixtures/govdeals_ca/search_page.json").read_text())
CANADIAN = [r for r in FIXTURE if r["country"] == "CAN"]


def _discover(rows=None, **kw):
    a = GovDealsCaAdapter()
    page = copy.deepcopy(FIXTURE if rows is None else rows)
    with patch.object(GovDealsAdapter, "_search_page", side_effect=[page, []]), \
         patch("deals.adapters.govdeals_ca.time.sleep"):
        return list(a.discover(**kw))


def test_fixture_passes_the_shared_contract():
    check_lots(_discover(), site="govdeals_ca")


def test_only_canadian_rows_are_kept():
    lots = _discover()
    assert len(FIXTURE) > len(CANADIAN) > 0            # the page mixes USA / AUS / MEX rows in
    assert {l.native_id for l in lots} == \
        {f'{r["assetId"]}/{r["accountId"]}/{r["auctionId"]}' for r in CANADIAN}
    assert {l.raw["country"] for l in lots} == {"CAN"}
    assert {l.state for l in lots} == {"ON", "BC"}


def test_every_row_is_cad_and_none_is_usd():
    lots = _discover()
    assert lots and all(l.currency_code == "CAD" for l in lots)
    assert all(l.raw["currencyCode"] == "CAD" for l in lots)


def test_canadian_row_without_cad_is_refused_not_relabelled():
    # mapping.asset_to_lot reads a missing currencyCode as USD; a Canadian lot
    # must never reach the store that way, and never be stamped CAD on a guess.
    for mutilate in (lambda r: r.pop("currencyCode"), lambda r: r.update(currencyCode="USD")):
        rows = copy.deepcopy(CANADIAN[:2])
        mutilate(rows[0])
        lots = _discover(rows)
        assert [l.asset_id for l in lots] == [rows[1]["assetId"]]
        with pytest.raises(ValueError, match="not CAD"):
            to_ca_lot(asset_to_lot(rows[0]))


def test_allsurplus_row_in_canada_is_not_a_govdeals_ca_lot():
    row = dict(CANADIAN[0], businessId="GI")
    assert is_canadian(CANADIAN[0]) and not is_canadian(row)


def test_price_is_current_bid_and_missing_price_fails_loud():
    bid_up = next(r for r in CANADIAN if r["currentBid"] != r["assetBidPrice"])
    lot = next(l for l in _discover() if l.asset_id == bid_up["assetId"] and l.account_id == bid_up["accountId"])
    assert lot.current_bid == bid_up["currentBid"] != bid_up["assetBidPrice"]
    bad = copy.deepcopy(CANADIAN[0]); bad.pop("currentBid")
    with pytest.raises(ValueError, match="currentBid missing"):
        asset_to_lot(bad)
    assert _discover([bad]) == []                      # skipped, never stored as 0


def test_end_time_naive_value_is_us_eastern_for_every_province():
    # The lot's own UTC stamp is what the adapter stores. The naive field is
    # US Eastern on .ca too (Ontario AND British Columbia rows), so the shared
    # parser's "naive GovDeals time = Eastern" rule holds for this source.
    lots = {l.native_id: l for l in _discover()}
    assert {r["locationState"] for r in CANADIAN} >= {"ON", "BC"}
    for r in CANADIAN:
        lot = lots[f'{r["assetId"]}/{r["accountId"]}/{r["auctionId"]}']
        assert lot.end_utc.tzinfo is not None and lot.end_utc.utcoffset() == timezone.utc.utcoffset(None)
        assert parse_end_date(r["assetAuctionEndDate"]) == lot.end_utc
        assert r["assetAuctionEndDateDisplay"].endswith(("EST", "EDT"))


def test_request_is_the_govdeals_request_unchanged():
    ca, gd = GovDealsCaAdapter(), GovDealsAdapter()
    assert ca._search_body("", "", 1) == gd._search_body("", "", 1)
    with patch("deals.adapters.govdeals._g._resolve_maestro_key", return_value="k"):
        assert set(ca._headers()) == set(gd._headers())
        assert "Authorization" not in ca._headers()


def test_search_page_waits_the_crawl_delay():
    a = GovDealsCaAdapter()
    with patch.object(GovDealsAdapter, "_search_page", return_value=[]) as parent, \
         patch("deals.adapters.govdeals_ca.time.sleep") as sleep:
        a._search_page("", "", 1)
    sleep.assert_called_once_with(5.0)
    parent.assert_called_once()


def test_refetch_snapshots_a_canadian_lot():
    from deals.models import lot_key
    r = CANADIAN[0]
    key = (r["assetId"], r["accountId"], r["auctionId"])
    a = GovDealsCaAdapter()
    with patch.object(GovDealsAdapter, "_search_page", side_effect=[copy.deepcopy(FIXTURE), []]), \
         patch("deals.adapters.govdeals_ca.time.sleep"):
        snaps = a.refetch([key, (999999, 1, 1)])
    assert set(snaps) == {lot_key(*key)}
    assert snaps[lot_key(*key)].current_bid == r["currentBid"]


def test_registered_disabled_with_ordinal_16(make_lot):
    from deals.sites import SITES, enabled_sites, get_adapter, lot_url
    assert SITES["govdeals_ca"].ordinal == 16 and "govdeals_ca" not in enabled_sites()
    assert isinstance(get_adapter("govdeals_ca"), GovDealsCaAdapter)
    assert lot_url(make_lot(site="govdeals_ca", asset_id=475, account_id=7550)) == \
        "https://www.govdeals.ca/en/asset/475/7550"
