import pytest


def test_registry_has_govdeals_enabled():
    from deals.sites import SITES, enabled_sites
    assert SITES["govdeals"].ordinal == 1 and "govdeals" in enabled_sites()


def test_lot_url_dispatches_by_site(make_lot):
    from deals.sites import lot_url
    assert lot_url(make_lot(asset_id=5, account_id=9, auction_id=2)) == \
        "https://www.govdeals.com/en/asset/5/9"   # asset first, account second — repo memory: swapped = HTTP 204


def test_lot_url_accepts_db_row_dicts():
    # digest/relist/saved-search alerts build URLs from fetch_all dict rows
    from deals.sites import lot_url
    assert lot_url({"asset_id": 5, "account_id": 9, "auction_id": 2}) == \
        "https://www.govdeals.com/en/asset/5/9"


def test_unknown_site_fails_loud(make_lot):
    from deals.sites import lot_url
    with pytest.raises(KeyError):
        lot_url(make_lot(site="nope"))


def test_publicsurplus_registered_but_disabled(make_lot):
    from deals.sites import SITES, enabled_sites, lot_url
    assert SITES["publicsurplus"].ordinal == 2 and "publicsurplus" not in enabled_sites()
    assert lot_url(make_lot(site="publicsurplus", native_id="4079872")) == \
        "https://www.publicsurplus.com/sms/auction/view?auc=4079872"


def test_txauction_registered_enabled(make_lot):
    from deals.sites import SITES, enabled_sites, lot_url
    assert SITES["txauction"].ordinal == 10 and "txauction" in enabled_sites()
    assert lot_url(make_lot(site="txauction", native_id="31431/57702")) == \
        "https://www.txauction.com/auctions/31431/lot/57702"


def test_ordinals_are_unique():
    from deals.sites import SITES
    ords = [s.ordinal for s in SITES.values()]
    assert len(ords) == len(set(ords))


def test_lot_url_infers_foreign_site_from_account_id():
    # the deal_candidates view has no `site` column; account_id = -ordinal says which site
    from deals.sites import lot_url
    assert lot_url({"asset_id": 7, "account_id": -10, "auction_id": 0, "native_id": "31431/57702"}) == \
        "https://www.txauction.com/auctions/31431/lot/57702"
    assert lot_url({"asset_id": 7, "account_id": -2, "auction_id": 0, "native_id": "4079872"}) == \
        "https://www.publicsurplus.com/sms/auction/view?auc=4079872"


def test_kbid_registered_but_disabled(make_lot):
    from deals.sites import SITES, enabled_sites, lot_url
    assert SITES["kbid"].ordinal == 12 and "kbid" not in enabled_sites()
    assert lot_url(make_lot(site="kbid", native_id="67826/0B")) == \
        "https://www.k-bid.com/auction/67826/item/0B"
def test_auctionsinternational_registered_but_disabled(make_lot):
    from deals.sites import SITES, enabled_sites, lot_url
    assert SITES["auctionsinternational"].ordinal == 15
    assert "auctionsinternational" not in enabled_sites()
    assert lot_url(make_lot(site="auctionsinternational", native_id="50432/318599")) == \
        "https://www.auctionsinternational.com/auction/50432/item/318599/"

def test_machinerymax_registered_but_disabled(make_lot):
    from deals.sites import SITES, enabled_sites, lot_url
    assert SITES["machinerymax"].ordinal == 18 and "machinerymax" not in enabled_sites()
    assert lot_url(make_lot(site="machinerymax", native_id="84837406")) == \
        "https://machinerymax.com/Event/LotDetails/84837406"
    assert lot_url({"asset_id": 7, "account_id": -18, "auction_id": 0, "native_id": "84837406"}) == \
        "https://machinerymax.com/Event/LotDetails/84837406"
