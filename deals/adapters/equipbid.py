"""Equip-Bid (equip-bid.com) adapter — a marketplace of independent auction
sellers (Kansas / Missouri first, also NE, TX, CO, TN …).

The site is a Next.js app-router app on Vercel. Each page is server-rendered
and ships its data twice:

  * JSON-LD (``Product`` / ``ItemList`` / ``SaleEvent``) — name, price, image,
    and on the item page ``offers.validThrough``. It has NO bid count, NO lot
    status and NO state, so it cannot fill a ``Lot`` by itself.
  * the React flight stream (``self.__next_f.push([1,"…"])``) — the page's own
    props. ``"initialData"`` on the item lists and ``"itemData"`` on an item
    page carry every field we need (bid count, bid amount, status, close time,
    city, state, category, quantity, images).

So the records come from the flight stream; the fixture tests check them
against the JSON-LD (price, close time). Nothing here calls an API: the item
rows are not served by any URL other than the pages below.

Pages used (robots.txt allows all of them; it disallows only ``/dashboard/``,
the login/register/password pages, ``/error/`` and ``/test-error``):
  * ``/item`` and ``/item?page=<n>`` — every live item, closing soonest first,
    45 per page (``totalRowsCount`` gives the total).
  * ``/item?searchText=<term>`` — full-text search, page 1 only: the site
    answers ``initialData: null`` for ``searchText`` + ``page=2`` (checked
    twice, 2026-12-10), so a search is capped at its first 45 rows.
  * ``/item/lot-<id>`` — one item. The site resolves any slug that ends in
    ``-<id>`` (the canonical slug is title-based); a closed item still answers,
    so ``refetch`` reads the final price there.

Not used: ``/auction`` and ``/auction/<slug>-<id>?tab=items`` (their JSON-LD is
``SaleEvent`` + ``AggregateOffer`` — auction level only; the items tab loads
its rows in the browser, they are not in the HTML).

Bounds: ``discover`` stops at ``max_pages`` pages and at ``max_auctions``
distinct auctions (default ``DEFAULT_MAX_AUCTIONS``); the feed has ~11,000 live
items (2026-12-10), so an unbounded walk is ~250 requests.

Time zone: ``closesAt`` is a NAIVE string in UTC — not local Central time.
Evidence (all in the fixtures): the page renders it as "Closes Dec 11 at
12:10 AM UTC", the item's JSON-LD says ``validThrough: 2026-12-11T00:10:00.000Z``
for ``closesAt: 2026-12-11T00:10:00``, and the same page's prose says the item
"closes December 10, 2026" (00:10 UTC = 6:10 PM Central the day before).

Price: ``bidAmount`` is the current bid, or the opening bid while
``bidCount`` is 0. It is PER ITEM when ``quantity`` > 1 (site: "bid is per
item") — ``raw.quantity`` carries the count; ``current_bid`` stays the site's
number. Missing or garbled raises ``ValueError``, never 0.

Ids: native_id = the item id (``"1678882"``); the legacy trio is
``models.synth_ids("equipbid", native_id, ordinal=14)`` → account_id = -14.

Logged-out, plain ``requests``, one request per ``DELAY_S`` seconds. A 403, a
429 or a Vercel security checkpoint stops the run (never bypassed).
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

import requests

from deals.adapters.txauction import state_code
from deals.models import Lot, Snapshot, lot_key, synth_ids

SITE = "equipbid"
ORDINAL = 14                    # permanent — feeds synth_ids account_id = -14
BASE_URL = "https://www.equip-bid.com"
PAGE_SIZE = 45                  # server-fixed on /item
DELAY_S = 3.0                   # robots.txt has no Crawl-delay; floor is 2 s
DEFAULT_MAX_AUCTIONS = 10       # discover() cap on distinct auctions per run
UA = "Mozilla/5.0 (compatible; surplus-research/1.0)"   # generic: names no operator and no project
_HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}

LIVE_STATUSES = {"Active", "ImpendingClose"}
CLOSED_STATUSES = {"Closed"}
RAW_MAX_BYTES = 2048            # deal_lots.raw stays small (DB-size rule)
TITLE_MAX = 300

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_TAG_RE = re.compile(r"<[^>]+>")
_CHALLENGE_RE = re.compile(r"Vercel Security Checkpoint|Just a moment\.\.\.|captcha", re.I)
_DISALLOWED = ("/dashboard/", "/login", "/register", "/forgot-password", "/reset-password",
               "/email-confirmation-success", "/email-confirmation-failed", "/error/",
               "/test-error")


# ── URLs ─────────────────────────────────────────────────────────────────────

def items_url(page: int = 1, search_text: str = "") -> str:
    params: dict[str, object] = {}
    if search_text:
        params["searchText"] = search_text
    if page > 1:
        params["page"] = page
    return f"{BASE_URL}/item" + (f"?{urllib.parse.urlencode(params)}" if params else "")


def lot_url(native_id: str) -> str:
    """native_id (the item id) → the public item page. The site resolves any
    slug ending in ``-<id>``."""
    nid = str(native_id).strip()
    if not nid.isdigit():
        raise ValueError(f"equipbid: bad native_id {native_id!r}")
    return f"{BASE_URL}/item/lot-{nid}"


# ── pure parsing ─────────────────────────────────────────────────────────────

def flight_stream(html: str) -> str:
    """The page's decoded React flight stream. Absent → ValueError (a page
    without it is a block page or a redesign — never an empty result)."""
    chunks = _PUSH_RE.findall(html or "")
    if not chunks:
        raise ValueError("equipbid: no __next_f flight data on page")
    try:
        return "".join(json.loads(c) for c in chunks)
    except (json.JSONDecodeError, TypeError) as e:
        raise ValueError(f"equipbid: flight data is not decodable: {e}") from None


def _prop(stream: str, key: str):
    """The JSON value of the first ``"<key>":`` in the stream; ValueError when
    the key is absent or its value is not JSON."""
    marker = f'"{key}":'
    i = stream.find(marker)
    if i < 0:
        raise ValueError(f"equipbid: page has no {key}")
    try:
        value, _ = json.JSONDecoder().raw_decode(stream, i + len(marker))
    except json.JSONDecodeError as e:
        raise ValueError(f"equipbid: {key} is not JSON: {e}") from None
    return value


def parse_items_page(html: str) -> tuple[int, list[dict]]:
    """/item list page → (total rows for the query, item rows on this page).
    A null or failed payload raises: it is a failure, not "no lots"."""
    data = _prop(flight_stream(html), "initialData")
    if not isinstance(data, dict) or data.get("succeeded") is not True \
            or not isinstance(data.get("data"), list):
        raise ValueError("equipbid: item list payload is missing or failed")
    return int(data.get("totalRowsCount") or 0), [r for r in data["data"] if isinstance(r, dict)]


def parse_item_page(html: str) -> dict:
    """/item/<slug>-<id> → the item row. An unknown id answers HTTP 200 with
    no ``itemData`` — that raises."""
    item = _prop(flight_stream(html), "itemData")
    if not isinstance(item, dict) or not item.get("id"):
        raise ValueError("equipbid: item page has no item")
    return item


def plain_text(value: str | None) -> str:
    text = html_lib.unescape(_TAG_RE.sub(" ", value or "")).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_price(item: dict) -> float:
    """``bidAmount`` = current bid, or the opening bid at 0 bids. Missing or
    garbled raises — never a silent 0 (deals/ HARD RULE)."""
    v = item.get("bidAmount")
    item_id = item.get("id")
    if v is None or isinstance(v, bool) or (isinstance(v, str) and not v.strip()):
        raise ValueError(f"equipbid {item_id}: bidAmount missing")
    try:
        f = float(str(v).replace("$", "").replace(",", "").strip())
    except ValueError:
        raise ValueError(f"equipbid {item_id}: garbled bidAmount {v!r}") from None
    if f != f or f < 0:
        raise ValueError(f"equipbid {item_id}: bad bidAmount {v!r}")
    return f


def parse_bid_count(item: dict) -> int:
    v = item.get("bidCount")
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError(f"equipbid {item.get('id')}: bad bidCount {v!r}")
    return v


def parse_end_utc(item: dict) -> datetime:
    """``closesAt`` is naive UTC (see the module docstring for the evidence).
    A closed item carries 7 fraction digits — cut to 6 for ``fromisoformat``."""
    raw = str(item.get("closesAt") or "").strip()
    if not raw:
        raise ValueError(f"equipbid {item.get('id')}: no closesAt — "
                         "a lot without an end can't be tracked")
    cut = re.sub(r"(\.\d{6})\d+", r"\1", raw).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(cut)
    except ValueError:
        raise ValueError(f"equipbid {item.get('id')}: garbled closesAt {raw!r}") from None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_status(item: dict) -> str:
    """'STA' = live (the token deals/tracking.py uses), 'CLO' = ended. A status
    name we have not seen raises — never a guess."""
    name = item.get("statusName")
    if name in LIVE_STATUSES:
        return "STA"
    if name in CLOSED_STATUSES:
        return "CLO"
    raise ValueError(f"equipbid {item.get('id')}: unknown statusName {name!r}")


def _state(item: dict) -> str:
    short = str(item.get("auctionLocationSettingStateShortName") or "").strip()
    return state_code(short) or state_code(item.get("auctionLocationSettingState"))


def gallery(item: dict) -> list[str]:
    urls: list[str] = []
    for img in item.get("imageUrlList") or []:
        u = (img or {}).get("imageUrl") if isinstance(img, dict) else None
        if u and u.startswith("https://") and u not in urls:
            urls.append(u)
    return urls


def _raw(item: dict, description: str) -> dict:
    raw = {k: item.get(k) for k in (
        "id", "itemNumber", "slug", "statusName", "closesAt", "quantity", "conditionName",
        "bidCount", "bidAmount", "retailPrice", "bpRate", "itemFeeAmount",
        "auctionId", "auctionTitle", "auctionClosesAt", "sellerUserId")}
    raw["bid_is_per_item"] = True
    raw["description"] = description
    while len(json.dumps(raw, default=str).encode()) > RAW_MAX_BYTES and raw["description"]:
        raw["description"] = raw["description"][: max(0, len(raw["description"]) - 200)]
    return raw


def item_to_lot(item: dict) -> Lot:
    """One item row (list or item page) → Lot. ValueError on a missing id,
    title, price, bid count, close time or on an unknown status."""
    native_id = str(item.get("id") or "").strip()
    if not native_id.isdigit():
        raise ValueError(f"equipbid: item without a numeric id {item.get('id')!r}")
    title = plain_text(item.get("title"))[:TITLE_MAX]
    if not title:
        raise ValueError(f"equipbid {native_id}: empty title")
    price = parse_price(item)
    bids = parse_bid_count(item)
    end_utc = parse_end_utc(item)
    status = parse_status(item)
    description = plain_text(item.get("description"))
    images = gallery(item)
    category = " / ".join(x for x in (str(item.get("parentName") or "").strip(),
                                      str(item.get("categoryName") or "").strip()) if x)
    asset_id, account_id, auction_synth = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Lot(
        asset_id=asset_id, account_id=account_id, auction_id=auction_synth,
        title=title, description=description[:4000],
        native_category_id=str(item.get("parentId") or ""),
        native_category_name=category,
        canonical_category="other",           # → deals' own classify pass runs
        end_utc=end_utc,
        bid_count=bids,
        opening_bid=price,                    # the site shows no separate opening bid
        current_bid=price, currency_code="USD",
        high_bidder=0,
        has_reserve=False, reserve_not_met=False, reserve_price=None,   # not in the data
        is_free=False,
        seller=str(item.get("sellerCompanyName") or "").strip()[:200],
        city=str(item.get("auctionLocationSettingCity") or "").strip(),
        state=_state(item), zip="", lat=None, lng=None,
        hero_image_url=images[0] if images else "",
        status=status, is_sold=(status == "CLO" and bids > 0),
        raw=_raw(item, description), site=SITE, native_id=native_id,
    )


def item_to_snapshot(item: dict, now: datetime | None = None) -> Snapshot:
    """A parsed item page → Snapshot (refetch). ValueError like item_to_lot."""
    native_id = str(item.get("id") or "").strip()
    if not native_id.isdigit():
        raise ValueError(f"equipbid: item without a numeric id {item.get('id')!r}")
    ids = synth_ids(SITE, native_id, ordinal=ORDINAL)
    return Snapshot(*ids, now or datetime.now().astimezone(), parse_bid_count(item),
                    parse_price(item), parse_end_utc(item), parse_status(item))


# ── adapter ──────────────────────────────────────────────────────────────────

class EquipbidAdapter:
    site = SITE

    def __init__(self, *, delay_s: float = DELAY_S, session=None):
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
        path = urllib.parse.urlparse(url).path
        if any(path.startswith(p) for p in _DISALLOWED):
            raise RuntimeError(f"equipbid: robots.txt disallows {path}")
        self._pace()
        r = self._http.get(url, headers=_HEADERS, timeout=30)
        if r.status_code in (403, 429):
            raise RuntimeError(f"equipbid: HTTP {r.status_code} at {url} — stopping, not bypassing")
        r.raise_for_status()
        if "__next_f" not in r.text and _CHALLENGE_RE.search(r.text[:5000]):
            raise RuntimeError(f"equipbid: challenge page at {url} — stopping, not bypassing")
        return r.text

    def _items_page(self, url: str) -> tuple[int, list[dict]]:
        """One list page. The site sometimes answers 200 with a null payload
        (seen once on plain ``/item``, 2026-12-10): read it one more time at
        the normal pace, then fail loud. A 403/429/challenge is never retried."""
        try:
            return parse_items_page(self._get(url))
        except ValueError as e:
            print(f"[discover] equipbid: {e} at {url} — one retry", file=sys.stderr)
        return parse_items_page(self._get(url))

    def remember(self, lots) -> None:
        """Teach refetch the native ids of stored lots (watch-once runs in a
        fresh process; ids are synthesized, so they can't be reversed)."""
        for l in lots:
            if getattr(l, "site", SITE) == SITE and l.native_id:
                self._native_by_key[lot_key(l.asset_id, l.account_id, l.auction_id)] = l.native_id

    # -- contract -------------------------------------------------------------
    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None,
                 max_auctions: int = DEFAULT_MAX_AUCTIONS, **kw) -> Iterator[Lot]:
        """Live items, closing soonest first. Bounded two ways: ``max_pages``
        pages of 45, and ``max_auctions`` distinct auctions (items of a later
        auction are skipped; a page with none of the kept auctions ends the
        walk). ``search_text`` reads page 1 of the site search only.
        ``category_ids`` is ignored (the site has no category id filter we use)."""
        pages = 1 if search_text else max(1, max_pages)
        auctions: set[str] = set()
        seen: set[str] = set()
        for page in range(1, pages + 1):
            total, rows = self._items_page(items_url(page, search_text))
            kept_on_page = 0
            for row in rows:
                item_id = str(row.get("id") or "")
                if not item_id or item_id in seen:
                    continue
                seen.add(item_id)
                auction = str(row.get("auctionId") or "")
                if auction not in auctions:
                    if len(auctions) >= max_auctions:
                        continue
                    auctions.add(auction)
                kept_on_page += 1
                try:
                    lot = item_to_lot(row)
                except ValueError as e:
                    print(f"[discover] skipping bad equipbid lot {item_id}: {e}", file=sys.stderr)
                    continue
                self._native_by_key[lot_key(lot.asset_id, lot.account_id, lot.auction_id)] = lot.native_id
                if end_before is not None and lot.end_utc >= end_before:
                    continue
                yield lot
            if len(rows) < PAGE_SIZE or page * PAGE_SIZE >= total or not kept_on_page:
                break

    def fetch_item(self, native_id: str) -> dict:
        item = parse_item_page(self._get(lot_url(native_id)))
        if str(item.get("id")) != str(native_id):
            raise ValueError(f"equipbid: asked for item {native_id}, page holds {item.get('id')}")
        return item

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        found: dict[str, Snapshot] = {}
        for k in {lot_key(*k) for k in keys}:
            native_id = self._native_by_key.get(k)
            if not native_id:
                continue
            try:
                found[k] = item_to_snapshot(self.fetch_item(native_id))
            except ValueError as e:
                print(f"[refetch] skipping equipbid {native_id}: {e}", file=sys.stderr)
            except requests.HTTPError as e:   # 404 = item pulled; leave it to the watcher
                print(f"[refetch] equipbid {native_id}: {e}", file=sys.stderr)
        return found

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        native_id = self._native_by_key.get(lot_key(asset_id, account_id, 0))
        if not native_id:
            return []
        try:
            return gallery(self.fetch_item(native_id))
        except RuntimeError:
            raise                                  # 403/429/challenge: stop the run
        except Exception as e:
            print(f"[gallery] equipbid fetch failed for {native_id}: {e}", file=sys.stderr)
            return []
