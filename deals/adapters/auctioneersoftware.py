"""Auctioneer Software platform adapter — one parser, one small tenant per site.

Auctioneer Software (a Sandhills product) hosts many auctioneers on the same
React SSR app. Every page ships its whole GraphQL cache inline as
``window.__APOLLO_STATE__ = {...}``: a flat map of normalised entities
(``AuctionLot.<id>``, ``Auction.<id>``) plus a ``ROOT_QUERY`` whose keys are
the queries the page ran. We parse that blob and nothing else.

A site is a ``Tenant`` (key, ordinal, host, time zone). ``TENANTS`` holds the
sites that use this module as it is; ``deals/adapters/txauction.py`` (the first
tenant, 2026-10-10) is a tenant with its own module and the same ``discover``.

robots.txt is the same on every tenant (read 2026-12-30): ``/api``, ``/asset``,
``/admin`` and every URL with a ``search``, ``filter``, ``sort`` or ``pageSize``
query are disallowed. So this adapter NEVER calls the GraphQL endpoint, never
fetches ``/asset/...`` and never searches; images are referenced by their CDN
URLs only. Logged-out, plain ``requests``, one request per ``DELAY_S`` seconds
(``Tenant.min_interval`` for a slower site); a 403/429 stops the run (never
bypassed).

Rate limit: every answer carries ``ratelimit-limit: 1`` with a reset about one
second later, and ``/auctions/<id>`` answers 301 to its slug URL. ``requests``
would follow that redirect at once, inside the window, and get a 429 (txauction
and one more tenant, 2026-12-30). So ``_get`` follows a redirect itself, as one
more paced request, and never to another host.

Pages used:
  * ``/auctions`` (``?page=n``) — live and upcoming auctions with
    ``auction_location`` and ``front_visible_lot_count``.
  * ``/auctions/<auction_id>`` (``?page=n``) — the catalog: the Auction entity
    with ``lots({…}) = {total, lots:[{__ref}]}``. A live or upcoming auction
    lists its open lots; a closed one its closed lots with the final price.
  * ``/auctions/<auction_id>/lot/<auction_lot_id>`` — one lot, with
    ``images[]`` and ``description_plain``. Still served after the lot closes,
    so ``refetch`` reads the real final price off it.

BOUND on discover: ``max_auctions`` (default 3) catalogs are opened, soonest
close first, ``max_lot_pages`` (default 2) pages each. Default cost = the index
page + 6 catalog pages (7 requests; an index without ``public_url`` costs one
redirect more per catalog page, 13 at most). The index walk itself stops at
``MAX_INDEX_PAGES`` pages (50 auctions a page; every tenant fits on one).

Errors (the vocabulary is in ``deals/adapters/base.py``): a bare ``RuntimeError``
= blocked (401/403/429, a redirect off the host / to http / to a robots-disallowed
path, a 200 challenge or login page) and the run stops at that request;
``ValueError`` out of ``discover`` or a page parser = the site changed (no Apollo
state, "N lots" announced and none readable, every lot garbled); one garbled lot
is a ``ValueError`` inside ``card_to_lot`` that ``discover`` prints and skips.

Location = the auction's posted address. A lot's own ``front_lot_location`` is
read only for a tenant with ``home_state`` (an auctioneer whose lots sit in many
states), and not when it is that state alone: on jeffmartinauctioneers.com it
held the company's home state (MS, no city) for lots that sat in Hawaii (seen
2026-12-30).

Times: ``end_time`` is ISO 8601 with a ``Z`` (true UTC — each tenant's fixture
test checks it against the local time the site prints). A time WITHOUT an
offset is read in the tenant's zone, never as UTC.

Ids: native_id = ``"<auction_id>/<auction_lot_id>"``; the legacy trio is
``models.synth_ids(site, native_id, ordinal=<tenant ordinal>)``.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator
from urllib.parse import parse_qsl, urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests

from deals.adapters.base import existing_wall_time, refusal_page, us_amount
from deals.models import Lot, Snapshot, lot_key, synth_ids

UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: names no operator and no project
AUCTIONS_PAGE_SIZE = 50         # server-fixed on /auctions
# robots.txt: Crawl-delay 10 is declared for SemrushBot/PetalBot only; nothing
# for `*`. We stay above the 2 s floor of deals/adapters/ONBOARDING.md.
DELAY_S = 3.0
MAX_AUCTIONS = 3
MAX_LOT_PAGES = 2
MAX_REDIRECTS = 2
MAX_INDEX_PAGES = 2             # /auctions pages read per run (50 auctions a page)
STOP_STATUSES = (401, 403, 429)

LIVE_LOT = 100                  # auction_lot_status: 100 live, 200 ended
ENDED_LOT = 200
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
TITLE_MAX = 140


@dataclass(frozen=True)
class Tenant:
    site: str                   # deals/sites.py key
    ordinal: int                # permanent — feeds synth_ids account_id = -ordinal
    base_url: str
    name: str
    tz: str                     # the auctioneer's zone: how a time WITHOUT an offset is read
    currency: str = "USD"
    user_agent: str = UA
    title_from_description: bool = False   # the lot `title` is only "Lot 11" (txauction)
    min_interval: float = DELAY_S          # seconds between two requests to this host
    # Set = a lot's OWN location is used, unless it is only this state with no city (the
    # company default). Unset = every lot gets its auction's address.
    home_state: str = ""
    # Set = the lot's "Location" field names the auctioneer's yard: {yard: (city, state)}. The
    # address on the auction and on the lot is then the company default and is not used, except
    # a lot address WITH a city (an off-site lot). Anything else gets no place, never a guess.
    yards: tuple[tuple[str, tuple[str, str]], ...] = ()


TENANTS: dict[str, Tenant] = {
    # companyInfo.timezone on the site = "US/Mountain"; see tests/deals/fixtures/rollerauction/SOURCE.md
    "rollerauction": Tenant("rollerauction", 20, "https://bid.rollerauction.com",
                            "Roller Auctions", "America/Denver"),
    # companyInfo.timezone = "US/Pacific"; see tests/deals/fixtures/bookerauction/SOURCE.md
    "bookerauction": Tenant("bookerauction", 21, "https://www.bookerauction.co",
                            "Booker Auction", "America/Los_Angeles"),
    # companyInfo.timezone = "US/Central", home = Brooklyn, MS; lots sit in many states.
    # See tests/deals/fixtures/jeffmartin/SOURCE.md
    "jeffmartin": Tenant("jeffmartin", 22, "https://www.jeffmartinauctioneers.com",
                         "Jeff Martin Auctioneers", "America/Chicago",
                         min_interval=10.0, home_state="MS"),
    # companyInfo.timezone = "US/Mountain", prices in CAD. Every auction carries the company's
    # "AB" address, also a Winnipeg one. See tests/deals/fixtures/michenerallen/SOURCE.md
    "michenerallen": Tenant("michenerallen", 24, "https://www.maauctions.com",
                            "Michener Allen Auctioneering", "America/Edmonton", currency="CAD",
                            yards=(("Edmonton", ("Edmonton", "AB")), ("Calgary", ("Calgary", "AB")),
                                   ("Winnipeg", ("Winnipeg", "MB")))),
}

_STATE_RE = re.compile(r"window\.__APOLLO_STATE__\s*=\s*(\{.*?\});?\s*</script>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")
_ID_RE = re.compile(r"[0-9]+")                          # ASCII digits only
_NATIVE_ID_RE = re.compile(r"([0-9]+)/([0-9]+)")
_CATALOG_PATH_RE = re.compile(r"/auctions/([0-9]+)(?:-[A-Za-z0-9._~%-]*)?")
# robots.txt, every tenant: these paths and every URL with one of these queries
_ROBOTS_PATH_RE = re.compile(r"/(?:api|asset|admin)(?:/|$)", re.I)
_ROBOTS_QUERY = frozenset({"search", "filter", "sort", "pagesize"})
# one odd record (a list where a string belongs, …) is a garbled lot, not a crash
_ODD_RECORD = (AttributeError, TypeError, KeyError, IndexError, OverflowError)

US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI",
    "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY", "puerto rico": "PR",
}


# ── URLs ─────────────────────────────────────────────────────────────────────

def auctions_url(tenant: Tenant, page: int) -> str:
    return f"{tenant.base_url}/auctions" + (f"?page={page}" if page > 1 else "")


def catalog_url(tenant: Tenant, auction_id: str, page: int = 1) -> str:
    return f"{tenant.base_url}/auctions/{auction_id}" + (f"?page={page}" if page > 1 else "")


def lot_url(tenant: Tenant, native_id: str) -> str:
    """native_id "<auction_id>/<auction_lot_id>" → the public lot page."""
    m = _NATIVE_ID_RE.fullmatch(native_id) if isinstance(native_id, str) else None
    if not m:                   # two ASCII numbers, nothing else: the id goes into a URL
        raise ValueError(f"{tenant.site}: bad native_id {native_id!r}")
    return f"{tenant.base_url}/auctions/{m.group(1)}/lot/{m.group(2)}"


def robots_allowed(url: str) -> bool:
    """False for a URL the tenants' robots.txt disallows."""
    parts = urlsplit(url)
    return not (_ROBOTS_PATH_RE.match(parts.path)
                or {k.lower() for k, _ in parse_qsl(parts.query, keep_blank_values=True)} & _ROBOTS_QUERY)


