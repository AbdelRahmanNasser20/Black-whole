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
CAD; native_id "<sale number>/<lot number>"), 24=michenerallen (Michener Allen
Auctioneering, Auctioneer Software like 20, priced in CAD), 25=linebarger
(Linebarger Tax Sales, county tax-foreclosure sales, JSON list; native_id = uid).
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
    # "government" | "commercial". Set = the public site is wired from THIS row
    # (`wired_sites`): lot pages, URL token, source name, site list, no site premium.
    kind: str = ""
    # The public pages show the title, the facts and the link only: no photo, no
    # description text (a site whose terms forbid copying its material).
    links_only: bool = False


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


def _linebarger():
    from deals.adapters.linebarger import LinebargerAdapter
    return LinebargerAdapter()


def _linebarger_lot_url(l) -> str:
    from deals.adapters.linebarger import lot_url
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
        discover_kw=(("max_pages", 1), ("max_auctions", 5), ("max_lots", 40)), watch_limit=30, kind="commercial"),
    "kbid": SiteSpec("kbid", "K-BID", 12, _kbid, _kbid_lot_url, enabled=True,
        star="kb", star_full_id=True, host="k-bid.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 1), ("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40, kind="commercial"),
    "equipbid": SiteSpec("equipbid", "Equip-Bid", 14, _equipbid, _equipbid_lot_url, enabled=True,
        star="eb", star_full_id=True, host="equip-bid.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 4), ("max_auctions", 10)), watch_limit=40, kind="commercial"),
    "auctionsinternational": SiteSpec("auctionsinternational", "Auctions International", 15,
        _auctionsinternational, _auctionsinternational_lot_url, enabled=True,
        star="ai", star_full_id=True, host="auctionsinternational.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 10),), watch_limit=40, kind="government"),
    # GovDeals Canada stays OFF on purpose: its lots are ALREADY stored by the `govdeals`
    # sweep (site='govdeals', currency_code='CAD'). A second sweep would store each lot
    # twice. The public site labels those rows "GovDeals Canada" at read time
    # (automation/web/public_deals.py::source_label). Do not flip this flag.
    "govdeals_ca": SiteSpec("govdeals_ca", "GovDeals Canada", 16, _govdeals_ca,
        lambda l: f"https://www.govdeals.ca/en/asset/{l.asset_id}/{l.account_id}", enabled=False),
    "machinerymax": SiteSpec("machinerymax", "MachineryMax", 18, _machinerymax,
        _machinerymax_lot_url, enabled=True,
        star="mm", star_full_id=True, host="machinerymax.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 1), ("max_events", 3), ("max_lot_pages", 2)), watch_limit=40, kind="commercial"),
    # The five below went live 2026-12-30 (operator accepted each site's terms; the record
    # is each tests/deals/fixtures/<site>/SOURCE.md). Same rules as the five above: the
    # existing daily job, a small budget, no LLM pass, no photo copies.
    # GCSurplus: Crown copyright, so links only and no photo copies. EVERY PRICE IS CAD:
    # the public site shows no number for it (public_deals.usd_only) and no "$" reader may
    # take it (docs/claude-reference/deals.md "Currency"). Budget: 4 list pages = the 100
    # lots that close soonest.
    "gcsurplus": SiteSpec("gcsurplus", "GCSurplus", 23, _gcsurplus, _gcsurplus_lot_url, enabled=True,
        star="gc", star_full_id=True, host="gcsurplus.ca", classify=False, archive=False, relist=False,
        discover_kw=(("max_pages", 4),), watch_limit=40, kind="government"),
    # Auctioneer Software tenant (Refs #190). Lot ids are unique per site, so the star key
    # is the lot id alone, like txauction.
    "rollerauction": SiteSpec("rollerauction", "Roller Auctions", 20,
        _auctioneersoftware("rollerauction"), _auctioneersoftware_lot_url, enabled=True,
        star="ra", host="rollerauction.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40, kind="commercial"),
    # BidRL: consumer returns, about 6,200 open lots. The budget goes to our segment only:
    # the site's own keyword search for "chair" (about 140 lots = 3 pages of 60, 3 requests).
    # So the site list must never claim full BidRL coverage: it shows the stored lot count.
    "bidrl": SiteSpec("bidrl", "BidRL", 19, _bidrl, _bidrl_lot_url, enabled=True,
        star="br", star_full_id=True, host="bidrl.com", classify=False, archive=False, relist=False,
        discover_kw=(("search_text", "chair"), ("max_pages", 3)), watch_limit=30, kind="commercial"),
    # Booker Auction (Eltopia, WA). Terms §1 forbid copying the site's material; the operator
    # accepted it 2026-12-30 (tests/deals/fixtures/bookerauction/SOURCE.md) on a links-only
    # basis: `links_only` = no photo and no description text on any public page.
    "bookerauction": SiteSpec("bookerauction", "Booker Auction", 21,
        _auctioneersoftware("bookerauction"), _auctioneersoftware_lot_url, enabled=True,
        star="ba", host="bookerauction.co", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40, kind="commercial", links_only=True),
    # Jeff Martin Auctioneers (Brooklyn, MS; heavy equipment, lots in many states). 10 s
    # between requests (Tenant.min_interval), so the watch pass is half the size.
    "jeffmartin": SiteSpec("jeffmartin", "Jeff Martin Auctioneers", 22,
        _auctioneersoftware("jeffmartin"), _auctioneersoftware_lot_url, enabled=True,
        star="jm", host="jeffmartinauctioneers.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=20, kind="commercial"),
    # Michener Allen (Edmonton, Calgary, Winnipeg; the City of Edmonton and City of Calgary
    # surplus sales run here). EVERY PRICE IS CAD, like gcsurplus. Its index also lists two
    # affiliate sites; the adapter never opens those (both answer 403).
    "michenerallen": SiteSpec("michenerallen", "Michener Allen", 24,
        _auctioneersoftware("michenerallen"), _auctioneersoftware_lot_url, enabled=True,
        star="ma", host="maauctions.com", classify=False, archive=False, relist=False,
        discover_kw=(("max_auctions", 3), ("max_lot_pages", 2)), watch_limit=40, kind="commercial"),
    # OFF and not wired (no `kind`): the site has no bid data, and the pipeline would publish
    # every sale as "closed with no bids". Read deals/adapters/linebarger.py before a switch-on.
    "linebarger": SiteSpec("linebarger", "Linebarger Tax Sales", 25, _linebarger, _linebarger_lot_url,
        enabled=False, host="taxsales.lgbs.com", classify=False, archive=False, relist=False),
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


def wired_sites() -> tuple[str, ...]:
    """Every deals/ adapter the public site is wired to from this registry (`kind` set),
    switched on or not, in ordinal order. Read by automation/web (lot_pages, flip_top,
    deal_lot_urls, platform_api) and automation/auctions_supabase: a new site needs no
    edit there. The places that are still by hand: deals/adapters/ONBOARDING.md."""
    return tuple(k for k, s in sorted(SITES.items(), key=lambda kv: kv[1].ordinal) if s.kind)


def daily_sites() -> list[str]:
    """The wired sites that are switched on = the default DAILY_SITES of scripts/run_discovery.sh."""
    return [k for k in wired_sites() if SITES[k].enabled]


def links_only(key) -> bool:
    spec = SITES.get(str(key or ""))
    return bool(spec and spec.links_only)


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


# A mirrored lot's public link -> its star key: (site, host, pattern, id shape). Patterns
# follow each adapter's lot_url(). The link is PARSED: http(s) only, no port or user part,
# the host is `host` or a subdomain of it, and the pattern must match from the start of the
# path (+ "?query"). A link that only CONTAINS a site's name (in its query, its path or the
# tail of another host name) is no key. Ids are ASCII digits ([0-9], never \d).
# The admin twin (static/admin/auctions.js `_assetIdFromLink`) still matches anywhere in
# the string; it reads links of rows we mirrored ourselves, so it is looser, not wrong.
_LINK_KEYS: tuple[tuple[str, str, str, str], ...] = (
    ("macbid", "mac.bid", r"/auction/([0-9]+)/lot/([A-Za-z0-9_-]+)", "{0}/{1}"),
    ("kbid", "k-bid.com", r"/auction/([0-9]+)/item/([^/?#]+)", "{0}/{1}"),
    ("equipbid", "equip-bid.com", r"/item/lot-([0-9]+)", "{0}"),
    ("auctionsinternational", "auctionsinternational.com", r"/auction/([0-9]+)/item/([0-9]+)", "{0}/{1}"),
    ("machinerymax", "machinerymax.com", r"/Event/LotDetails/([0-9]+)", "{0}"),
    ("gcsurplus", "gcsurplus.ca", r"/mn-eng\.cfm\?(?:[^#]*?&)?scn=([0-9]+)&lcn=([0-9]+)(?:&|$)", "{0}/{1}"),
    ("rollerauction", "bid.rollerauction.com", r"/auctions/([0-9]+)/lot/([0-9]+)", "{0}/{1}"),
    ("bidrl", "bidrl.com", r"/auction/([0-9]+)/item/([0-9]+)", "{0}/{1}"),
    ("bookerauction", "bookerauction.co", r"/auctions/([0-9]+)/lot/([0-9]+)", "{0}/{1}"),
    ("jeffmartin", "jeffmartinauctioneers.com", r"/auctions/([0-9]+)/lot/([0-9]+)", "{0}/{1}"),
    ("michenerallen", "maauctions.com", r"/auctions/([0-9]+)/lot/([0-9]+)", "{0}/{1}"),
)


def star_key_from_link(link) -> str | None:
    """The star key of a link to one of the sites in `_LINK_KEYS`, else None."""
    import re
    from urllib.parse import unquote, urlsplit
    try:
        parts = urlsplit(str(link or "").strip())
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or port is not None or parts.username is not None:
        return None
    where = parts.path + (f"?{parts.query}" if parts.query else "")
    for site, site_host, pattern, shape in _LINK_KEYS:
        if host != site_host and not host.endswith("." + site_host):
            continue
        m = re.match(pattern, where, re.I)
        if m:
            return star_key(site, shape.format(*(unquote(g) for g in m.groups())))
    return None


def discover_kwargs(key: str) -> dict:
    return dict(SITES[key].discover_kw)


assert all(s.kind in ("", "government", "commercial") for s in SITES.values())
assert all(k.isalnum() for k in wired_sites()), "a wired key is also its URL token: letters and digits only"
