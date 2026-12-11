"""MachineryMax (machinerymax.com) adapter — an AuctionWorx (RainWorx) site.

MachineryMax sells industrial machinery in timed online auctions ("events").
The pages are server-rendered HTML; we parse the HTML and nothing else.
``AuctionWorxAdapter`` holds the platform logic and takes the base URL, site
key, ordinal and time zone; only MachineryMax is registered and tested.

Legal (2026-12-10): robots.txt ``user-agent: *`` does not disallow ``/Events``,
``/Event/Details/`` or ``/Event/LotDetails/`` and has no Crawl-delay. The Terms
(§7, §13) forbid copying and public display of site content; the operator read
them as copyright wording and approved onboarding with this limit: **facts only**
(title, price, bid count, end time, location, lot URL) plus the source's own
photo LINK. So ``description`` is always ``""``, no description goes in ``raw``,
and no photo is downloaded. Detail: tests/deals/fixtures/machinerymax/SOURCE.md.

Access: logged-out, plain ``requests``, generic User-Agent, one request per
``DELAY_S`` seconds (redirects are followed by hand at the same pace). A 403,
429 or a challenge page raises RuntimeError and stops the run — never bypassed.
Never ``/Account/``, ``/RealTime/``, ``/signalr/``, ``/Listing/History`` or
``/Listing/Action`` (robots.txt).

Pages used:
  * ``/Events?ViewFilter=Current`` (``Closed`` for ended events) — 10 events per
    page; the next page is the page's own "»" link.
  * ``/Event/Details/<event_id>`` — the event's lot cards (title, lot number,
    exact bid count, price, end time, "City, ST", photo link) and the buyer's
    premium the event states. A closed event keeps its cards with the final
    price and a "Sold" mark, so closed-lot prices are public.
  * ``/Event/LotDetails/<lot_id>`` — one lot (refetch, gallery links). Still
    served after the close ("Winning Bid : $X", "Sold"). A closed lot page
    states only the SCHEDULED close; the real end (soft close) is on the
    event page card. The lot page does not state the buyer's premium.

BOUND on discover: ``max_events`` (default 3) event pages are opened and
``max_lot_pages`` (default 2) pages each. Default cost = 1 list page + 3 event
pages = 4 requests. ``max_pages`` (the CLI's flag) caps the event-list pages.
``closed=True`` reads the closed events instead. ``search_text`` is a local
title filter (the site search was not probed).

Ids: native_id = the lot id in the public lot URL (``/Event/LotDetails/<id>``).
The platform also has a listing id (``data-listingid``, a different number);
it is kept in ``raw["listing_id"]``. The legacy trio is
``models.synth_ids("machinerymax", native_id, ordinal=18)`` → account_id = -18.

Times: lot times are naive SITE time (``data-action-time="12/22/2026 09:00:00"``).
Every page states its zone (``var timeZoneLabel = 'PT'``; the site script uses
``America/Los_Angeles``), and the home page cards carry the same instant in
UTC (``data-time``), 8 hours later in December. ``parse_site_time`` applies the
configured zone and ``check_zone`` raises when the page's label is missing or
different — a naive time is never read as UTC. The end time moves on a late
bid (soft close).

Price: the card's "Current Bid" (``awe-rt-CurrentPrice``); a closed lot page
states "Winning Bid". Missing or garbled raises ValueError — never a silent 0.
"""
from __future__ import annotations

import html as html_lib
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Iterator
from zoneinfo import ZoneInfo

import requests

from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "machinerymax"
ORDINAL = 18                    # permanent — feeds synth_ids account_id = -18
BASE_URL = "https://machinerymax.com"
SITE_TZ = "America/Los_Angeles"
SITE_TZ_LABEL = "PT"
DELAY_S = 3.0                   # robots.txt has no Crawl-delay; our floor is 3 s
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
_HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}

MAX_EVENTS = 3                  # event pages opened per discover()
MAX_LOT_PAGES = 2               # lot-list pages per event
MAX_REDIRECTS = 3