def own_catalog_url(tenant: Tenant, auction_id: str, url) -> str | None:
    """The index's ``public_url`` when it is this auction's catalog page on the
    tenant's host (https, ``/auctions/<id>[-slug]``, no query), else None."""
    if not isinstance(url, str):
        return None
    parts, base = urlsplit(url), urlsplit(tenant.base_url)
    m = _CATALOG_PATH_RE.fullmatch(parts.path)
    if (parts.scheme, parts.netloc) != ("https", base.netloc) or parts.query or parts.fragment \
            or not m or m.group(1) != auction_id:
        return None
    return url


# ── pure parsing ─────────────────────────────────────────────────────────────

def extract_apollo_state(html: str) -> dict:
    """The page's inline Apollo cache. Absent/garbled → ValueError (a page
    without it is a block page or a redesign — never an empty result)."""
    m = _STATE_RE.search(html or "")
    if not m:
        raise ValueError("auctioneersoftware: no __APOLLO_STATE__ on page")
    try:
        state = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise ValueError(f"auctioneersoftware: __APOLLO_STATE__ is not JSON: {e}") from None
    if not isinstance(state, dict) or "ROOT_QUERY" not in state:
        raise ValueError("auctioneersoftware: __APOLLO_STATE__ has no ROOT_QUERY")
    return state


