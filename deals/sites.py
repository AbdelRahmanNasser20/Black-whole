"""Site registry: one SiteSpec per auction marketplace the deal tracker knows.

Every lot-page URL in deals/ is built here — call-sites must never rebuild the
f-string by hand (GovDeals arg order is asset-then-account; swapped = HTTP 204).
Ordinals are permanent (they feed synth_ids account_id = -ordinal):
1=govdeals, 2=publicsurplus, 3=bidspotter (reserved), 4=marknet,
5=gsa, 6=hibid, 7=municibid, 8=purplewave (assigned in the Phase 2 plan),
9=allsurplus (same maestro API as GovDeals, businessId "GI"; recorder-only
for now — enabled=False keeps it out of the deals crons), 10=txauction
(Gaston & Sheehan, SSR __APOLLO_STATE__ pages; native_id "<auction>/<lot>"),
11=macbid (Mac.bid consumer returns, public JSON API; native_id
"<auction_id>/<lot_number>"), 12=kbid (K-BID, server-rendered HTML; native_id
"<auction>/<lot number>"), 13 and 17 are reserved, 14=equipbid (Equip-Bid
marketplace, Next.js flight data on /item pages; native_id = the item id),
15=auctionsinternational (AuctionMethod JSON routes; native_id
"<auction>/<item>"), 16=govdeals_ca (govdeals.ca = the Canadian rows of the
GovDeals maestro sweep, priced in CAD; real asset/account/auction ids),
18=machinerymax (AuctionWorx, server-rendered HTML; native_id = the lot id in
/Event/LotDetails/<id>), 19=bidrl (BidRL, AuctionMethod JSON routes like 15;
native_id "<auction>/<item>"), 20=rollerauction (Roller Auctions, an Auctioneer
Software tenant: the txauction platform, see deals/adapters/auctioneersoftware.py;
native_id "<auction>/<lot>"), 21=bookerauction (Booker Auction, the same
platform), 22=jeffmartin (Jeff Martin Auctioneers, the same platform),
23=gcsurplus (GCSurplus, Government of Canada, server-rendered HTML, priced in
CAD; native_id "<sale number>/<lot number>").
"""
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Callable

from deals.models import Lot


@dataclass(frozen=True)
class SiteSpec:
    key: str; name: str; ordinal: int
    make_adapter: Callable[[], object]
    lot_url: Callable[[Lot], str]
    enabled: bool = False
    # ── wiring facts read by the CLI, the mirror and the public site ──
    star: str | None = None          # auction_listings / auction_favorites key prefix ("tx")
    star_full_id: bool = False       # key = prefix + the WHOLE native id (lot numbers repeat per auction)
    host: str | None = None          # the site's own lot-page host (source of a mirrored link)
    classify: bool = True            # LLM category pass on discover (off = no LLM budget spent)
    archive: bool = True             # private copies of 0-bid lot photos (off = links only)
    relist: bool = True              # take part in the relist scan (off = a marketplace of many
                                     # sellers under one synthetic account id: a title match is noise)
    discover_kw: tuple = ()          # daily request budget: (("max_pages", 4), ...) for discover()
    watch_limit: int | None = None   # lots re-read per watch-once pass (None = the global cap)


def _govdeals():
    from deals.adapters.govdeals import GovDealsAdapter
    return GovDealsAdapter()


def _allsurplus():
    from deals.adapters.govdeals import GovDealsAdapter
    return GovDealsAdapter(business_id="GI")


def _txauction():
    from deals.adapters.txauction import TXAuctionAdapter
    return TXAuctionAdapter()


def _tx_lot_url(l) -> str:
    from deals.adapters.txauction import lot_url
    return lot_url(l.native_id)


def _macbid():
    from deals.adapters.macbid import MacbidAdapter
    return MacbidAdapter()


def _macbid_lot_url(l) -> str:
    from deals.adapters.macbid import lot_url
    return lot_url(l.native_id)


def _kbid():
    from deals.adapters.kbid import KbidAdapter
    return KbidAdapter()


def _kbid_lot_url(l) -> str:
    from deals.adapters.kbid import lot_url
    return lot_url(l.native_id)


