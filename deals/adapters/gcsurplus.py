"""GCSurplus (gcsurplus.ca) adapter — the Government of Canada's surplus sales.

One seller (Public Services and Procurement Canada sells for every federal
department), lots in every province, every price in Canadian dollars. The
pages are server-rendered HTML (ColdFusion/Lucee); we parse the HTML and
nothing else. English pages only (``mn-eng.cfm``): a page that does not say
``<html lang="en">`` is refused, so a French page (``16 h 45``, ``décembre``)
is never read as English.

Legal record: tests/deals/fixtures/gcsurplus/SOURCE.md. The site has no
robots.txt (HTTP 404) and its terms hold no clause on automated access. They
DO hold a Crown-copyright clause on commercial reproduction — an operator
decision, so the site is registered ``enabled=False`` and ``archive=False``
(no copies of photos). Logged-out, plain ``requests``, one request per
``DELAY_S`` seconds; a 403/429 stops the run (never bypassed).

Pages used:
  * ``mn-eng.cfm?snc=wfsav&sc=ach-shop&vndsld=0&…&saleType=OB&rpp=25`` — open
    bidding lots, 25 per page, closing soonest first. ``hpcs=<code>`` narrows
    to one commodity (7100 = office and household furniture). Every next page
    comes from the page's own "Next" link.
  * ``mn-eng.cfm?snc=wfsav&sc=enc-bid&scn=<sale>&lcn=<lot>&lct=L&…`` — one
    lot. The short form of this link (without ``str``/``lotnf``/``frmsr``/
    ``sf``/``saleType``) answers the site's error page, so ``lot_url`` always
    builds the long form the listing itself links to. Still served right after
    the close ("Sale is now closed"), with the last bid.
  * ``…&vndsld=1`` — the sold list ("Sold For (CAD)"). ``parse_sold_rows``
    reads it; nothing calls it yet.

Sale types: only "Open Bidding" rows become lots. "Buy Now" is a fixed-price
shelf with no close time. "Closed Bid" is a sealed bid: the price is hidden
until the close and ``Lot.current_bid`` has no honest value for that, so those
rows are never emitted (the list was empty on the probe day, so there is no
sample either). ``discover`` asks for ``saleType=OB``; any other row that
still shows up raises in ``row_to_lot`` and is skipped with a log line.

BOUND on discover: ``max_pages`` listing pages (25 lots each). The registry
budget is 4 pages = the 100 lots that close soonest. The whole open-bid list
was 703 lots = 29 pages on 2026-12-30.

Ids: native_id = ``"<scn>/<lcn>"`` (sale number / lot number, the two ids of
the lot link); the legacy trio is ``models.synth_ids("gcsurplus", native_id,
ordinal=23)`` → account_id = -23.

Times: the site prints every close in ONE zone, Eastern time, wherever the lot
is, and names no zone ("30-December-2026 @ 4:45 p.m."). Proof in the tests:
the page's own countdown and the lot page's server clock. ``parse_site_time``
reads the stamp in ``America/Toronto`` (EST/EDT by date) — never as UTC. A bid
in the last minute moves the close by two minutes (soft close).

Bid count: no page shows it. A lot with a bid date gets ``bid_count=1`` (a
lower bound, ``raw["bid_count_exact"]=False``); a lot without one gets 0.

Price: "Current Bid (CAD)" when the lot has a bid, else "Minimum bid". The
label must say CAD. Missing or garbled raises ValueError — never a silent 0.
A decimal comma ("15,00 $") is garbled.

Location: "City,PR" on every row. The province code goes in ``Lot.state``,
as the GovDeals sweep already does for its Canadian rows ("ON", "BC").

Errors (the vocabulary is in ``deals/adapters/base.py``): a bare ``RuntimeError``
= blocked (401/403/429, any redirect — the adapter asks the host the site itself
redirects to —, a 200 challenge or login page) and the run stops at that
request; ``ValueError`` out of ``discover`` or a page parser = the site changed
(no listing markup, a page cut off before ``</html>``, "N records" with no row
or a row we cannot read, a next link off the listing, every lot garbled); one
garbled lot is a ``ValueError`` inside ``row_to_lot`` that ``discover`` prints
and skips.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

import requests

from deals.adapters.base import existing_wall_time, refusal_page
from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "gcsurplus"
ORDINAL = 23                    # permanent — feeds synth_ids account_id = -23
BASE_URL = "https://gcsurplus.ca"    # www. answers a redirect to this host
CURRENCY = "CAD"
SITE_TZ = "America/Toronto"     # one zone for every lot (see the module docstring)
DELAY_S = 3.0                   # no robots.txt, so no Crawl-delay; floor is 3 s
STOP_STATUSES = (401, 403, 429)
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: names no operator and no project
_HEADERS = {"User-Agent": UA, "Accept-Language": "en-CA,en;q=0.9"}

PER_PAGE = 25                   # the site offers 10 or 25
OPEN_BIDDING = "Open Bidding"
OTHER_SALE_TYPES = frozenset({"Buy Now", "Closed Bid"})   # known, never emitted: not a garbled lot
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
SELLER = "GCSurplus"

PROVINCES = frozenset({"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"})
_MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), start=1)}

_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r'<tr>\s*<td headers="itemInfo".*?</tr>', re.S)
_ROW_START = '<td headers="itemInfo"'
_ID_RE = re.compile(r"[0-9]+")                          # ASCII digits only
# the markup of the three pages we ask for: a page with one of them is not a refusal
_OWN_MARKUP_RE = re.compile(r'records\s*</h2>|id="currentBid"|An error has occured')
_ODD_RECORD = (AttributeError, TypeError, KeyError, IndexError, OverflowError)
_PAIR_RE = re.compile(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", re.S)
_TIME_RE = re.compile(r"(\d{1,2})-([A-Za-z]+)-(\d{4}) @ (\d{1,2}):(\d{2})(?::\d{2})? ([ap])\.m\.", re.A)
_MONEY_RE = re.compile(r"\$\s?((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})", re.A)   # re.A: ASCII digits only
_POSTAL_RE = re.compile(r"\b([A-Z]\d[A-Z])\s*(\d[A-Z]\d)\b")


# ── URLs ─────────────────────────────────────────────────────────────────────

def listing_url(category: str = "") -> str:
    """Open-bidding lots, closing soonest first. ``category`` = a commodity code."""
    if not re.fullmatch(r"\d*", category or ""):
        raise ValueError(f"gcsurplus: bad commodity code {category!r}")
    return (f"{BASE_URL}/mn-eng.cfm?snc=wfsav&sc=ach-shop&vndsld=0&sf=ferm-clos&so=ASC"
            f"&saleType=OB&hpcs={category or ''}&str=1&sr=1&rpp={PER_PAGE}")


def lot_url(native_id: str) -> str:
    """native_id "<scn>/<lcn>" → the public lot page (the long form; the short
    one answers the site's error page)."""
    scn, _, lcn = str(native_id).partition("/")
    if not (_ID_RE.fullmatch(scn) and _ID_RE.fullmatch(lcn)):
        raise ValueError(f"gcsurplus: bad native_id {native_id!r}")
    return (f"{BASE_URL}/mn-eng.cfm?snc=wfsav&sc=enc-bid&scn={scn}&lcn={lcn}&lct=L"
            "&srchtype=&lci=&str=1&lotnf=1&frmsr=1&sf=ferm-clos&saleType=A")


def _absolute(href: str) -> str:
    return urllib.parse.urljoin(BASE_URL + "/", html_lib.unescape(href))


# ── pure parsing ─────────────────────────────────────────────────────────────

def _text(fragment: str | None) -> str:
    s = html_lib.unescape(_TAG_RE.sub(" ", fragment or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _first(pattern: str, text: str, flags: int = re.S) -> str | None:
    m = re.search(pattern, text, flags)
    return m.group(1) if m else None


def _require_english(html: str, what: str) -> None:
    if not re.search(r'<html\b[^>]*\blang="en"', html or ""):
        raise ValueError(f"gcsurplus: {what} is not the English page")


def _require_whole(html: str, what: str) -> None:
    """Every page of the site ends with ``</html>``. One that does not was cut off
    on the way: its rows and its "Next" link cannot be trusted."""
    if not re.search(r"</html>\s*\Z", html or ""):
        raise ValueError(f"gcsurplus: {what} is cut off (no closing </html>)")


def parse_site_time(stamp: str, *, what: str = "") -> datetime:
    """"30-December-2026 @ 4:45 p.m." (Eastern, no zone printed) → aware UTC.
    Anything else — a French stamp, a 24-hour time, no time — raises."""
    m = _TIME_RE.fullmatch((stamp or "").strip())
    month = _MONTHS.get(m.group(2).lower()) if m else None
    if not month or not 1 <= int(m.group(4)) <= 12:
        raise ValueError(f"gcsurplus {what}: garbled close time {stamp!r}")
    hour = int(m.group(4)) % 12 + (12 if m.group(6) == "p" else 0)
    try:
        naive = datetime(int(m.group(3)), month, int(m.group(1)), hour, int(m.group(5)))
    except ValueError:
        raise ValueError(f"gcsurplus {what}: garbled close time {stamp!r}") from None
    try:
        return existing_wall_time(naive, ZoneInfo(SITE_TZ)).astimezone(timezone.utc)
    except ValueError as e:
        raise ValueError(f"gcsurplus {what}: close time {stamp!r}: {e}") from None


def parse_money(v, *, what: str, lot_id) -> float:
    """"$1,025.00" / "$ 15.00" → float. English format only: a decimal comma,
    a missing "$" or a missing cent part raises."""
    if v is None or not str(v).strip():
        raise ValueError(f"gcsurplus {lot_id}: {what} missing")
    m = _MONEY_RE.fullmatch(str(v).strip())
    if not m:
        raise ValueError(f"gcsurplus {lot_id}: garbled {what} {v!r}")
    return float(m.group(1).replace(",", ""))


def parse_price(rec: dict) -> float:
    """Current bid when the lot has a bid, else the minimum bid. Missing or
    garbled raises — never a silent 0 (deals/ HARD RULE). The label must say CAD."""
    lot_id = rec.get("native_id")
    if rec.get("currency") != CURRENCY:
        raise ValueError(f"gcsurplus {lot_id}: price label says {rec.get('currency') or 'no currency'!r}, not CAD")
    if rec.get("has_bid"):
        return parse_money(rec.get("current_bid_text"), what="current bid", lot_id=lot_id)
    return parse_money(rec.get("min_bid_text"), what="minimum bid", lot_id=lot_id)


def _location(s: str | None) -> dict:
    """'Edmonton,AB' or 'Winnipeg, MB' → city + province code ('' when unknown)."""
    city, _, prov = _text(s).rpartition(",")
    prov = prov.strip().upper()
    if not city or prov not in PROVINCES:
        return {"city": "", "state": ""}
    return {"city": city.strip(), "state": prov}


def _commodity(s: str) -> tuple[str, str]:
    """'7100 - Office furniture…' → ('7100', 'Office furniture…')."""
    m = re.fullmatch(r"(\d+)\s*-\s*(.*)", s or "")
    return (m.group(1), m.group(2).strip()) if m else ("", s or "")


def _pairs(fragment: str) -> dict[str, str]:
    """The <dt>label</dt><dd>value</dd> pairs of a block; the first one wins."""
    out: dict[str, str] = {}
    for dt, dd in _PAIR_RE.findall(fragment):
        out.setdefault(_text(dt).rstrip(" :"), dd)
    return out


def _parse_row(row: str) -> dict | None:
    lcn = _first(r"lcn=([0-9]+)", row)
    if not lcn:
        return None
    pairs = _pairs(row)
    cat_id, cat = _commodity(_text(pairs.get("Commodity")))
    scn = _first(r"scn=([0-9]+)", row) or ""
    image = _first(r'<img[^>]*\bsrc="(/[^/"][^"]*)"', row)    # a path on this host, never "//other.host/…"
    return {
        "scn": scn, "lcn": lcn, "native_id": f"{scn}/{lcn}" if scn else "",
        "title": _text(_first(r'<a href="[^"]*">(.*?)<span class="hideIt">', row)),
        "kind": _text(pairs.get("")),                    # the label cell holds only an icon
        "currency": _first(r"Current Bid \((\w+)\)", row) or "",
        "current_bid_text": _first(rf'id="currentBidId-{lcn}">([^<]*)<', row),
        "min_bid_text": _text(pairs.get("Minimum bid")) or None,
        "has_bid": f'id="bidDateId-{lcn}"' in row,
        "closing": _text(pairs.get("Closing")),
        "posted": _text(pairs.get("Posted")),
        "sale_account": _text(pairs.get("Sale account")),
        "shipping": "Shipping" in pairs,
        "category_id": cat_id, "category": cat,
        **_location(pairs.get("Location")),
        "image": _absolute(image) if image else "",
        "closed": False,
        "_pairs": pairs,
    }


def parse_listing(html: str) -> dict:
    """A result page → {total, rows, next_url}. A page without the
    "N records" heading is a block page, the error page or a redesign — it
    raises, it is never an empty result. So does a page that is cut off, one
    that says "N records" and holds no row, and one with a row we cannot read."""
    _require_english(html, "listing page")
    total = _first(r"-\s*([0-9,]+)\s+records\s*</h2>", html)
    if total is None:
        raise ValueError("gcsurplus: listing page has no listing markup")
    _require_whole(html, "listing page")
    total = int(total.replace(",", ""))
    rows = [r for r in map(_parse_row, _ROW_RE.findall(html)) if r]
    if len(rows) != html.count(_ROW_START) or (total > 0 and not rows):
        raise ValueError(f"gcsurplus: listing page says {total} records and holds {html.count(_ROW_START)} "
                         f"row(s), {len(rows)} readable — the page changed")
    for r in rows:
        r.pop("_pairs")
    href = _first(r'<li class="next\s*">\s*<a href="([^"]+)"', html)
    next_url = _absolute(href) if href else None
    if next_url:                # our own host, https, the English listing — nothing else is followed
        parts = urllib.parse.urlsplit(next_url)
        if f"{parts.scheme}://{parts.netloc}" != BASE_URL or parts.path != "/mn-eng.cfm" or not parts.query:
            raise ValueError(f"gcsurplus: next page link leaves the English listing: {next_url!r:.200}")
    return {"total": total, "rows": rows, "next_url": next_url}


def parse_sold_rows(html: str) -> list[dict]:
    """The sold list (``vndsld=1``) → [{lcn, title, price, currency,
    in_progress, sold_on, category_id, city, state}]. "In Progress ( $16.00 )"
    = closed today, sale not final yet. The list gives a sold DATE, no time."""
    _require_english(html, "sold page")
    out = []
    for row in _ROW_RE.findall(html):
        rec = _parse_row(row)
        if not rec:
            continue
        pairs = rec["_pairs"]
        sold = _text(pairs.get(f"Sold For ({CURRENCY})"))
        m = re.fullmatch(r"(In Progress \( )?(\$[\d,.]+)(?(1) \))", sold)
        if not m:
            raise ValueError(f"gcsurplus sold lot {rec['lcn']}: garbled sold price {sold!r}")
        d = re.fullmatch(r"(\d{1,2})-([A-Za-z]+)-(\d{4})", _text(pairs.get("Sold On")))
        if not d or d.group(2).lower() not in _MONTHS:
            raise ValueError(f"gcsurplus sold lot {rec['lcn']}: garbled sold date")
        out.append({
            "lcn": rec["lcn"], "title": rec["title"],
            "price": parse_money(m.group(2), what="sold price", lot_id=rec["lcn"]), "currency": CURRENCY,
            "in_progress": bool(m.group(1)),
            "sold_on": f"{d.group(3)}-{_MONTHS[d.group(2).lower()]:02d}-{int(d.group(1)):02d}",
            "category_id": rec["category_id"], "city": rec["city"], "state": rec["state"],
        })
    return out


def parse_lot_page(html: str) -> dict:
    """One lot page → a record with the description, quantity, postal code and
    ``_gallery``. The page names no commodity, so the category stays empty."""
    _require_english(html, "lot page")
    if "An error has occured" in html:
        raise ValueError("gcsurplus: the site answered its error page")
    scn = _first(r'name="scn" value="([0-9]+)"', html)
    lcn = _first(r'name="lcn" value="([0-9]+)"', html)
    if not scn or not lcn or 'id="currentBid"' not in html:
        raise ValueError("gcsurplus: lot page has no lot markup")
    _require_whole(html, "lot page")
    kind = _text(_first(r'<h2 class="panel-title">\s*(Open Bid|Buy Now|Closed Bid)\s*</h2>', html))
    asset = _text(_first(r"Location of asset\(s\):\s*</dt>\s*<dd[^>]*>(.*?)<div", html))
    postal = _POSTAL_RE.search(asset)
    gallery = []
    for href in re.findall(r'<a href="(/(?:ic-ci/images|lotImages)/[^"]+)"', html):
        if _absolute(href) not in gallery:
            gallery.append(_absolute(href))
    return {
        "scn": scn, "lcn": lcn, "native_id": f"{scn}/{lcn}",
        "title": _text(_first(r'<div class="col-sp-12 fontSize120 blueBold bPad10">(.*?)</div>', html)),
        "kind": OPEN_BIDDING if kind == "Open Bid" else kind,
        "currency": _first(r"Current Bid \((\w+)\)", html) or "",
        "current_bid_text": _first(r'id="currentBid"[^>]*>([^<]*)<', html),
        "min_bid_text": _text(_first(r'<dt class="shortLot">\s*Minimum bid:\s*</dt>\s*<dd[^>]*>(.*?)</dd>', html)) or None,
        "has_bid": bool(re.search(r"\d{1,2}-[A-Za-z]+-\d{4}", _first(r'id="openBidDt">(.*?)</span>', html) or "")),
        "closing": _text(_first(r'id="closingDateId">(.*?)</span>', html)),
        "posted": "", "sale_account": _text(_first(r"Sale / Lot :\s*</dt>\s*<dd[^>]*>(.*?)</dd>", html)),
        "shipping": "GoToShipping" in html,
        "category_id": "", "category": "",
        **_location(_first(r"Location :\s*</dt>\s*<dd[^>]*>(.*?)</dd>", html)),
        "zip": f"{postal.group(1)} {postal.group(2)}" if postal else "",
        "image": gallery[0] if gallery else "",
        "closed": "closed" in _text(_first(r'id="timeRemaining"[^>]*>(.*?)</span>', html)).lower(),
        "quantity": _text(_first(r"Quantity:\s*</dt>\s*<dd[^>]*>(.*?)</dd>", html)),
        "description": _text(_first(r'id="itemCmntId">(.*?)</dd>', html)),
        "_gallery": gallery,
    }


def _end_utc(rec: dict) -> datetime:
    return parse_site_time(rec.get("closing") or "", what=rec.get("native_id") or "")


def _raw(rec: dict) -> dict:
    raw = {k: rec.get(k) for k in (
        "scn", "lcn", "sale_account", "kind", "currency", "current_bid_text", "min_bid_text",
        "closing", "posted", "shipping", "closed", "quantity")}
    raw["bid_count_exact"] = False
    raw["description"] = rec.get("description") or ""
    while len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES and raw["description"]:
        raw["description"] = raw["description"][: max(0, len(raw["description"]) - 200)]
    return raw


def row_to_lot(rec: dict) -> Lot:
    """One listing row or lot page → Lot. ValueError on a row that is not an
    open-bidding lot, on a missing price, title or close time, and on any field
    of a type the parser cannot read (the one choke point)."""
    try:
        return _row_to_lot(rec)
    except _ODD_RECORD as e:
        raise ValueError(f"gcsurplus: unreadable lot record ({type(e).__name__}: {e})") from None


def _row_to_lot(rec: dict) -> Lot:
    native_id = rec.get("native_id") or ""
    if not native_id:
        raise ValueError("gcsurplus: record without ids")
    if rec.get("kind") != OPEN_BIDDING:
        raise ValueError(f"gcsurplus {native_id}: sale type {rec.get('kind')!r} is not {OPEN_BIDDING}")
    price = parse_price(rec)
    end_utc = _end_utc(rec)
    title = (rec.get("title") or "").strip()
    if not title:
        raise ValueError(f"gcsurplus {native_id}: no title")
    bids = 1 if rec.get("has_bid") else 0             # a lower bound: no page shows the count
    opening = parse_money(rec["min_bid_text"], what="minimum bid", lot_id=native_id) \
        if rec.get("min_bid_text") else price         # a list row with a bid hides the minimum
    closed = bool(rec.get("closed"))
    asset_id, account_id, auction_synth = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=title[:300], description=(rec.get("description") or "")[:4000],
        native_category_id=rec.get("category_id") or "",
        native_category_name=rec.get("category") or "",
        canonical_category="other",
        end_utc=end_utc, bid_count=bids,
        opening_bid=opening, current_bid=price, currency_code=CURRENCY,
        high_bidder=0,
        has_reserve=False, reserve_not_met=False, reserve_price=None, is_free=False,
        seller=SELLER,
        city=rec.get("city", ""), state=rec.get("state", ""), zip=rec.get("zip", ""),
        lat=None, lng=None,
        hero_image_url=rec.get("image") or "",
        status="CLO" if closed else "STA", is_sold=closed and bids > 0,
        raw=_raw(rec), site=SITE, native_id=native_id,
    )


def lot_to_snapshot(rec: dict, now: datetime | None = None) -> Snapshot:
    """A parsed lot page → Snapshot (refetch). ValueError on missing price/end."""
    lot = row_to_lot(rec)
    return Snapshot(lot.asset_id, lot.account_id, lot.auction_id, now or datetime.now().astimezone(),
                    lot.bid_count, lot.current_bid, lot.end_utc, lot.status)


# ── adapter ──────────────────────────────────────────────────────────────────

class GcSurplusAdapter:
    site = SITE

    def __init__(self, *, delay_s: float = DELAY_S, session=None):
        self.delay_s = max(3.0, delay_s) if session is None else delay_s
        self._http = session or requests
        self._last_request = 0.0
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id
        self.read = self.skipped = 0               # lots of the last discover(): read / garbled

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str) -> str:
        """One page. The adapter asks the host the site itself redirects to, so a
        3xx is a refusal: it is not followed (the HTTP client would follow it at
        once, with no pace, to any host). A refusal (401/403/429, a redirect, a
        200 challenge or login page) is a bare RuntimeError: the caller stops."""
        self._pace()
        r = self._http.get(url, headers=_HEADERS, timeout=30, allow_redirects=False)
        if r.status_code in STOP_STATUSES or 300 <= r.status_code < 400:
            raise RuntimeError(f"gcsurplus: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        why = None if _OWN_MARKUP_RE.search(r.text or "") else refusal_page(r.text)
        if why:
            raise RuntimeError(f"gcsurplus: {why} at {url} — stopping, not bypassing")
        return r.text

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (watch-once runs in a
        fresh process; ids are synthesized, so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", SITE) == SITE and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None, **kw) -> Iterator[Lot]:
        """Open-bidding lots, closing soonest first, ``max_pages`` pages of 25.
        ``category_ids`` = one commodity code; ``search_text`` is not used."""
        seen: set[str] = set()
        self.read = self.skipped = 0
        url = listing_url(category_ids)
        for _ in range(max(1, max_pages)):
            page = parse_listing(self._get(url))
            for rec in page["rows"]:
                nid = rec["native_id"] or rec["lcn"]
                if nid in seen:
                    continue
                seen.add(nid)
                try:
                    lot = row_to_lot(rec)
                except ValueError as e:
                    self.skipped += rec.get("kind") not in OTHER_SALE_TYPES
                    print(f"[discover] skipping bad gcsurplus lot {nid}: {e}", file=sys.stderr)
                    continue
                self.read += 1
                self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                if end_before is not None and lot.end_utc >= end_before:
                    continue
                yield lot
            url = page["next_url"]
            if not url:
                break
        if self.skipped and not self.read:
            raise ValueError(f"gcsurplus: every lot read was garbled ({self.skipped} skipped, 0 kept) — "
                             "the site changed")

    def fetch_lot(self, native_id: str) -> dict:
        return parse_lot_page(self._get(lot_url(native_id)))

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        found: dict[str, Snapshot] = {}
        for k in {lot_key(*k) for k in keys}:
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = lot_to_snapshot(self.fetch_lot(native_id))
            except ValueError as e:
                print(f"[refetch] skipping gcsurplus {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = lot pulled; leave it to the watcher
                print(f"[refetch] gcsurplus {native_id}: {e}", file=sys.stderr)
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
            print(f"[gallery] gcsurplus fetch failed for {native_id}: {e}", file=sys.stderr)
            return []