def _deref(state: dict, v):
    if isinstance(v, dict) and "__ref" in v:
        return state.get(v["__ref"]) or {}
    return v


def _resolved_lot(state: dict, ref) -> dict:
    lot = dict(_deref(state, ref) or {})
    if "auction" in lot:
        lot["auction"] = _deref(state, lot["auction"]) or {}
    return lot


def _query_value(container: dict, prefix: str):
    for k, v in (container or {}).items():
        if k.startswith(prefix):
            return v
    return None


def parse_catalog(html: str) -> tuple[int, list[dict]]:
    """/auctions/<id> catalog → (lots in the whole catalog, lots on this page).
    Each lot gets ``_location`` = the auction's location. A page whose Auction
    has no ``lots({…})`` field raises: it is not a catalog."""
    state = extract_apollo_state(html)
    total, out, found = 0, [], False
    for k, v in state.items():
        if not k.startswith("Auction."):
            continue
        res = _query_value(v, "lots(")
        if isinstance(res, dict):
            found = True
            total += int(res.get("total") or 0)
            loc = _location(v.get("auction_location"))
            for r in res.get("lots") or []:
                lot = _resolved_lot(state, r)
                if not lot.get("auction_lot_id"):
                    raise ValueError(f"auctioneersoftware: catalog lists a lot that is not on the page ({r!r:.80})")
                lot.setdefault("_location", loc)
                out.append(lot)
    if not found:
        raise ValueError("auctioneersoftware: catalog page has no lots() query")
    return total, out


