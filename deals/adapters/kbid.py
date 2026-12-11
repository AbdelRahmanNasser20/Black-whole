"""K-BID (k-bid.com) adapter.

K-BID is a venue for independent auctioneers (Minnesota and nearby states).
Each auction has its own seller, location and buyer's premium. The pages are
server-rendered HTML; we parse the HTML and nothing else.

robots.txt (2026-12-10): ``User-agent: *`` / ``Disallow:`` (nothing blocked),
no Crawl-delay. Website Terms (/terms) hold no clause on automated access.
Logged-out, plain ``requests``, one request per ``DELAY_S`` seconds; a
403/429 stops the run (never bypassed).

Pages used:
  * ``/auction/list`` — open auctions, 50 per page, closing soonest first.
  * ``/auction/<auction_id>`` — the auction's lot cards, 50 per page, plus the
    seller ("Independent Auctioneer") and the auction address.
  * ``/auction/search?search=submit&search_phrase_inline=<term>&search=Search``
    — lot cards from every open auction; each card names its auction, seller
    and "City, ST".
  * ``/auction/<auction_id>/item/<lot_number>`` — one lot: exact bid count,
    description, gallery, buyer's premium. Still served after the lot closes,
    so ``refetch`` reads the real final price.
  Every next page comes from the page's own "Next" link.

BOUND on discover (keyword args):
  * no ``search_text``: ``max_auctions`` (default 3) auction pages are opened,
    ``max_lot_pages`` (default 2) pages each → at most ~100 lots per auction.
    Default cost = 1 list page + 3 x 2 auction pages = 7 requests.
  * with ``search_text`` (or ``terms`` on the adapter): ``max_search_pages``
    (default 5) pages per term.
  ``max_pages`` (the CLI's flag) caps the auction-list pages and never raises
  the other caps.

Ids: native_id = ``"<auction_id>/<lot_number>"`` (the two parts of the lot
URL; lot numbers look like ``0B`` or ``1257``); the legacy trio is
``models.synth_ids("kbid", native_id, ordinal=12)`` → account_id = -12.

Times: every close time on the site carries its zone ("06:00 pm CST", and the
cards add ``title="-06:00 UTC"``). ``parse_close`` uses the stated offset and
raises when none is stated — a naive time is never read as UTC. A card of an
auction that closes within a day says "Today 06:16 pm CST" (no date): the
date is then today's date in the site's zone at parse time. The time is when
the lot BEGINS closing; a bid in the last 3 minutes extends it.

Bid count: cards do not show it. A card with a high bidder gets
``bid_count=1`` (a lower bound, ``raw["bid_count_exact"]=False``); a card
with "Be the First to Bid" gets 0. The lot page states the real count
("5 Bid(s)") and ``refetch`` uses that.

Price: "Current Bid" when the lot has a bid, else "Next Required Bid" (the
opening bid — the site shows $0.00 as current). Missing or garbled raises
ValueError — never a silent 0.
"""
from __future__ import annotations

import html as html_lib
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Iterator

import requests

from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "kbid"
ORDINAL = 12                    # permanent — feeds synth_ids account_id = -12
BASE_URL = "https://www.k-bid.com"
DELAY_S = 3.0                   # robots.txt has no Crawl-delay; floor is 2 s
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: names no operator and no project
_HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}

MAX_AUCTIONS = 3                # auction pages opened per discover()
MAX_LOT_PAGES = 2               # lot-list pages per auction (50 lots each)
MAX_SEARCH_PAGES = 5            # result pages per search term
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)

# Abbreviation → UTC offset in hours. Fixed offsets, so CST/CDT are exact.
TZ_OFFSETS = {"EST": -5, "EDT": -4, "CST": -6, "CDT": -5,
              "MST": -7, "MDT": -6, "PST": -8, "PDT": -7}

_TAG_RE = re.compile(r"<[^>]+>")
_CARD_START = re.compile(r'<h4 id="itemTitle(\d+)"')
_NEXT_RE = re.compile(r'<li class="next">\s*<a href="([^"]+)"')
_ADDR_RE = re.compile(r"([^,]+),\s*([A-Za-z]{2})\s+(\d{5})(?:-\d{4})?\s*$")
_CITY_ST_RE = re.compile(r"^\s*([^,<|]+),\s*([A-Za-z]{2})\s*$")