def _equipbid():
    from deals.adapters.equipbid import EquipbidAdapter
    return EquipbidAdapter()


def _equipbid_lot_url(l) -> str:
    from deals.adapters.equipbid import lot_url
    return lot_url(l.native_id)


def _auctionsinternational():
    from deals.adapters.auctionsinternational import AuctionsInternationalAdapter
    return AuctionsInternationalAdapter()


def _auctionsinternational_lot_url(l) -> str:
    from deals.adapters.auctionsinternational import lot_url
    return lot_url(l.native_id)


def _machinerymax():
    from deals.adapters.machinerymax import MachineryMaxAdapter
    return MachineryMaxAdapter()


def _machinerymax_lot_url(l) -> str:
    from deals.adapters.machinerymax import lot_url
    return lot_url(l.native_id)


def _gcsurplus():
    from deals.adapters.gcsurplus import GcSurplusAdapter
    return GcSurplusAdapter()


def _gcsurplus_lot_url(l) -> str:
    from deals.adapters.gcsurplus import lot_url
    return lot_url(l.native_id)


def _auctioneersoftware(key: str):
    def make():
        from deals.adapters.auctioneersoftware import TENANTS, AuctioneerSoftwareAdapter
        return AuctioneerSoftwareAdapter(TENANTS[key])
    return make


def _auctioneersoftware_lot_url(l) -> str:
    from deals.adapters.auctioneersoftware import TENANTS, lot_url
    return lot_url(TENANTS[l.site], l.native_id)


def _bidrl():
    from deals.adapters.bidrl import BidrlAdapter
    return BidrlAdapter()


def _bidrl_lot_url(l) -> str:
    from deals.adapters.bidrl import lot_url
    return lot_url(l.native_id)


def _govdeals_ca():
    from deals.adapters.govdeals_ca import GovDealsCaAdapter
    return GovDealsCaAdapter()


def _publicsurplus():
    from deals.adapters.publicsurplus import PublicSurplusAdapter
    return PublicSurplusAdapter()