def parse_catalog_page(html: str) -> list[dict]:
    return parse_catalog(html)[1]


def state_code(name: str | None) -> str:
    """'Texas' → 'TX'; already-2-letter passes; unknown → ''."""
    s = (name or "").strip()
    if len(s) == 2 and s.isalpha():
        return s.upper()
    return US_STATES.get(s.lower(), "")


def _location(loc: dict | None) -> dict:
    loc = loc or {}
    st = loc.get("state")
    abbr = st.get("abbreviation") if isinstance(st, dict) else ""
    return {"city": (loc.get("city") or "").strip(),
            "state": state_code(abbr or loc.get("state_name")),
            "zip": (loc.get("zip_code") or "").strip()[:10]}


def parse_auction_index(html: str) -> dict[str, dict]:
    """/auctions page → {auction_id: {title, city, state, zip, status, end_time,
    lots, url, host}}. ``lots`` = lots visible now (None when the page does not
    say). ``url`` / ``host`` = the auction's own page; an index can list the
    auctions of an affiliate site, which live on another host."""
    state = extract_apollo_state(html)
    out: dict[str, dict] = {}
    for k, v in state.items():
        if not k.startswith("Auction.") or not v.get("auction_id"):
            continue
        out[str(v["auction_id"])] = {
            "title": (v.get("title") or "").strip(),
            **_location(v.get("auction_location")),
            "status": v.get("auction_status"),
            "end_time": v.get("end_time"),
            "lots": v.get("front_visible_lot_count"),
            "url": v.get("public_url"), "host": v.get("public_domain") or v.get("front_url"),
        }
    return out


def auction_index_total(html: str) -> int:
    state = extract_apollo_state(html)
    res = _query_value(state["ROOT_QUERY"], "auctions(")
    return int((res if isinstance(res, dict) else {}).get("total") or 0)


def _gallery(lot: dict) -> list[str]:
    urls: list[str] = []
    for img in lot.get("images") or []:
        variants = {a.get("variant"): a.get("url") for a in (img or {}).get("cached_assets") or []}
        u = variants.get("large") or variants.get("medium")
        if u and u not in urls:
            urls.append(u)
    if not urls:
        pi = lot.get("primary_image") or {}
        u = pi.get("large") or pi.get("medium") or pi.get("url")
        if u:
            urls.append(u)
    return urls


def parse_lot_page(html: str) -> dict:
    """/auctions/<a>/lot/<l> → the resolved AuctionLot dict plus
    ``_gallery`` (large CDN URLs, fallback medium) and ``_location``
    (front_lot_location, else the auction's location)."""
    state = extract_apollo_state(html)
    ref = _query_value(state["ROOT_QUERY"], "lot(")
    if ref is None:
        lots = [k for k in state if k.startswith("AuctionLot.")]
        if len(lots) != 1:
            raise ValueError("auctioneersoftware: lot page has no lot() query")
        ref = {"__ref": lots[0]}
    lot = _resolved_lot(state, ref)
    if not lot.get("auction_lot_id"):
        raise ValueError("auctioneersoftware: lot page has no AuctionLot entity")
    auction = state.get(f"Auction.{lot.get('auction_id')}") or lot.get("auction") or {}
    loc = _location(lot.get("front_lot_location"))
    if not loc["state"]:
        loc = _location(auction.get("auction_location"))
    lot["_gallery"] = _gallery(lot)
    lot["_location"] = loc
    return lot


def plain_text(lot: dict) -> str:
    raw = lot.get("description_plain")
    if not raw:
        raw = _TAG_RE.sub(" ", lot.get("description") or "")
    text = html_lib.unescape(raw).replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def derive_title(description: str | None, lot_number, fallback: str = "Auction lot") -> str:
    """First sentence of the description, ≤140 chars, never empty."""
    text = re.sub(r"\s+", " ", html_lib.unescape(_TAG_RE.sub(" ", description or ""))).strip()
    if text:
        first = _SENTENCE_END.split(text, maxsplit=1)[0].rstrip(" .;:,")
        if len(first) > TITLE_MAX:
            cut = first[:TITLE_MAX - 1]
            first = (cut.rsplit(" ", 1)[0] if " " in cut[40:] else cut).rstrip(" ,;:") + "…"
        if first:
            return first
    return f"Lot {lot_number}" if lot_number not in (None, "") else fallback