# ── URLs ─────────────────────────────────────────────────────────────────────

def auction_list_url() -> str:
    return f"{BASE_URL}/auction/list"


def auction_url(auction_id) -> str:
    return f"{BASE_URL}/auction/{auction_id}"


def search_url(term: str) -> str:
    q = urllib.parse.urlencode({"search": "submit", "search_phrase_inline": term})
    return f"{BASE_URL}/auction/search?{q}&search=Search"


def lot_url(native_id: str) -> str:
    """native_id "<auction_id>/<lot_number>" → the public lot page."""
    auction_id, _, lot_number = str(native_id).partition("/")
    if not (auction_id.isdigit() and lot_number):
        raise ValueError(f"kbid: bad native_id {native_id!r}")
    return f"{BASE_URL}/auction/{auction_id}/item/{urllib.parse.quote(lot_number, safe='')}"


def _absolute(href: str) -> str:
    return urllib.parse.urljoin(BASE_URL + "/", html_lib.unescape(href))


# ── pure parsing ─────────────────────────────────────────────────────────────

def _text(fragment: str | None) -> str:
    s = html_lib.unescape(_TAG_RE.sub(" ", fragment or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _first(pattern: str, text: str, flags: int = re.S) -> str | None:
    m = re.search(pattern, text, flags)
    return m.group(1) if m else None


def next_page_url(html: str) -> str | None:
    href = _first(_NEXT_RE.pattern, html)
    return _absolute(href) if href else None


def parse_close(date_s: str, time_s: str, abbr: str = "", offset: str = "", *,
                now: datetime | None = None, what="") -> datetime:
    """A stated local close time → aware UTC datetime.

    date_s is "12/16/2026" (cards), "Dec 16, 2026" (lot page), or the words
    "Today" / "Tomorrow" (cards of an auction that closes within a day);
    time_s is "06:00 pm" or "6:00pm". The zone is the card's ``-06:00`` offset
    when present, else the abbreviation. No zone → ValueError (never UTC by
    guess). "Today" is the date at ``now`` (default: this moment) IN THE
    SITE'S ZONE, so parse a page right after its fetch.
    """
    stamp = date_s.strip() + " " + "".join(time_s.split()).lower()
    m = re.fullmatch(r"([+-])(\d\d):(\d\d)", (offset or "").strip())
    if m:
        delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        delta = -delta if m.group(1) == "-" else delta
    elif (abbr or "").strip().upper() in TZ_OFFSETS:
        delta = timedelta(hours=TZ_OFFSETS[abbr.strip().upper()])
    else:
        raise ValueError(f"kbid {what}: close time {stamp!r} has no known time zone "
                         f"(offset {offset!r}, zone {abbr!r})")
    tz = timezone(delta)
    word = date_s.strip().lower()
    if word in ("today", "tomorrow"):
        if now is not None and now.tzinfo is None:
            raise ValueError("kbid: parse_close needs an aware `now`")
        day = (now or datetime.now(timezone.utc)).astimezone(tz).date()
        day += timedelta(days=1 if word == "tomorrow" else 0)
        stamp = day.strftime("%m/%d/%Y") + " " + "".join(time_s.split()).lower()
    naive = None
    for fmt in ("%m/%d/%Y %I:%M%p", "%b %d, %Y %I:%M%p"):
        try:
            naive = datetime.strptime(stamp, fmt)
            break
        except ValueError:
            continue
    if naive is None:
        raise ValueError(f"kbid {what}: garbled close time {stamp!r}")
    return naive.replace(tzinfo=tz).astimezone(timezone.utc)


def _money(v, *, what: str, lot_id) -> float:
    if v is None or not str(v).strip():
        raise ValueError(f"kbid {lot_id}: {what} missing")
    try:
        f = float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        raise ValueError(f"kbid {lot_id}: garbled {what} {v!r}") from None
    if f < 0:
        raise ValueError(f"kbid {lot_id}: negative {what} {v!r}")
    return f


def parse_price(rec: dict) -> float:
    """Current bid when the lot has a bid, else the next required (opening)
    bid. Missing or garbled raises — never a silent 0 (deals/ HARD RULE)."""
    lot_id = rec.get("native_id") or rec.get("item_id")
    if int(rec.get("bid_count") or 0) > 0:
        return _money(rec.get("current_bid_text"), what="current bid", lot_id=lot_id)
    return _money(rec.get("next_bid_text"), what="next required bid", lot_id=lot_id)


def _location(address: str | None) -> dict:
    """'7101 York Ave S Suite 150, Edina, MN 55435' or 'Savage, MN' → parts."""
    s = _text(address)
    m = _ADDR_RE.search(s)
    if m:
        return {"city": m.group(1).strip(), "state": m.group(2).upper(), "zip": m.group(3)}
    m = _CITY_ST_RE.match(s)
    if m:
        return {"city": m.group(1).strip(), "state": m.group(2).upper(), "zip": ""}
    return {"city": "", "state": "", "zip": ""}


def _reserve(chunk: str) -> str:
    """'' (no reserve shown), 'not_met' or 'met'."""
    label = _text(_first(r'id="lot_reserve_met_[^"]*"[^>]*>\s*<h3>([^<]*)', chunk))
    if not label:
        return ""
    return "not_met" if "not met" in label.lower() else "met"


def _status(rec: dict) -> str:
    """'STA' = live (the token deals/tracking.py uses), 'CLO' = closed,
    'RNM' = closed with the reserve not met."""
    if not rec.get("closed"):
        return "STA"
    return "RNM" if rec.get("reserve") == "not_met" else "CLO"


def _parse_card(item_id: str, chunk: str) -> dict | None:
    m = re.search(r'href="/auction/(\d+)/item/([^"?]+)', chunk)
    if not m:
        return None      # the auctioneer's "Information" card: no lot link, no bid box
    auction_id, lot_number = m.group(1), urllib.parse.unquote(m.group(2))
    bidder = _first(rf'id="lot_current_high_bidder_list_[^"]*_{item_id}">(.*?)</span>\s*</span>', chunk) or ""
    bidder_id = _first(r'bidder-id">\s*(\d+)', bidder)
    close = re.search(r'<div title="([+-]\d\d:\d\d) UTC">\s*<b>\s*(?:\w+\s+)?(\d\d/\d\d/\d{4}|Today|Tomorrow)\s*<br\s*/?>'
                      r'\s*(\d\d?:\d\d\s*[ap]m)\s*(\w*)\s*</b>', chunk, re.S)
    by = re.search(r'<small><a href="/auction/\d+">.*?</a>\s*by\s+(.*?)</small>', chunk, re.S)
    cat = re.search(r'<small class="categories">\s*<a href="[^"]*category_ids=(\d+)[^"]*">([^<]*)</a>', chunk)
    rec = {
        "item_id": item_id, "auction_id": auction_id, "lot_number": lot_number,
        "native_id": f"{auction_id}/{lot_number}",
        "auction_title": _text(_first(r'data-auction-title="([^"]*)"', chunk)),
        "title": _text(_first(r"<strong>(.*?)</strong>", chunk)),
        "image": html_lib.unescape(_first(r'<img[^>]*class="[^"]*auction-img[^"]*"[^>]*src="([^"]+)"', chunk) or ""),
        "current_bid_text": _first(rf'id="lot_current_bid_lot_[^"]*_{item_id}">([^<]*)<', chunk),
        "next_bid_text": _first(rf'id="lot_next_required_bid_lot_[^"]*_{item_id}"[^>]*>([^<]*)<', chunk),
        "high_bidder": int(bidder_id) if bidder_id else 0,
        "reserve": _reserve(chunk),
        "closed": "Lot is Closed" in chunk,
        "close": close.groups() if close else None,     # (offset, date, time, zone)
        "seller": _text(by.group(1)) if by else "",
        "location": _location(_first(r"</span>\s*<small>([^<|]+)</small>\s*\|", chunk)) if by else None,
        "category_id": cat.group(1) if cat else "",
        "category": _text(cat.group(2)) if cat else "",
        "bid_count_exact": False,
    }
    # Cards carry no bid count: a named high bidder = at least one bid.
    rec["bid_count"] = 1 if rec["high_bidder"] else 0
    return rec


def parse_cards(html: str) -> list[dict]:
    """Lot cards of an auction page or a search page. A card without a lot
    link (an "Information" card) is not a lot and is left out."""
    starts = [(m.start(), m.group(1)) for m in _CARD_START.finditer(html or "")]
    out = []
    for i, (pos, item_id) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(html)
        card = _parse_card(item_id, html[pos:end])
        if card:
            out.append(card)
    return out


def _require_listing(html: str, what: str) -> None:
    """A page with neither cards nor the 'Showing … of N' line is a block
    page or a redesign — never an empty result."""
    if not re.search(r"Showing\s+\d+\s+to\s+\d+\s+of\s+[\d,]+", html or "") and not _CARD_START.search(html or ""):
        raise ValueError(f"kbid: {what} has no listing markup")


def parse_auction_page(html: str) -> dict:
    """/auction/<id> → {auction_id, title, seller, city, state, zip, total,
    cards, next_url}."""
    _require_listing(html, "auction page")
    cards = parse_cards(html)
    loc = _location(_first(r"Auction Location:\s*([^<]+)", html))
    total = _first(r"Showing\s+\d+\s+to\s+\d+\s+of\s+([\d,]+)\s+items", html)
    return {
        "auction_id": cards[0]["auction_id"] if cards else "",
        "title": _text(_first(r'<h1 id="auction_title"[^>]*>(.*?)</h1>', html)),
        "seller": _text(_first(r'<h4 id="affiliate_name"[^>]*>(.*?)</h4>', html)),
        **loc,
        "total": int(total.replace(",", "")) if total else len(cards),
        "cards": cards,
        "next_url": next_page_url(html),
    }


def parse_search_page(html: str) -> tuple[list[dict], str | None]:
    """/auction/search → (lot cards, next page URL or None)."""
    _require_listing(html, "search page")
    return parse_cards(html), next_page_url(html)


def parse_auction_list(html: str) -> tuple[list[dict], str | None]:
    """/auction/list → ([{auction_id, title}] in page order, next page URL)."""
    seen, out = set(), []
    for m in re.finditer(r'<span class="auction-title[^"]*">\s*<a href="/auction/(\d+)">(.*?)</a>', html or "", re.S):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            out.append({"auction_id": m.group(1), "title": _text(m.group(2))})
    if not out and "Showing" not in (html or ""):
        raise ValueError("kbid: auction list has no listing markup")
    return out, next_page_url(html)


def parse_lot_page(html: str) -> dict:
    """/auction/<a>/item/<n> → one lot record with the exact bid count,
    description, ``_gallery`` (full-size k-img URLs) and the buyer's premium."""
    ids = re.search(r'id="lot_current_bid_lot_[^"_]*_(\d+)_(\d+)"', html or "")
    lot_number = _first(r'<span class="lot-title">\s*Lot #([^<]+)</span>', html or "")
    if not ids or not lot_number:
        raise ValueError("kbid: lot page has no lot markup")
    auction_id, item_id = ids.groups()
    lot_number = html_lib.unescape(lot_number).strip()
    native_id = f"{auction_id}/{lot_number}"
    bids = _first(r'class="lot-bid-history-count"[^>]*>\s*([\d,]+)\s+Bid', html)
    if bids is None:
        raise ValueError(f"kbid {native_id}: lot page has no bid count")
    close = re.search(r'id="lot_scheduled_close"[^>]*>\s*\w+,\s*(\w+ \d+, \d{4})\s+(\d\d?:\d\d\s*[ap]m)\s*(\w*)\s*<', html)
    bidder = _first(rf'id="lot_current_high_bidder_detail_[^"]*_{item_id}">[^<#]*#\s*(\d+)', html)
    address = _first(r'<div id="contact_info">.*?<span>([^<]*)</span>', html)
    loc = _location(address)
    if not loc["state"]:
        loc = _location(_first(r'<span class="location">\s*<p>\s*([^<]+?)\s*</p>', html))
    cat = re.search(r'<div id="lot_category">(.*?)</div>', html, re.S)
    cat_ids = re.findall(r"category_ids=(\d+)", cat.group(1)) if cat else []
    prem = re.search(r"Buyer's Premium</th>.*?<td[^>]*>\s*([\d.]+)%\s*</td>\s*<td[^>]*>([^<]*)</td>", html, re.S)
    gallery = []
    for u in re.findall(r'"image":"(https:[^"]+)"', html):
        u = u.replace("\\/", "/")
        if u not in gallery:
            gallery.append(u)
    desc = _first(r"<strong>Lot Description:</strong>(.*?)</div>", html)
    return {
        "item_id": item_id, "auction_id": auction_id, "lot_number": lot_number, "native_id": native_id,
        "auction_title": re.sub(r"\s*\(Click to View Lots\)\s*$", "",
                                _text(_first(r'<h3 id="auction_title"[^>]*>(.*?)</h3>', html))),
        "title": _text(_first(r'<span class="lot-title">(.*?)</span>', html)),
        "image": gallery[0] if gallery else "",
        "current_bid_text": _first(rf'id="lot_current_bid_lot_[^"]*_{item_id}">([^<]*)<', html),
        "next_bid_text": _first(rf'id="lot_next_required_bid_lot_[^"]*_{item_id}"[^>]*>([^<]*)<', html),
        "high_bidder": int(bidder) if bidder else 0,
        "reserve": _reserve(html),
        "closed": bool(re.search(r'id="lot_timer_lot_[^"]*">\s*Closed', html)),
        "close": ("", *close.groups()) if close else None,
        "seller": _text(_first(r'<h4 id="affiliate_name"[^>]*>(.*?)</h4>', html)),
        "location": loc,
        "category_id": cat_ids[-1] if cat_ids else "",
        "category": re.sub(r"\s*>\s*", " > ", _text(cat.group(1)).removeprefix("Category:").strip()) if cat else "",
        "bid_count": int(bids.replace(",", "")), "bid_count_exact": True,
        "description": _text(desc),
        "buyer_premium_pct": float(prem.group(1)) if prem else None,
        "buyer_premium_cap": _text(prem.group(2)) if prem else "",
        "_gallery": gallery,
    }


def _end_utc(rec: dict, now: datetime | None = None) -> datetime:
    if not rec.get("close"):
        raise ValueError(f"kbid {rec.get('native_id')}: no close time — "
                         "a lot without an end can't be tracked")
    offset, date_s, time_s, abbr = rec["close"]
    return parse_close(date_s, time_s, abbr, offset, now=now, what=rec.get("native_id") or "")


def _raw(rec: dict) -> dict:
    raw = {k: rec.get(k) for k in (
        "item_id", "auction_id", "lot_number", "auction_title", "current_bid_text",
        "next_bid_text", "reserve", "closed", "bid_count", "bid_count_exact",
        "category", "buyer_premium_pct", "buyer_premium_cap")}
    raw["close"] = " ".join(x for x in (rec.get("close") or ()) if x)
    raw["description"] = rec.get("description") or ""
    while len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES and raw["description"]:
        raw["description"] = raw["description"][: max(0, len(raw["description"]) - 200)]
    return raw


def card_to_lot(rec: dict, auction: dict | None = None, now: datetime | None = None) -> Lot:
    """One parsed card or lot page → Lot. ``auction`` (parse_auction_page)
    gives the seller and location for cards that do not carry them. ``now``
    = when the page was fetched (only read for a "Today"/"Tomorrow" close).
    ValueError on a missing price, title or close time."""
    native_id = rec.get("native_id") or ""
    if not native_id:
        raise ValueError("kbid: record without ids")
    price = parse_price(rec)
    end_utc = _end_utc(rec, now)
    title = (rec.get("title") or "").strip()
    if not title:
        raise ValueError(f"kbid {native_id}: no title")
    auction = auction or {}
    loc = rec.get("location") or {}
    if not loc.get("state"):
        loc = {k: auction.get(k, "") for k in ("city", "state", "zip")}
    bids = int(rec.get("bid_count") or 0)
    status = _status(rec)
    asset_id, account_id, auction_synth = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=title[:300], description=(rec.get("description") or "")[:4000],
        native_category_id=rec.get("category_id") or "",
        native_category_name=rec.get("category") or "",
        canonical_category="other",           # → deals' own classify pass runs
        end_utc=end_utc, bid_count=bids,
        opening_bid=price,                    # the site hides the opening bid once a bid exists
        current_bid=price, currency_code="USD",
        high_bidder=int(rec.get("high_bidder") or 0),
        has_reserve=bool(rec.get("reserve")), reserve_not_met=rec.get("reserve") == "not_met",
        reserve_price=None, is_free=False,
        seller=(rec.get("seller") or auction.get("seller") or "")[:200],
        city=loc.get("city", ""), state=loc.get("state", ""), zip=loc.get("zip", ""),
        lat=None, lng=None,
        hero_image_url=rec.get("image") or "",
        status=status, is_sold=(status == "CLO" and bids > 0),
        raw=_raw(rec), site=SITE, native_id=native_id,
    )


def lot_to_snapshot(rec: dict, now: datetime | None = None) -> Snapshot:
    """A parsed lot page → Snapshot (refetch). ValueError on missing price/end."""
    ids = synth_ids(SITE, rec["native_id"], ordinal=ORDINAL)
    return Snapshot(*ids, now or datetime.now().astimezone(),
                    int(rec.get("bid_count") or 0), parse_price(rec), _end_utc(rec), _status(rec))


# ── adapter ──────────────────────────────────────────────────────────────────

class KbidAdapter:
    site = SITE

    def __init__(self, terms: list[str] | None = None, *, delay_s: float = DELAY_S, session=None):
        self.terms = list(terms) if terms else []
        self.delay_s = max(2.0, delay_s) if session is None else delay_s
        self._http = session or requests
        self._last_request = 0.0
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str) -> str:
        self._pace()
        r = self._http.get(url, headers=_HEADERS, timeout=30)
        if r.status_code in (403, 429):
            raise RuntimeError(f"kbid: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        return r.text

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (watch-once runs in a
        fresh process; ids are synthesized, so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", SITE) == SITE and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def _emit(self, cards: list[dict], auction: dict | None, seen: set[str],
              end_before: datetime | None) -> Iterator[Lot]:
        for card in cards:
            nid = card["native_id"]
            if nid in seen:
                continue
            seen.add(nid)
            try:
                lot = card_to_lot(card, auction)
            except ValueError as e:
                print(f"[discover] skipping bad kbid lot {nid}: {e}", file=sys.stderr)
                continue
            self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
            if end_before is not None and lot.end_utc >= end_before:
                continue
            yield lot

    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None,
                 max_auctions: int = MAX_AUCTIONS, max_lot_pages: int = MAX_LOT_PAGES,
                 max_search_pages: int = MAX_SEARCH_PAGES, **kw) -> Iterator[Lot]:
        """Bounded sweep — see the module docstring for the request cost."""
        seen: set[str] = set()
        terms = [search_text] if search_text else self.terms
        if terms:
            for term in terms:
                url = search_url(term)
                for _ in range(max(1, max_search_pages)):
                    cards, url = parse_search_page(self._get(url))
                    yield from self._emit(cards, None, seen, end_before)
                    if not url:
                        break
            return
        opened = 0
        url = auction_list_url()
        for _ in range(max(1, max_pages)):
            auctions, url = parse_auction_list(self._get(url))
            for a in auctions:
                if opened >= max_auctions:
                    return
                opened += 1
                page_url = auction_url(a["auction_id"])
                for _ in range(max(1, max_lot_pages)):
                    page = parse_auction_page(self._get(page_url))
                    yield from self._emit(page["cards"], page, seen, end_before)
                    page_url = page["next_url"]
                    if not page_url:
                        break
            if not url or opened >= max_auctions:
                return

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
                print(f"[refetch] skipping kbid {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = lot pulled; leave it to the watcher
                print(f"[refetch] kbid {native_id}: {e}", file=sys.stderr)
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
            print(f"[gallery] kbid fetch failed for {native_id}: {e}", file=sys.stderr)
            return []