SITES: dict[str, SiteSpec] = {
    "govdeals": SiteSpec("govdeals", "GovDeals", 1, _govdeals,
        lambda l: f"https://www.govdeals.com/en/asset/{l.asset_id}/{l.account_id}", enabled=True),
    "publicsurplus": SiteSpec("publicsurplus", "Public Surplus", 2, _publicsurplus,
        lambda l: f"https://www.publicsurplus.com/sms/auction/view?auc={l.native_id}", enabled=False,
        star="ps", host="publicsurplus.com"),
    "allsurplus": SiteSpec("allsurplus", "AllSurplus", 9, _allsurplus,
        lambda l: f"https://www.allsurplus.com/en/asset/{l.asset_id}/{l.account_id}", enabled=False),
    # No site search since 2026-12-30 (robots.txt disallows every `search` URL): discover is
    # the bounded catalog walk and stores EVERY lot of the catalogs it opens, so the LLM
    # category pass is off, as on the other budgeted walks (1,000 free requests a day).
    "txauction": SiteSpec("txauction", "TXAuction", 10, _txauction, _tx_lot_url, enabled=True,
        star="tx", host="txauction.com", classify=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2))),
    # The five sources below went live 2026-12-11 (operator decision, Refs #190). They run
    # inside the EXISTING daily job (scripts/run_discovery.sh), so each has a small request
    # budget: `discover_kw` bounds discover(), `watch_limit` bounds watch-once. No LLM
    # category pass (the free Groq budget is 1,000 requests a day and GovDeals needs it)
    # and no private photo copies (links only; two of the five forbid copying).
    "macbid": SiteSpec("macbid", "Mac.bid", 11, _macbid, _macbid_lot_url, enabled=True,
        star="mb", star_full_id=True, host="mac.bid", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 1), ("max_auctions", 5), ("max_lots", 40)), watch_limit=30),
    "kbid": SiteSpec("kbid", "K-BID", 12, _kbid, _kbid_lot_url, enabled=True,
        star="kb", star_full_id=True, host="k-bid.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 1), ("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40),
    "equipbid": SiteSpec("equipbid", "Equip-Bid", 14, _equipbid, _equipbid_lot_url, enabled=True,
        star="eb", star_full_id=True, host="equip-bid.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 4), ("max_auctions", 10)), watch_limit=40),
    "auctionsinternational": SiteSpec("auctionsinternational", "Auctions International", 15,
        _auctionsinternational, _auctionsinternational_lot_url, enabled=True,
        star="ai", star_full_id=True, host="auctionsinternational.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 10),), watch_limit=40),
    # GovDeals Canada stays OFF on purpose: its lots are ALREADY stored by the `govdeals`
    # sweep (site='govdeals', currency_code='CAD'). A second sweep would store each lot
    # twice. The public site labels those rows "GovDeals Canada" at read time
    # (automation/web/public_deals.py::source_label). Do not flip this flag.
    "govdeals_ca": SiteSpec("govdeals_ca", "GovDeals Canada", 16, _govdeals_ca,
        lambda l: f"https://www.govdeals.ca/en/asset/{l.asset_id}/{l.account_id}", enabled=False),
    "machinerymax": SiteSpec("machinerymax", "MachineryMax", 18, _machinerymax,
        _machinerymax_lot_url, enabled=True,
        star="mm", star_full_id=True, host="machinerymax.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 1), ("max_events", 3), ("max_lot_pages", 2)), watch_limit=40),
    # GCSurplus stays OFF until the operator decides on its Crown-copyright clause
    # (tests/deals/fixtures/gcsurplus/SOURCE.md). Every price is CAD. Links only, no
    # photo copies. Budget when on: 4 list pages = the 100 lots that close soonest.
    "gcsurplus": SiteSpec("gcsurplus", "GCSurplus", 23, _gcsurplus, _gcsurplus_lot_url, enabled=False,
        star="gc", star_full_id=True, host="gcsurplus.ca", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 4),), watch_limit=40),
    # Auctioneer Software tenant (Refs #190). OFF until the operator flips it: the public
    # wiring (automation/web: source name, lot pages) is not done. Lot ids are unique per
    # site, so the star key is the lot id alone, like txauction.
    "rollerauction": SiteSpec("rollerauction", "Roller Auctions", 20,
        _auctioneersoftware("rollerauction"), _auctioneersoftware_lot_url, enabled=False,
        star="ra", host="rollerauction.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40),
    # BidRL: consumer returns, about 6,200 open lots. The budget goes to our segment only:
    # the site's own keyword search for "chair" (about 140 lots = 3 pages of 60, 3 requests).
    "bidrl": SiteSpec("bidrl", "BidRL", 19, _bidrl, _bidrl_lot_url, enabled=False,
        star="br", star_full_id=True, host="bidrl.com", classify=False, archive=False, relist=False,
        discover_kw=(("search_text", "chair"), ("max_pages", 3)), watch_limit=30),
    # Booker Auction (Eltopia, WA). Terms §1 forbid copying the site's material; the operator
    # accepted it 2026-12-30 (tests/deals/fixtures/bookerauction/SOURCE.md). Links only: no
    # photo copies, as on MachineryMax. OFF until the operator flips it.
    "bookerauction": SiteSpec("bookerauction", "Booker Auction", 21,
        _auctioneersoftware("bookerauction"), _auctioneersoftware_lot_url, enabled=False,
        star="ba", host="bookerauction.co", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40),
    # Jeff Martin Auctioneers (Brooklyn, MS; heavy equipment, lots in many states). 10 s
    # between requests (Tenant.min_interval), so the watch pass is half the size. OFF until
    # the operator flips it.
    "jeffmartin": SiteSpec("jeffmartin", "Jeff Martin Auctioneers", 22,
        _auctioneersoftware("jeffmartin"), _auctioneersoftware_lot_url, enabled=False,
        star="jm", host="jeffmartinauctioneers.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=20),
}


def get_adapter(key: str):
    return SITES[key].make_adapter()


def _site_by_account(account_id) -> str | None:
    """Foreign rows carry account_id = -ordinal (models.synth_ids); a row
    without a `site` column (the deal_candidates view) is still attributable."""
    try:
        acct = int(account_id)
    except (TypeError, ValueError):
        return None
    if acct >= 0:
        return None
    return next((k for k, s in SITES.items() if s.ordinal == -acct), None)


def lot_url(lot) -> str:
    """Accepts a Lot or a fetch_all dict row (digest/relist/alerts build from rows)."""
    if isinstance(lot, dict):
        site = lot.get("site") or _site_by_account(lot.get("account_id")) or "govdeals"
        lot = SimpleNamespace(site=site, **{k: v for k, v in lot.items() if k != "site"})
    return SITES[lot.site].lot_url(lot)


def enabled_sites() -> list[str]:
    return [k for k, s in SITES.items() if s.enabled]


# ── stars / auction_listings keys ────────────────────────────────────────────
# One map for every place a foreign lot gets a TEXT key (`auction_listings.asset_id`,
# `auction_favorites.asset_id`): deals/listings_bridge, public_deals.favorite_keys and
# its SQL twin, bidders.parse_favorite_key, the admin favorite route. BidSpotter has
# no deals/ adapter but its scraper writes `bs:` keys, so it is listed here too.
STAR_PREFIX: dict[str, str] = {**{k: s.star for k, s in SITES.items() if s.star}, "bidspotter": "bs"}
STAR_FULL_ID: frozenset[str] = frozenset(k for k, s in SITES.items() if s.star and s.star_full_id)
assert len(set(STAR_PREFIX.values())) == len(STAR_PREFIX), "star prefixes must be unique"


def star_key(site, native_id) -> str | None:
    """'<prefix>:<id>' for one lot, or None when the site has no prefix.
    Old sites (tx/ps/bs) key on the LAST part of the native id; a site in
    STAR_FULL_ID keeps the whole id, because its lot numbers repeat per auction."""
    prefix = STAR_PREFIX.get(str(site or ""))
    native = str(native_id or "").strip()
    if not prefix or not native:
        return None
    tail = native if site in STAR_FULL_ID else native.rsplit("/", 1)[-1]
    return f"{prefix}:{tail}" if tail else None


# A mirrored lot's public link -> its star key. Patterns follow each adapter's lot_url().
_LINK_KEYS: tuple[tuple[str, str, str], ...] = (
    ("macbid", r"mac\.bid/auction/(\d+)/lot/([A-Za-z0-9_-]+)", "{0}/{1}"),
    ("kbid", r"k-bid\.com/auction/(\d+)/item/([^/?#]+)", "{0}/{1}"),
    ("equipbid", r"equip-bid\.com/item/lot-(\d+)", "{0}"),
    ("auctionsinternational", r"auctionsinternational\.com/auction/(\d+)/item/(\d+)", "{0}/{1}"),
    ("machinerymax", r"machinerymax\.com/Event/LotDetails/(\d+)", "{0}"),
    ("gcsurplus", r"gcsurplus\.ca/mn-eng\.cfm\?[^#]*?\bscn=(\d+)&lcn=(\d+)", "{0}/{1}"),
    ("rollerauction", r"bid\.rollerauction\.com/auctions/(\d+)/lot/(\d+)", "{0}/{1}"),
    ("bidrl", r"bidrl\.com/auction/(\d+)/item/(\d+)", "{0}/{1}"),
    ("bookerauction", r"bookerauction\.co/auctions/(\d+)/lot/(\d+)", "{0}/{1}"),
    ("jeffmartin", r"jeffmartinauctioneers\.com/auctions/(\d+)/lot/(\d+)", "{0}/{1}"),
)


def star_key_from_link(link) -> str | None:
    """The star key of a link to one of the sites in `_LINK_KEYS`, else None."""
    import re
    from urllib.parse import unquote
    for site, pattern, shape in _LINK_KEYS:
        m = re.search(pattern, str(link or ""), re.I)
        if m:
            return star_key(site, shape.format(*(unquote(g) for g in m.groups())))
    return None


def discover_kwargs(key: str) -> dict:
    return dict(SITES[key].discover_kw)