def _money(v, *, what: str, lot_id) -> float:
    if v is None or (isinstance(v, str) and not v.strip()):
        raise ValueError(f"lot {lot_id}: {what} missing")
    try:
        return us_amount(v)         # US format, finite, not negative
    except ValueError:
        raise ValueError(f"lot {lot_id}: garbled {what} {v!r}") from None


def bid_count(lot: dict) -> int:
    """The lot's bid count: a whole number ≥ 0. Missing, null, empty, negative or
    any other type raises — "no bids" is ``bid_count == 0`` and nothing else."""
    v = lot.get("bid_count")
    if isinstance(v, str) and _ID_RE.fullmatch(v):
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError(f"lot {lot.get('auction_lot_id')}: garbled bid_count {lot.get('bid_count')!r}")
    return v


def parse_price(lot: dict) -> float:
    """Winning bid when the lot has bids, else the starting bid. Missing or
    garbled raises — never a silent 0 (deals/ HARD RULE)."""
    lot_id = lot.get("auction_lot_id")
    if bid_count(lot) > 0:
        price = _money(lot.get("winning_bid_amount"), what="winning_bid_amount", lot_id=lot_id)
        if price <= 0:
            raise ValueError(f"lot {lot_id}: lot has bids but winning_bid_amount is {price}")
        return price
    return _money(lot.get("starting_bid"), what="starting_bid", lot_id=lot_id)


def end_utc(lot: dict, tz: str) -> datetime:
    """The lot's close. A time without an offset is local time in ``tz``."""
    raw = lot.get("end_time") or ""
    if not isinstance(raw, str):
        raise ValueError(f"lot {lot.get('auction_lot_id')}: garbled end_time {raw!r:.60}")
    raw = raw.strip()
    if not raw:
        raise ValueError(f"lot {lot.get('auction_lot_id')}: no end_time — "
                         "a lot without an end can't be tracked")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"lot {lot.get('auction_lot_id')}: garbled end_time {raw!r}") from None
    if dt.tzinfo:
        return dt
    try:
        return existing_wall_time(dt, ZoneInfo(tz))
    except ValueError as e:
        raise ValueError(f"lot {lot.get('auction_lot_id')}: end_time {raw!r}: {e}") from None


def _status(lot: dict) -> str:
    """'STA' = live (the token deals/tracking.py uses), 'CLO' = ended,
    'RNM' = ended with no sale (reserve not met / passed). A status that is not
    100 or 200, or a past-end flag that is not a boolean, raises: an unknown
    state is never read as "ended" (that would store an invented sale)."""
    code, past = lot.get("auction_lot_status"), lot.get("is_past_end_time")
    if isinstance(code, bool) or code not in (LIVE_LOT, ENDED_LOT):
        raise ValueError(f"lot {lot.get('auction_lot_id')}: unknown auction_lot_status {code!r:.60}")
    if past is not None and not isinstance(past, bool):
        raise ValueError(f"lot {lot.get('auction_lot_id')}: garbled is_past_end_time {past!r:.60}")
    if code == LIVE_LOT and not past:
        return "STA"
    if lot.get("is_no_sale") or lot.get("is_passed"):
        return "RNM"
    return "CLO"


def _seller(lot: dict) -> str:
    for f in lot.get("dynamic_fields") or []:
        if (f or {}).get("label") == "Seller":
            v = ((f.get("data") or {}).get("value") or "").strip()
            if v:
                return v[:200]
    c = lot.get("basic_consignor") or {}
    name = " ".join(x.strip() for x in (c.get("first_name") or "", c.get("last_name") or "") if x.strip())
    return (name or (c.get("company") or "")).strip()[:200]