_TAG_RE = re.compile(r"<[^>]+>")
_EVENT_START = re.compile(r'<div class="[^"]*\bevent-card\b[^"]*" data-eventid="(\d+)"')
_CARD_START = re.compile(r'<div class="[^"]*\bgalleryUnit\b[^"]*" data-listingid="(\d+)"')
_NEXT_RE = re.compile(r'<li><a href="([^"]+)">&raquo;</a></li>')
_PRICE_RE = re.compile(r'\$\s*<span class="NumberPart">([^<]*)</span>\s*([A-Za-z]{3})?')
# the inside of one price span: "$<span class="NumberPart">250.00</span> USD"
_PRICE_SPAN = r'[^>]*>([^<]*(?:<span class="NumberPart">[^<]*</span>)?[^<]*)</span>'
_CHALLENGE_MARKS = ("cf-chl", "Just a moment...", "challenge-platform", "g-recaptcha", "h-captcha")


# ── pure parsing ─────────────────────────────────────────────────────────────

def _text(fragment: str | None) -> str:
    s = html_lib.unescape(_TAG_RE.sub(" ", fragment or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def _first(pattern: str, text: str, flags: int = re.S) -> str | None:
    m = re.search(pattern, text, flags)
    return m.group(1) if m else None


def page_zone_label(html: str) -> str | None:
    """The zone label the page prints after every time (``timeZoneLabel``)."""
    return _first(r"timeZoneLabel\s*=\s*'([^']*)'", html)


def check_zone(html: str, expected: str = SITE_TZ_LABEL, what: str = "") -> None:
    label = page_zone_label(html)
    if label != expected:
        raise ValueError(f"auctionworx {what}: page zone label is {label!r}, expected "
                         f"{expected!r} — times not trusted")


def parse_site_time(stamp: str, tz_name: str = SITE_TZ) -> datetime:
    """Naive site time → aware UTC. Accepts "12/22/2026 09:00:00" (24 h) and
    "12/22/2026 9:00:00 AM" (12 h, with or without a trailing "PT")."""
    s = re.sub(r"\s+[A-Z]{2,4}$", "", (stamp or "").strip())
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M:%S %p"):
        try:
            naive = datetime.strptime(s, fmt)
        except ValueError:
            continue
        return naive.replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
    raise ValueError(f"auctionworx: unreadable time {stamp!r}")


def parse_money(fragment: str | None, *, what: str) -> tuple[float, str]:
    """``$<span class="NumberPart">4,300.00</span> USD`` → (4300.0, "USD").
    Missing, garbled or negative → ValueError (never 0 by default)."""
    m = _PRICE_RE.search(fragment or "")
    if not m:
        raise ValueError(f"auctionworx {what}: no price on the page")
    try:
        value = float(m.group(1).replace(",", "").strip())
    except ValueError:
        raise ValueError(f"auctionworx {what}: garbled price {m.group(1)!r}") from None
    if not value >= 0 or value == float("inf"):
        raise ValueError(f"auctionworx {what}: bad price {m.group(1)!r}")
    if not m.group(2):
        raise ValueError(f"auctionworx {what}: price without a currency")
    return value, m.group(2).upper()


def _location(text: str | None) -> dict:
    """"Portland, OR" → city + 2-letter state; anything else keeps the city only."""
    parts = [p.strip() for p in _text(text).split(",") if p.strip()]
    state = parts[1].upper() if len(parts) > 1 and re.fullmatch(r"[A-Za-z]{2}", parts[1]) else ""
    return {"city": parts[0] if parts else "", "state": state,
            "country": parts[2] if len(parts) > 2 else ""}


def _int(s: str | None) -> int | None:
    s = (s or "").replace(",", "").strip()
    return int(s) if s.isdigit() else None


def next_page_path(html: str) -> str | None:
    href = _first(_NEXT_RE.pattern, html)
    return html_lib.unescape(href) if href else None


def _blocks(html: str, start_re: re.Pattern) -> list[tuple[str, str]]:
    marks = list(start_re.finditer(html))
    return [(m.group(1), html[m.start():(marks[i + 1].start() if i + 1 < len(marks) else len(html))])
            for i, m in enumerate(marks)]


def parse_event_list(html: str) -> tuple[list[dict], str | None]:
    """``/Events?ViewFilter=…`` → ([event…], next page path or None)."""
    events = []
    for event_id, block in _blocks(html, _EVENT_START):
        events.append({
            "event_id": event_id,
            "title": _text(_first(r'<h5 class="event-row__title">(.*?)</h5>', block)),
            "location": _location(_first(r'<h6 class="event-row_location">(.*?)</h6>', block)),
            "first_close_text": _text(_first(r'<span class="event-end-time">(.*?)</span>', block)),
            "lot_count": _int(_first(r"View All Lots\s*\((\d+)\)", block)),
        })
    return events, next_page_path(html)


def _parse_card(listing_id: str, block: str) -> dict:
    lot_id = _first(r'href="/Event/LotDetails/(\d+)', block)
    closed = "galleryDate--ended" in block
    end_text = (_first(r'data-initial-dttm="([^"]+)"', block) if closed
                else _first(r'data-action-time="([^"]+)"', block))
    return {
        "native_id": lot_id or "", "listing_id": listing_id,
        "lot_number": (_first(r">\s*Lot\s+([^\s<&]+)", block) or ""),
        "title": _text(_first(r'title-ellipsis-grid">(.*?)</span>', block)),
        "image": _first(r'<img src="(https://[^"]+)"', block) or "",
        "bid_count": _int(_first(r'awe-rt-AcceptedListingActionCount[^>]*>\s*([\d,]+)\s*<', block)),
        "price_html": _first(r"awe-rt-CurrentPrice" + _PRICE_SPAN, block),
        "end_text": end_text or "",
        "closed": closed,
        "sold": bool(re.search(r'<span class="sold[^"]*">\s*Sold', block)),
        "location": _location(_first(r'location-ellipsis">(.*?)</span>', block)),
    }


def parse_event_page(html: str) -> dict:
    """``/Event/Details/<id>`` → event facts + lot cards + next page path."""
    prem = _first(r"Buyers Premium</h5>.*?<b[^>]*>\s*([\d.]+)\s*(?:&#37;|%)", html)
    title = _text(_first(r"<title>(.*?)</title>", html))
    title = re.sub(r"^Auction\s*-\s*", "", title.split("|")[0]).strip()
    return {
        "event_id": _first(r"Event ID:\s*</h5>\s*<span[^>]*>\s*(\d+)", html) or "",
        "title": title,
        "lot_count": _int(_first(r"# of Lots:\s*</h5>\s*<span[^>]*>\s*([\d,]+)", html)),
        "buyer_premium_pct": float(prem) if prem else None,
        "cards": [_parse_card(lid, block) for lid, block in _blocks(html, _CARD_START)],
        "next_path": next_page_path(html),
    }


def parse_lot_page(html: str) -> dict:
    """``/Event/LotDetails/<id>`` → one record (live or closed)."""
    lot_id = _first(r'property="og:url" content="[^"]*/Event/LotDetails/(\d+)', html)
    status_label = _text(_first(r'awe-rt-ColoredStatus status-listing-style">(.*?)</span>\s*</span>', html))
    if not status_label:
        raise ValueError(f"auctionworx lot {lot_id}: no status label on the page")
    closed = status_label in ("Ended", "Closed")
    if closed:
        price_html = _first(r'Winning Bid\s*:\s*<span class="text-price"' + _PRICE_SPAN, html)
        bids = _first(r'closed-details.*?<li class="list-group-item[^"]*">\s*([\d,]+)\s*Bid\(s\)', html)
        end_text = _first(r'<meta name="description" content="[^"]*before (\d+/\d+/\d+ \d+:\d+:\d+)', html)
    else:
        price_html = _first(r"Current Bid:.*?awe-rt-CurrentPrice" + _PRICE_SPAN, html)
        bids = _first(r'Number of Bids:.*?awe-rt-AcceptedListingActionCount[^>]*>\s*([\d,]+)\s*<', html)
        end_text = _first(r'refernce-time-id"[^>]*data-action-time="([^"]+)"', html)
    reserve = _text(_first(r'awe-rt-ReserveStatus">(.*?)</span>\s*</span>', html)).lower()
    gallery = []
    for u in re.findall(r'<img src="(https://[^"]+)"[^>]*class="lot-item-img"', html):
        if u not in gallery:
            gallery.append(u)
    hero = _first(r'property="og:image" content="(https://[^"]+)"', html) or (gallery[0] if gallery else "")
    return {
        "native_id": lot_id or "",
        "listing_id": _first(r'<div data-listingid="(\d+)"', html) or "",
        "lot_number": (_first(r"#LOT\s*([^\s<]+)", html) or ""),
        "title": _text(html_lib.unescape(_first(r'property="og:title" content="([^"]*)"', html) or "")),
        "image": hero, "bid_count": _int(bids), "price_html": price_html,
        "end_text": end_text or "", "closed": closed, "status_label": status_label,
        "sold": closed and bool(re.search(r'<span class="sold[^"]*">\s*Sold', html)),
        "reserve": ("none" if "no reserve" in reserve else "not_met" if "not met" in reserve
                    else "met" if "met" in reserve else ""),
        "location": _location(_first(r'<p class="location-styler">(.*?)</p>', html)),
        "event_id": _first(r'breadcrumbs-title">.*?/Event/Details/(\d+)', html) or "",
        "event_title": _text(_first(r'breadcrumbs-title">.*?/Event/Details/[^>]*>(.*?)</a>', html)),
        "_gallery": gallery,
    }


def _status(rec: dict) -> str:
    return "CLO" if rec.get("closed") else "STA"


def _raw(rec: dict, event: dict) -> dict:
    """Facts only — no description text (Terms §7/§13, operator limit)."""
    return {
        "lot_id": rec.get("native_id"), "listing_id": rec.get("listing_id"),
        "lot_number": rec.get("lot_number"),
        "event_id": rec.get("event_id") or event.get("event_id"),
        "event_title": rec.get("event_title") or event.get("title"),
        "end_text": rec.get("end_text"), "closed": bool(rec.get("closed")),
        "sold": bool(rec.get("sold")), "reserve": rec.get("reserve") or "",
        "country": (rec.get("location") or {}).get("country", ""),
        "buyer_premium_pct": (rec.get("buyer_premium_pct")
                              if rec.get("buyer_premium_pct") is not None
                              else event.get("buyer_premium_pct")),
    }


class AuctionWorxAdapter:
    """One AuctionWorx site. Subclass or construct with the site's own values."""
    site = SITE
    ordinal = ORDINAL
    base_url = BASE_URL
    tz_name = SITE_TZ
    tz_label = SITE_TZ_LABEL

    def __init__(self, *, base_url: str | None = None, site: str | None = None,
                 ordinal: int | None = None, tz_name: str | None = None,
                 tz_label: str | None = None, delay_s: float = DELAY_S, session=None):
        self.base_url = (base_url or self.base_url).rstrip("/")
        self.site = site or self.site
        self.ordinal = ordinal if ordinal is not None else self.ordinal
        self.tz_name = tz_name or self.tz_name
        self.tz_label = tz_label or self.tz_label
        self.delay_s = max(3.0, delay_s) if session is None else delay_s
        self._http = session or requests
        self._last_request = 0.0
        self._native_by_key: dict[str, str] = {}   # lot_key → native_id

    # -- URLs -----------------------------------------------------------------
    def events_url(self, closed: bool = False) -> str:
        return f"{self.base_url}/Events?ViewFilter={'Closed' if closed else 'Current'}"

    def event_url(self, event_id) -> str:
        return f"{self.base_url}/Event/Details/{event_id}"

    def lot_url(self, native_id: str) -> str:
        if not str(native_id).isdigit():
            raise ValueError(f"{self.site}: bad native_id {native_id!r}")
        return f"{self.base_url}/Event/LotDetails/{native_id}"

    def _absolute(self, path: str) -> str:
        url = urllib.parse.urljoin(self.base_url + "/", path)
        if urllib.parse.urlparse(url).netloc != urllib.parse.urlparse(self.base_url).netloc:
            raise RuntimeError(f"{self.site}: refusing off-site URL {url}")
        return url

    # -- transport ------------------------------------------------------------
    def _pace(self):
        wait = self.delay_s - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _get(self, url: str) -> str:
        for _ in range(MAX_REDIRECTS + 1):
            self._pace()
            r = self._http.get(url, headers=_HEADERS, timeout=30, allow_redirects=False)
            if r.status_code in (403, 429):
                raise RuntimeError(f"{self.site}: HTTP {r.status_code} at {url} — stopping, not bypassing")
            if r.status_code in (301, 302, 303, 307, 308):
                url = self._absolute(r.headers.get("Location") or "")
                continue
            # a normal page also loads a Cloudflare script, so a mark counts only
            # when the page has none of the platform's own markup
            if r.status_code == 503 or ("awe-" not in r.text
                                        and any(m in r.text for m in _CHALLENGE_MARKS)):
                raise RuntimeError(f"{self.site}: challenge or HTTP {r.status_code} at {url} — stopping")
            r.raise_for_status()
            return r.text
        raise RuntimeError(f"{self.site}: too many redirects at {url}")

    # -- records → models -----------------------------------------------------
    def card_to_lot(self, rec: dict, event: dict | None = None) -> Lot:
        """One parsed card or lot page → Lot. ValueError on a missing id,
        title, price, bid count or end time."""
        event = event or {}
        native_id = rec.get("native_id") or ""
        what = f"{self.site} {native_id or rec.get('listing_id')}"
        if not native_id:
            raise ValueError(f"{what}: record without a lot id")
        price, currency = parse_money(rec.get("price_html"), what=what)
        if not rec.get("end_text"):
            raise ValueError(f"{what}: no end time — a lot without an end can't be tracked")
        end_utc = parse_site_time(rec["end_text"], self.tz_name)
        title = (rec.get("title") or "").strip()
        if not title:
            raise ValueError(f"{what}: no title")
        if rec.get("bid_count") is None:
            raise ValueError(f"{what}: no bid count")
        bids = rec["bid_count"]
        loc = rec.get("location") or {}
        if not loc.get("city"):
            loc = event.get("location") or {}
        status = _status(rec)
        asset_id, account_id, auction_synth = synth_ids(self.site, native_id, ordinal=self.ordinal)
        reserve = rec.get("reserve") or ""
        return Lot(
            asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
            title=title[:300], description="",    # facts only (Terms §7/§13)
            native_category_id="", native_category_name="",   # cards carry no category
            canonical_category="other",           # → deals' own classify pass runs
            end_utc=end_utc, bid_count=bids,
            opening_bid=price,                    # the card shows one price only
            current_bid=price, currency_code=currency,
            high_bidder=0,
            has_reserve=reserve in ("met", "not_met"), reserve_not_met=reserve == "not_met",
            reserve_price=None, is_free=False,
            seller="", city=loc.get("city", ""), state=loc.get("state", ""), zip="",
            lat=None, lng=None,
            hero_image_url=rec.get("image") or "",   # the source's own link, never a copy
            status=status, is_sold=bool(rec.get("sold")),
            raw=_raw(rec, event), site=self.site, native_id=native_id,
        )

    def lot_to_snapshot(self, rec: dict, now: datetime | None = None) -> Snapshot:
        """A parsed lot page → Snapshot (refetch). ValueError on missing price/end/bids."""
        what = f"{self.site} {rec.get('native_id')}"
        price, _ = parse_money(rec.get("price_html"), what=what)
        if not rec.get("end_text"):
            raise ValueError(f"{what}: no end time")
        if rec.get("bid_count") is None:
            raise ValueError(f"{what}: no bid count")
        ids = synth_ids(self.site, rec["native_id"], ordinal=self.ordinal)
        return Snapshot(*ids, now or datetime.now().astimezone(), rec["bid_count"], price,
                        parse_site_time(rec["end_text"], self.tz_name), _status(rec))

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (ids are synthesized,
        so a fresh process can't reverse them)."""
        for l in lots:
            if getattr(l, "site", self.site) == self.site and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def lots_from_event_page(self, html: str) -> tuple[list[Lot], str | None]:
        """Pure: one event page → (lots, next page path). A page whose zone
        label is wrong raises; a single bad card is skipped loudly."""
        check_zone(html, self.tz_label, what=self.site)
        page = parse_event_page(html)
        lots = []
        for card in page["cards"]:
            try:
                lots.append(self.card_to_lot(card, page))
            except ValueError as e:
                print(f"[discover] skipping bad {self.site} lot: {e}", file=sys.stderr)
        return lots, page["next_path"]

    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None,
                 max_events: int = MAX_EVENTS, max_lot_pages: int = MAX_LOT_PAGES,
                 closed: bool = False, **kw) -> Iterator[Lot]:
        """Bounded sweep — see the module docstring for the request cost."""
        seen: set[str] = set()
        needle = (search_text or "").strip().lower()
        opened = 0
        url = self.events_url(closed)
        for _ in range(max(1, max_pages)):
            events, next_path = parse_event_list(self._get(url))
            for ev in events:
                if opened >= max_events:
                    return
                opened += 1
                page_url = self.event_url(ev["event_id"])
                for _ in range(max(1, max_lot_pages)):
                    lots, lot_next = self.lots_from_event_page(self._get(page_url))
                    for lot in lots:
                        if lot.native_id in seen:
                            continue
                        seen.add(lot.native_id)
                        self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                        if end_before is not None and lot.end_utc >= end_before:
                            continue
                        if needle and needle not in lot.title.lower():
                            continue
                        yield lot
                    if not lot_next:
                        break
                    page_url = self._absolute(lot_next)
            if not next_path or opened >= max_events:
                return
            url = self._absolute(next_path)

    def fetch_lot(self, native_id: str) -> dict:
        html = self._get(self.lot_url(native_id))
        check_zone(html, self.tz_label, what=f"{self.site} {native_id}")
        return parse_lot_page(html)

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        found: dict[str, Snapshot] = {}
        for k in {lot_key(*k) for k in keys}:
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = self.lot_to_snapshot(self.fetch_lot(native_id))
            except ValueError as e:
                print(f"[refetch] skipping {self.site} {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = lot pulled; leave it to the watcher
                print(f"[refetch] {self.site} {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        """The source's own photo links for one lot (links only, no download)."""
        native_id = self._native_by_key.get(lot_key(asset_id, account_id, 0))
        if not native_id:
            return []
        try:
            return self.fetch_lot(native_id)["_gallery"]
        except RuntimeError:
            raise                                  # 403/429/challenge: stop the run
        except Exception as e:
            print(f"[gallery] {self.site} fetch failed for {native_id}: {e}", file=sys.stderr)
            return []


class MachineryMaxAdapter(AuctionWorxAdapter):
    site = SITE
    ordinal = ORDINAL
    base_url = BASE_URL
    tz_name = SITE_TZ
    tz_label = SITE_TZ_LABEL


def lot_url(native_id: str) -> str:
    """native_id (the lot id) → the public lot page."""
    if not str(native_id).isdigit():
        raise ValueError(f"machinerymax: bad native_id {native_id!r}")
    return f"{BASE_URL}/Event/LotDetails/{native_id}"