def _yard_location(lot: dict, tenant: Tenant) -> dict:
    """The place of a lot on a tenant with ``yards`` (see ``Tenant.yards``)."""
    for f in lot.get("dynamic_fields") or []:
        if (f or {}).get("label") == "Location":
            yard = dict(tenant.yards).get(str((f.get("data") or {}).get("value") or "").strip())
            if yard:
                return {"city": yard[0], "state": yard[1], "zip": ""}
    own = _location(lot.get("front_lot_location"))
    return own if own["city"] else {"city": "", "state": "", "zip": ""}


def _raw(lot: dict, description: str) -> dict:
    auction = lot.get("auction") if isinstance(lot.get("auction"), dict) else {}
    cat = lot.get("category") or {}
    raw = {
        "auction_lot_id": lot.get("auction_lot_id"), "auction_id": lot.get("auction_id"),
        "lot_number": lot.get("lot_number"), "auction_title": (auction or {}).get("title"),
        "end_time": lot.get("end_time"), "original_end_time": lot.get("original_end_time"),
        "auction_lot_status": lot.get("auction_lot_status"),
        "is_past_end_time": lot.get("is_past_end_time"),
        "bid_count": lot.get("bid_count"), "winning_bid_amount": lot.get("winning_bid_amount"),
        "starting_bid": lot.get("starting_bid"), "required_bid": lot.get("required_bid"),
        "has_reserve": lot.get("has_reserve"), "reserve_met": lot.get("reserve_met"),
        "is_no_sale": lot.get("is_no_sale"), "image_count": lot.get("image_count"),
        "category": cat.get("name"), "description": description,
    }
    while len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES and raw["description"]:
        raw["description"] = raw["description"][: max(0, len(raw["description"]) - 200)]
    return raw


def card_to_lot(card: dict, locations: dict[str, dict] | None = None, *, tenant: Tenant) -> Lot:
    """One AuctionLot entity (search/catalog/lot page) → Lot. ValueError on a
    missing price or end time, and on any field of a type the parser cannot read
    (the one choke point: an odd record is a garbled lot, never a crash)."""
    try:
        return _card_to_lot(card, locations, tenant=tenant)
    except _ODD_RECORD as e:
        raise ValueError(f"{tenant.site}: unreadable lot record ({type(e).__name__}: {e})") from None


def _card_to_lot(card: dict, locations: dict[str, dict] | None = None, *, tenant: Tenant) -> Lot:
    lot_id = str(card.get("auction_lot_id") or "")
    auction_id = str(card.get("auction_id") or "")
    if not (_ID_RE.fullmatch(lot_id) and _ID_RE.fullmatch(auction_id)):
        raise ValueError(f"{tenant.site}: card without numeric ids {auction_id!r:.40}/{lot_id!r:.40}")
    native_id = f"{auction_id}/{lot_id}"
    price = parse_price(card)
    end = end_utc(card, tenant.tz)
    description = plain_text(card)
    title = "" if tenant.title_from_description else re.sub(r"\s+", " ", card.get("title") or "").strip()
    title = title or derive_title(description, card.get("lot_number"), f"{tenant.name} lot")
    own = _location(card.get("front_lot_location") or card.get("lot_location"))
    loc = card.get("_location") or (locations or {}).get(auction_id) or own
    if tenant.home_state and own["state"] and (own["city"] or own["state"] != tenant.home_state) \
            and (own["city"], own["state"]) != (loc.get("city"), loc.get("state")):   # same place: keep the ZIP
        loc = own
    if tenant.yards:
        loc = _yard_location(card, tenant)
    cat = card.get("category") or {}
    pi = card.get("primary_image") or {}
    has_reserve = bool(card.get("has_reserve"))
    bids = bid_count(card)
    status = _status(card)
    hero = pi.get("large") or pi.get("medium") or pi.get("url") or ""
    asset_id, account_id, auction_synth = synth_ids(tenant.site, native_id, ordinal=tenant.ordinal)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=title, description=description[:4000],
        native_category_id=str(cat.get("category_id") or ""),
        native_category_name=(cat.get("name") or "").strip(),
        canonical_category="other",           # → deals' own classify pass runs
        end_utc=end,
        bid_count=bids,
        opening_bid=_money(card.get("starting_bid"), what="starting_bid", lot_id=lot_id)
        if card.get("starting_bid") is not None else price,
        current_bid=price, currency_code=tenant.currency,
        high_bidder=0, has_reserve=has_reserve,
        reserve_not_met=has_reserve and card.get("reserve_met") is False,
        reserve_price=None, is_free=False,
        seller=_seller(card), city=loc.get("city", ""), state=loc.get("state", ""),
        zip=loc.get("zip", ""), lat=None, lng=None,
        hero_image_url=hero if isinstance(hero, str) else "",
        status=status, is_sold=(status == "CLO" and bids > 0),
        raw=_raw(card, description), site=tenant.site, native_id=native_id,
    )


def lot_to_snapshot(lot: dict, now: datetime | None = None, *, tenant: Tenant) -> Snapshot:
    """A parsed lot page → Snapshot (refetch). ValueError on missing price/end."""
    native_id = f"{lot.get('auction_id')}/{lot.get('auction_lot_id')}"
    ids = synth_ids(tenant.site, native_id, ordinal=tenant.ordinal)
    try:
        return Snapshot(*ids, now or datetime.now().astimezone(),
                        bid_count(lot), parse_price(lot), end_utc(lot, tenant.tz), _status(lot))
    except _ODD_RECORD as e:
        raise ValueError(f"{tenant.site}: unreadable lot record ({type(e).__name__}: {e})") from None


# ── adapter ──────────────────────────────────────────────────────────────────

class AuctioneerSoftwareAdapter:
    def __init__(self, tenant: Tenant, *, delay_s: float | None = None, session=None):
        self.tenant = tenant
        self.site = tenant.site
        self.delay_s = tenant.min_interval if delay_s is None else delay_s
        self._http = session or requests
        self._headers = {"User-Agent": tenant.user_agent, "Accept-Language": "en-US,en;q=0.9"}
        self._last_request = 0.0
        self._locations: dict[str, dict] | None = None
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id
        self.read = self.skipped = 0               # lots of the last discover(): read / garbled

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str) -> str:
        """One page. A redirect (``/auctions/<id>`` → its slug URL) is one more
        PACED request, and only to https on the tenant's own host and a path
        robots.txt allows. A refusal (401/403/429, a 200 challenge or login page)
        is a bare RuntimeError: the caller stops, nothing more is asked."""
        host = urlsplit(self.tenant.base_url).netloc
        for _ in range(MAX_REDIRECTS + 1):
            self._pace()
            r = self._http.get(url, headers=self._headers, timeout=30, allow_redirects=False)
            if r.status_code in STOP_STATUSES:
                raise RuntimeError(f"{self.site}: HTTP {r.status_code} at {url} — stopping, not bypassing")
            if r.status_code not in (301, 302, 303, 307, 308):
                r.raise_for_status()
                why = None if "__APOLLO_STATE__" in (r.text or "") else refusal_page(r.text)
                if why:
                    raise RuntimeError(f"{self.site}: {why} at {url} — stopping, not bypassing")
                return r.text
            target = urljoin(url, r.headers.get("Location") or "")
            parts = urlsplit(target)
            if (parts.scheme, parts.netloc) != ("https", host):
                raise RuntimeError(f"{self.site}: {url} redirects off the site ({target}) — not followed")
            if not robots_allowed(target):
                raise RuntimeError(f"{self.site}: {url} redirects to a disallowed path ({target}) — not followed")
            url = target
        raise RuntimeError(f"{self.site}: too many redirects at {url}")

    def locations(self) -> dict[str, dict]:
        """auction_id → index row (location, lots), read once per process from /auctions."""
        if self._locations is None:
            out: dict[str, dict] = {}
            for page in range(1, MAX_INDEX_PAGES + 1):
                html = self._get(auctions_url(self.tenant, page))
                got = parse_auction_index(html)
                total = auction_index_total(html)
                if page == 1 and total > 0 and not got:
                    raise ValueError(f"{self.site}: the index says {total} auction(s) and lists none — "
                                     "the page changed")
                new = {k: v for k, v in got.items() if k not in out}
                out.update(new)
                if not new or len(out) >= total or len(got) < AUCTIONS_PAGE_SIZE:
                    break
            else:
                print(f"[discover] {self.site}: index has more than {MAX_INDEX_PAGES} pages — "
                      f"read {len(out)} auctions, the rest is not opened", file=sys.stderr)
            self._locations = out
        return self._locations

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (watch-once runs in a
        fresh process; ids are synthesized, so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", self.site) == self.site and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    def _lots(self, cards, locations, seen: set[str], end_before) -> Iterator[Lot]:
        """Cards → Lots: each lot once, a bad lot skipped out loud, every lot remembered."""
        for card in cards:
            lid = str(card["auction_lot_id"])[:40]
            if lid in seen:
                continue
            seen.add(lid)
            try:
                lot = card_to_lot(card, locations, tenant=self.tenant)
            except ValueError as e:
                self.skipped += 1
                print(f"[discover] skipping bad {self.site} lot {lid}: {e}", file=sys.stderr)
                continue
            self.read += 1
            self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
            if end_before is not None and lot.end_utc >= end_before:
                continue
            yield lot

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None,
                 max_auctions: int = MAX_AUCTIONS, max_lot_pages: int = MAX_LOT_PAGES,
                 **kw) -> Iterator[Lot]:
        """Bounded catalog walk — see the module docstring for the request cost.
        ``search_text`` filters title + description here (the site's own search
        is disallowed by robots.txt)."""
        needle = (search_text or "").strip().lower()
        host = urlsplit(self.tenant.base_url).netloc
        self.read = self.skipped = 0
        index = self.locations()
        seen: set[str] = set()
        opened = 0
        for auction_id in sorted(index, key=lambda a: index[a].get("end_time") or ""):
            row = index[auction_id]
            if row.get("lots") == 0:
                continue                    # listed, no lots published yet
            if row.get("host") not in (None, "", host):
                print(f"[discover] {self.site}: auction {auction_id} is on {row['host']} — "
                      "another site, not opened", file=sys.stderr)
                continue
            if not _ID_RE.fullmatch(auction_id):
                print(f"[discover] {self.site}: auction id {auction_id!r:.40} is not a number — not opened",
                      file=sys.stderr)
                continue
            if opened >= max_auctions:
                break
            opened += 1
            got = 0
            # the index's own (slug) URL when it has one: /auctions/<id> costs a 301 first.
            # Only an /auctions/<id>[-slug] page on this host: never /api, never a search URL.
            own = own_catalog_url(self.tenant, auction_id, row.get("url"))
            for page in range(1, max(1, max_lot_pages) + 1):
                url = f"{own}?page={page}" if own and page > 1 else own or catalog_url(self.tenant, auction_id, page)
                total, cards = parse_catalog(self._get(url))
                if page == 1 and total > 0 and not cards:
                    raise ValueError(f"{self.site}: catalog {auction_id} says {total} lot(s) and lists none — "
                                     "the page changed")
                got += len(cards)
                for lot in self._lots(cards, index, seen, end_before):
                    if needle and needle not in f"{lot.title} {lot.description}".lower():
                        continue
                    yield lot
                if not cards or got >= total:
                    break
        if self.skipped and not self.read:
            raise ValueError(f"{self.site}: every lot read was garbled ({self.skipped} skipped, 0 kept) — "
                             "the site changed")

    def fetch_lot(self, native_id: str) -> dict:
        return parse_lot_page(self._get(lot_url(self.tenant, native_id)))

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        found: dict[str, Snapshot] = {}
        for k in {lot_key(*k) for k in keys}:
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = lot_to_snapshot(self.fetch_lot(native_id), tenant=self.tenant)
            except ValueError as e:
                print(f"[refetch] skipping {self.site} {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = lot pulled; leave it to the watcher
                print(f"[refetch] {self.site} {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        native_id = self._native_by_key.get(lot_key(asset_id, account_id, 0))
        if not native_id:
            return []
        try:
            return self.fetch_lot(native_id)["_gallery"]
        except RuntimeError:
            raise                                  # 403/429: stop the run, never bypass
        except Exception as e:
            print(f"[gallery] {self.site} fetch failed for {native_id}: {e}", file=sys.stderr)
            return []
