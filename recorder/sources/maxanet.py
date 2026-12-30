"""Maxanet platform adapter — shared by Wisconsin Surplus (`bid.wisconsinsurplus.com`)
and USGovBid (`bid.usgovbid.com`). ASP.NET MVC, server-rendered partials, no JSON.

LIVE RECON (verified 2026-10-09 on both tenants):

- Session first. Every `/Public/Auction/*` and `/Public/GlobalSearch/*`
  partial answers `302 → /Public/Error/NotFound` without the session cookies
  the landing page `GET /Public` sets (`SERVERID`, `languageType`). So each
  adapter instance opens one `requests.Session`, warms it with `/Public`, and
  routes every call through `polite_get(..., session=)`.
- Auction list: `GET /Public/Auction/GetAuctions?pageNumber=1&filter=Current
  &auctionTypeFilter=&pageSize=150&viewType=List` (XHR) returns auction
  CARDS (title "#26-1410 - Wisconsin Dept. of Military Affairs - Camp
  Douglas, WI", Starts/Ends `data-auc-date`, "N Items", encrypted
  `AuctionDetails?AuctionId=`). `filter=` values: `""`=All (WI: 21,265
  entries, the whole archive), `Current` (WI 96 / USGov 3 auctions at probe
  time), `Future`, `Past`. 150 cards ≈ 1.3 MB and the server is slow
  (~30 s+), so this adapter does NOT walk auctions.
- Items, not auctions, are the Observation. The per-auction item partial
  (`GetAuctionItems?aucId=<enc>&pageSize=<enc "100">…`) exposes a numeric
  `AuctionItemId`, `TotalBids`, "Current Bid : 5.00", per-item staggered
  `hdn_item_N_EndDate`, lot number, title, SKU, description, image — one
  request per auction though (96 × ~1.3 MB on WI).
- So discover() uses the site-wide ITEM search instead:
  `GET /Public/GlobalSearch/GetGlobalSearchResults?pageNumber=1&pagesize=100
  &filter=Current&sortBy=enddate_asc&search=<term>` (XHR; plain params —
  the `/GlobalSearch/GetEncryptUrl` step the UI takes first is not needed).
  Returns item cards grouped under "Auction : <auction title>": numeric item
  id (`carouselExampleControls_<id>`), `AuctionItemDetail` href with the two
  encrypted tokens, "Lot - 45662", title ("Lot of 60 Metal Folding Chairs
  with Cart"), "SKU# : 583206", "Current Bid : 165.00", Starts/Ends
  `data-auc-date="10/12/2026 10:16:00"`, thumbnail. `Pager_TotalPages` +
  "Showing 1 - 44 of 44 entries" for paging. No bid count on these cards.
  **A result page is checked against its own count line** (2026-12-30): it
  shows one card per entry of "Showing A - B of N" (the untouched Obenauf
  capture: 3 of 3; the trimmed December captures note 12 of 12 and 100 of
  1 - 100). A different card count (cut-off page, renamed card markup), no
  count line and no "No Data Available", cards that all fail to parse, or
  "N > B" with the pager input gone while more pages are wanted is a failed
  fetch — never a short or empty result.
  `filter=Past&sortBy=enddate_desc` gives closed items with "Final Bid : 5.00"
  and a "Sold" label (no dates on the card) → `sold_sweep()`.
- Detail: `GET /Public/Auction/AuctionItemDetail?pageNumber=<enc "0">
  &pageSize=<enc "0">&AuctionItemId=<enc>&AuctionId=<enc>` — ALL FOUR params
  are required (dropping the page tokens 302s even with a Referer). Has
  `TotalBids`, "Current Bid : 165.00", `data-enddate="2026-10-12 10:16:00 AM"`,
  `hdn_Description`, title. Used by `poll()`.
- Encrypted ids are deterministic (the same plaintext always gives the same
  token: "0" = `WddRnDis30ojx01x46RicQ==`, "1" = `pf6Q+hJtdeleDd9FfYpy9w==`,
  "100" = `O5OaPaZE1XrTjGtTQItkaw==` on both tenants) and never change for a
  lot. `source_lot_id` = `"<AuctionId token>|<AuctionItemId token>"` —
  exactly what the detail URL needs and nothing a poll row lacks (poll rows
  carry no `raw`). `|` is not a base64 character. The numeric item id is
  kept in `raw["maxanet"]["item_id"]`.
- Timezone: every date the platform renders is America/Chicago — the
  platform's own `/bundles/publicscripts` does
  `moment.tz(inputdate, "MM-DD-YYYY HH:mm:ss", "America/Chicago")` for both
  tenants, and both servers' `data-nowdate` read 11:47 AM while UTC was
  16:47. So USGovBid is Central too, not Eastern (the probe brief's guess).
- robots.txt: neither `bid.*` host serves one (404). `www.usgovbid.com`'s
  (WordPress) says `Crawl-delay: 30`; we honour that for `bid.usgovbid.com`
  as well via `register_host_interval` (every request to that host waits
  ≥ 30 s). `www.wisconsinsurplus.com` has no crawl-delay (1 s floor).
- Money: USD, "165.00" / "1,234.00", read from the card's price element
  (`.List-winning-info`) only — a title that says "high bid: 99999" sets
  nothing. One strict amount (`base.parse_amount`, `$`/`USD` allowed); a
  price line that is there but unreadable refuses the card.
- Stop rule: a 401/403/407/429 or a 200 page that is not a search partial
  (challenge, login) ends the sweep at once — no search for the remaining
  terms. poll() stops the batch on the same answers.

raw keys (stable, read by the web layer): `title`, `city`, `state`,
`category` (the auction's type when known, else None), `image_url`, `url`,
`currency`, plus `maxanet` (item_id, lot_number, sku, auction_title,
auction_token, item_token, start/end local strings, price_label, …).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from recorder.models import Observation
from recorder.sources.base import (
    FURNITURE_TERMS, REFUSAL_STATUSES, PollBudget, SourceFetchFailed, is_furniture_text, local_to_utc,
    parse_amount, polite_get,
)

SITE_TZ = ZoneInfo("America/Chicago")
PAGE_ZERO_TOKEN = "WddRnDis30ojx01x46RicQ=="
PAGE_SIZE = 100
MAX_SEARCH_PAGES = 5       # per term, discover (Current)
SOLD_SWEEP_PAGES = 1       # per term, sold_sweep (Past, newest first)
XHR_HEADERS = {"X-Requested-With": "XMLHttpRequest"}
LOT_ID_SEP = "|"

# The amount group takes the sign and every digit, dot and comma after the
# label, so an unreadable amount ("-5.00", "1.250,00") is SEEN and refused.
_MONEY_RE = re.compile(r"\b(Current|Final|High|Winning)\s*Bid\s*:\s*((?:USD\s*)?[-+$]?\s*[\d.,]*\d)", re.I)
_ITEM_ID_RE = re.compile(r"carouselExampleControls_(\d+)")
_SHOWING_RE = re.compile(
    r"Showing\s*(?:&nbsp;|\s)*([\d,]+)\s*-\s*([\d,]+)\s*of\s*([\d,]+)(?:&nbsp;|\s)*entries")
NO_DATA_MARKER = "No Data Available"
SITE_MARKER = "/Public/"       # every Maxanet page links into its own /Public/ routes
_TOTAL_PAGES_RE = re.compile(r'id="Pager_TotalPages"[^>]*value="(\d+)"')
_STATE_NAMES = {
    "wisconsin": "WI", "illinois": "IL", "minnesota": "MN", "iowa": "IA", "michigan": "MI",
    "new jersey": "NJ", "new york": "NY", "pennsylvania": "PA", "indiana": "IN", "ohio": "OH",
}


def _money(text: str | None) -> Decimal | None:
    """ONE strict amount ("165.00", "1,234.00", "$165.00"), else None."""
    return parse_amount(text) if isinstance(text, str) else None


def _local_to_utc(text: str | None, fmt: str) -> datetime | None:
    if not text:
        return None
    try:
        local = datetime.strptime(text.strip(), fmt)
    except ValueError:
        return None
    return local_to_utc(local, SITE_TZ)


def parse_auc_date(text: str | None) -> datetime | None:
    """`data-auc-date="10/12/2026 10:16:00"` (America/Chicago) → UTC."""
    return _local_to_utc(text, "%m/%d/%Y %H:%M:%S")


def parse_enddate(text: str | None) -> datetime | None:
    """`data-enddate="2026-10-12 10:16:00 AM"` (America/Chicago) → UTC."""
    return _local_to_utc(text, "%Y-%m-%d %I:%M:%S %p")


def _city_state(auction_title: str | None) -> tuple[str | None, str | None]:
    """'#26-1410 - Wisconsin Dept. of Military Affairs - Camp Douglas, WI'
    → ('Camp Douglas', 'WI'). Best effort: the last ' - ' segment, when it
    looks like 'City, ST' or 'City, Statename'."""
    if not auction_title:
        return None, None
    tail = auction_title.split(" - ")[-1].strip()
    m = re.match(r"^(.+?),\s*([A-Za-z .]+)$", tail)
    if not m:
        return None, None
    city, st = m.group(1).strip(), m.group(2).strip()
    if len(st) == 2 and st.isupper():
        return city, st
    code = _STATE_NAMES.get(st.lower())
    return (city, code) if code else (None, None)


def _tokens(href: str) -> tuple[str | None, str | None]:
    qs = parse_qs(urlparse(unescape(href)).query)
    auction = qs.get("AuctionId", [None])[0]
    item = qs.get("AuctionItemId", [None])[0]
    return (unquote(auction) if auction else None), (unquote(item) if item else None)


def lot_id_for(auction_token: str, item_token: str) -> str:
    return f"{auction_token}{LOT_ID_SEP}{item_token}"


def split_lot_id(lot_id: str) -> tuple[str, str] | None:
    if LOT_ID_SEP not in lot_id:
        return None
    a, _, b = lot_id.partition(LOT_ID_SEP)
    return (a, b) if a and b else None


def _redirected_to_not_found(resp) -> bool:
    """requests follows Maxanet's 302 → /Public/Error/NotFound silently;
    spot it from the final URL or the redirect history."""
    final_url = str(getattr(resp, "url", "") or "")
    if "/Error/NotFound" in final_url:
        return True
    return any(getattr(r, "status_code", None) in (301, 302) and
               "/Error/NotFound" in str(getattr(r, "headers", {}).get("Location", ""))
               for r in (getattr(resp, "history", None) or []))


def _is_furniture_text(text: str) -> bool:
    return is_furniture_text(text or "")


def _plain_text(html: str | None) -> str | None:
    """Description HTML → one line of text (stands in for an empty title)."""
    if not html:
        return None
    return re.sub(r"\s+", " ", BeautifulSoup(html, "html.parser").get_text(" ")).strip()[:200] or None


def _full_image(src: str | None) -> str | None:
    if not src:
        return None
    return re.sub(r"-\d+x\d+(\.[a-z]+)$", r"\1", src)


# --- global search partial ----------------------------------------------

_AUCTION_H4_RE = re.compile(r"Auction\s*:\s*(.+)", re.S)


def parse_search(html: str) -> tuple[list[dict], int, int | None]:
    """(item cards, total_pages, total_entries) from GetGlobalSearchResults."""
    page = parse_search_page(html)
    return page["items"], page["total_pages"] or 1, page["shown"][2] if page["shown"] else None


def parse_search_page(html: str) -> dict:
    """`parse_search` plus what the completeness check needs: `cards` (card
    elements on the page, parsed or not), `shown` ((first, last, total) of
    the "Showing A - B of N entries" line, or None) and `total_pages` (None
    when the pager input is not on the page)."""
    soup = BeautifulSoup(html, "html.parser")
    m_pages = _TOTAL_PAGES_RE.search(html)
    m_show = _SHOWING_RE.search(html)
    items: list[dict] = []
    cards_seen = 0
    for group in soup.find_all("div", class_="search-listitem"):
        cards = group.find_all("div", class_="bg-white", recursive=False)
        # cards are sometimes wrapped one level deeper
        for card in cards or group.select("div.bg-white.border"):
            cards_seen += 1
            item = _parse_card(card, _auction_title(card, group))
            if item:
                items.append(item)
    return {
        "items": items, "cards": cards_seen,
        "total_pages": int(m_pages.group(1)) if m_pages else None,
        "shown": tuple(int(g.replace(",", "")) for g in m_show.groups()) if m_show else None,
    }


def _auction_title(card, group=None) -> str | None:
    """The auction header a card sits under: the nearest earlier "Auction :"
    <h4> of the card's OWN result group (`div.search-listitem`; the header is
    a sibling block of the cards). One page lists several auctions. An <h4>
    inside a card is that card's lot label (seller-written on some tenants)
    and is never a header; a group with no header gives None, not the header
    of the group before it."""
    if group is None:
        group = card.find_parent("div", class_="search-listitem")
    for h4 in card.find_all_previous("h4"):
        if group is not None and group not in h4.parents:
            return None                      # left the card's own group
        owner = h4.find_parent("div", class_="bg-white")
        if owner is not None and (group is None or group in owner.parents):
            continue                         # another card's lot label
        m = _AUCTION_H4_RE.match(unescape(h4.get_text(" ", strip=True)))
        if m:
            return m.group(1)
    return None


def _parse_card(card, auction_title: str | None) -> dict | None:
    carousel = card.find("div", id=_ITEM_ID_RE)
    item_id = _ITEM_ID_RE.search(carousel["id"]).group(1) if carousel else None
    link = card.find("a", href=re.compile(r"AuctionItemDetail"))
    if link is None:
        return None
    auction_token, item_token = _tokens(link["href"])
    if not auction_token or not item_token:
        return None
    lot_el = card.select_one("span.linkbuttons")
    title_el = card.select_one(".auction-Itemlist-Title a")
    sku_el = card.select_one("p.category-info")
    # The price is read from the price element only: the title and the lot
    # label are seller-written and may say "high bid: 99999".
    price_el = card.select_one(".List-winning-info")
    m_money = _MONEY_RE.search(price_el.get_text(" ", strip=True)) if price_el else None
    if m_money and _money(m_money.group(2)) is None:
        return None                          # a price line we cannot read: the card is refused
    starts = ends = None
    for p in card.select("p.bid-content-date"):
        span = p.find("span", class_="local-date-time")
        if not span or not span.has_attr("data-auc-date"):
            continue
        label = p.get_text(" ", strip=True).lower()
        if "end" in label:
            ends = span["data-auc-date"]
        elif "start" in label:
            starts = span["data-auc-date"]
    img = card.find("img")
    sold = bool(card.find(string=re.compile(r"^\s*Sold\s*$")))
    return {
        "item_id": item_id,
        "auction_token": auction_token,
        "item_token": item_token,
        "lot_number": unescape(lot_el.get_text(" ", strip=True)) if lot_el else None,
        "title": unescape(title_el.get_text(" ", strip=True)) if title_el else None,
        "sku": unescape(sku_el.get_text(" ", strip=True)) if sku_el else None,
        "auction_title": auction_title,
        "price_label": m_money.group(1).title() if m_money else None,
        "price": _money(m_money.group(2)) if m_money else None,
        "starts_local": starts,
        "ends_local": ends,
        "sold_label": sold,
        "image_url": _full_image(img["src"]) if img and img.has_attr("src") else None,
        "detail_href": unescape(link["href"]),
    }


# --- item detail page ----------------------------------------------------

def parse_detail(html: str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    bids = soup.find("input", id="TotalBids")
    if bids is None:
        return None
    title_el = soup.select_one(".auction-Itemlist-Title a") or soup.select_one(".auction-Itemlist-Title")
    lot_el = soup.select_one(".Itemlist-Lottitle")
    if lot_el is None:
        # detail breadcrumb: <a href="…AuctionItems?AuctionId=…">#26-1410 …</a> / <span>Lot - 45662</span>
        crumb = soup.find("a", href=re.compile(r"AuctionItems\?AuctionId="))
        lot_el = crumb.find_next("span", class_="font-weight-600") if crumb else None
    end_el = soup.find(attrs={"data-enddate": True})
    now_el = soup.find("input", id="nowDate")
    bid_block = soup.find("span", id=re.compile(r"^CurrentBidAmount"))
    m_money = _MONEY_RE.search(bid_block.get_text(" ", strip=True)) if bid_block else None
    if m_money and _money(m_money.group(2)) is None:
        return None                          # the bid block holds a price we cannot read
    if m_money is None:
        m_money = _MONEY_RE.search(soup.get_text(" ", strip=True))
    desc = soup.find("input", id="hdn_Description")
    img = soup.select_one(".carousel-item img[src]")
    auction_title_el = (soup.find("a", href=re.compile(r"AuctionItems\?AuctionId="))
                        or soup.select_one(".auctionDetail-title a"))
    sold = bool(soup.find(string=re.compile(r"^\s*Sold\s*$")))
    return {
        "title": unescape(title_el.get_text(" ", strip=True)) if title_el else None,
        "lot_number": unescape(lot_el.get_text(" ", strip=True)) if lot_el else None,
        "auction_title": unescape(auction_title_el.get_text(" ", strip=True)) if auction_title_el else None,
        "bid_count": int(bids["value"]) if str(bids.get("value", "")).isdigit() else None,
        "price_label": m_money.group(1).title() if m_money else None,
        "price": _money(m_money.group(2)) if m_money else None,
        "end_local": end_el["data-enddate"] if end_el else None,
        "now_local": now_el["data-nowdate"] if now_el and now_el.has_attr("data-nowdate") else None,
        "description_html": unescape(desc["value"])[:2000] if desc and desc.has_attr("value") else None,
        "image_url": _full_image(img["src"]) if img else None,
        "sold_label": sold,
    }


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


class MaxanetSource:
    """Parameterised by HOST + SOURCE; subclasses set both (and a crawl delay)."""

    HOST: str = ""
    SOURCE: str = ""
    SITE_NAME: str = ""
    last_poll_stats: dict | None = None      # read by the CLI for the source breaker
    # A tenant that leaves the item Title field empty (Obenauf: the text is
    # only in the detail page's description) sets this. An untitled card is
    # then kept on the site search's word — it was returned for a
    # FURNITURE_TERMS query — at no extra request; poll() reads the detail
    # page anyway and takes the title from the description. A card that HAS
    # a title is filtered by it on every tenant.
    KEEP_UNTITLED_CARDS: bool = False

    def __init__(self):
        self._session: requests.Session | None = None

    # -- transport -------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{self.HOST}{path}"

    def session(self) -> requests.Session | None:
        """Warm session (cookies from /Public). None when the landing page
        itself cannot be fetched — the caller treats that as a fetch failure."""
        if self._session is not None:
            return self._session
        sess = requests.Session()
        try:
            resp = polite_get(self._url("/Public"), session=sess)
        except requests.exceptions.RequestException as e:
            print(f"[{self.SOURCE}] RECORDER ERROR: landing page request failed: {e}")
            return None
        if resp.status_code != 200:
            print(f"[{self.SOURCE}] RECORDER ERROR: landing page HTTP {resp.status_code}")
            return None
        self._session = sess
        return sess

    def _get(self, path: str, params: dict | None = None, *, xhr: bool = True,
             referer: str = "/Public") -> requests.Response | None:
        sess = self.session()
        if sess is None:
            return None
        headers = {"Referer": self._url(referer)}
        if xhr:
            headers.update(XHR_HEADERS)
        try:
            return polite_get(self._url(path), params=params, headers=headers, session=sess,
                              timeout=(10, 120))
        except requests.exceptions.RequestException as e:
            print(f"[{self.SOURCE}] RECORDER ERROR: {path} request failed: {e}")
            return None

    def _search_page(self, term: str, filter_: str, sort_by: str,
                     page: int) -> tuple[list[dict], int | None] | None:
        """(items, total_pages) — total_pages None when the page says more
        entries exist but carries no pager. None = this search failed (the
        sweep goes on to the next term). Raises SourceFetchFailed when the
        site refused us or the page is not a complete result page: the sweep
        stops there, no further request."""
        what = f"search {term!r} {filter_} p{page}"
        resp = self._get("/Public/GlobalSearch/GetGlobalSearchResults", {
            "pageNumber": page, "pagesize": PAGE_SIZE, "filter": filter_,
            "sortBy": sort_by, "search": term,
        }, referer="/Public/GlobalSearch")
        if resp is None:
            return None
        if resp.status_code in REFUSAL_STATUSES:
            raise SourceFetchFailed(f"{what} refused — HTTP {resp.status_code}; sweep stopped", url=self.HOST)
        if resp.status_code != 200:
            print(f"[{self.SOURCE}] RECORDER ERROR: {what} HTTP {resp.status_code}")
            return None
        parsed = parse_search_page(resp.text)
        items, cards, shown = parsed["items"], parsed["cards"], parsed["shown"]
        if shown is None:
            if NO_DATA_MARKER in resp.text and not items:
                return [], 1
            raise SourceFetchFailed(
                f"{what} — not a search result page (no \"Showing A - B of N entries\" line and no "
                f"\"{NO_DATA_MARKER}\"): a block, a login page or shape drift; sweep stopped")
        first, last, total = shown
        stated = 0 if total == 0 else last - first + 1
        if cards != stated:
            raise SourceFetchFailed(
                f"{what} — shape drift or a cut-off page: it says \"Showing {first} - {last} of {total} "
                f"entries\" ({stated} cards) and holds {cards}; sweep stopped")
        if cards and not items:
            raise SourceFetchFailed(
                f"{what} — shape drift: none of the {cards} cards on the page could be read "
                "(detail link or price line changed); sweep stopped")
        if len(items) < cards:
            print(f"[{self.SOURCE}] RECORDER ERROR: {what} — {cards - len(items)} of {cards} cards "
                  "skipped (no detail link, or a price line that is not an amount)")
        total_pages = parsed["total_pages"]
        if total_pages is None and last >= total:
            total_pages = page                # the last page, by its own count line
        return items, total_pages

    def _sweep(self, filter_: str, sort_by: str, max_pages: int) -> tuple[dict[str, dict], bool]:
        """Dedup'd items across every FURNITURE_TERMS query; any_ok tells
        whether at least one query fetched."""
        found: dict[str, dict] = {}
        any_ok = False
        if self.session() is None:            # no landing page: no search is sent
            return found, any_ok
        for term in FURNITURE_TERMS:
            page = 1
            while page <= max_pages:
                got = self._search_page(term, filter_, sort_by, page)
                if got is None:
                    break
                any_ok = True
                items, total_pages = got
                for it in items:
                    lid = lot_id_for(it["auction_token"], it["item_token"])
                    found.setdefault(lid, it)
                if total_pages is None:
                    if page < max_pages:
                        raise SourceFetchFailed(
                            f"search {term!r} {filter_} p{page} — cut-off page: more entries than shown "
                            "and no pager; sweep stopped")
                    break
                if page >= total_pages or not items:
                    break
                page += 1
        return found, any_ok

    # -- observations ----------------------------------------------------

    def _in_scope(self, item: dict) -> bool:
        if self.KEEP_UNTITLED_CARDS and not item.get("title"):
            return True
        return _is_furniture_text(f"{item.get('title') or ''} {item.get('lot_number') or ''}")

    def _observation_from_card(self, item: dict, *, status: str | None = None) -> Observation:
        end_date = parse_auc_date(item.get("ends_local"))
        if status is None:
            now = datetime.now(timezone.utc)
            status = "closed" if (item.get("sold_label") or (end_date is not None and end_date <= now)) else "active"
        city, state = _city_state(item.get("auction_title"))
        raw = {
            "title": item.get("title"),
            "city": city,
            "state": state,
            "category": None,
            "image_url": item.get("image_url"),
            "url": self._url(item["detail_href"]) if item.get("detail_href") else None,
            "currency": "USD",
            "site": self.SITE_NAME,
            "maxanet": item,
        }
        return Observation(
            source=self.SOURCE,
            source_lot_id=lot_id_for(item["auction_token"], item["item_token"]),
            status=status,
            raw=_jsonable(raw),
            current_bid=item.get("price"),
            bid_count=None,
            end_date=end_date,
        )

    def discover(self) -> list[Observation]:
        found, any_ok = self._sweep("Current", "enddate_asc", MAX_SEARCH_PAGES)
        if not any_ok:
            raise SourceFetchFailed(
                f"discover() aborted — all {len(FURNITURE_TERMS)} FURNITURE_TERMS searches failed",
                url=self.HOST)
        out = [
            self._observation_from_card(it)
            for it in found.values()
            if self._in_scope(it)
        ]
        if not out:
            print(f"[{self.SOURCE}] WARNING: discover() matched 0 furniture items "
                  f"(site search returned {len(found)} candidates)")
        return out

    def detail_url(self, lot_id: str) -> str | None:
        parts = split_lot_id(lot_id)
        if parts is None:
            return None
        auction_token, item_token = parts
        from urllib.parse import quote
        return self._url(
            "/Public/Auction/AuctionItemDetail"
            f"?pageNumber={quote(PAGE_ZERO_TOKEN, safe='')}&pageSize={quote(PAGE_ZERO_TOKEN, safe='')}"
            f"&AuctionItemId={quote(item_token, safe='')}&AuctionId={quote(auction_token, safe='')}"
        )

    def _fetch_detail(self, lot_id: str) -> tuple[int | None, dict | None]:
        url = self.detail_url(lot_id)
        if url is None:
            print(f"[{self.SOURCE}] RECORDER ERROR: malformed source_lot_id {lot_id!r} (expected 'auction|item')")
            return None, None
        resp = None
        for attempt in (1, 2):
            sess = self.session()
            if sess is None:
                return None, None
            try:
                resp = polite_get(url, session=sess, timeout=(10, 120),
                                  headers={"Referer": self._url("/Public")})
            except requests.exceptions.RequestException as e:
                print(f"[{self.SOURCE}] RECORDER ERROR: detail request failed: {e}")
                return None, None
            if not _redirected_to_not_found(resp):
                break
            # A 302 → /Error/NotFound means "unknown item" OR "session cookie
            # lost". Re-warm the session once; a second NotFound is the item.
            if attempt == 1:
                self._session = None
                continue
            return 302, None
        if resp.status_code != 200:
            return resp.status_code, None
        parsed = parse_detail(resp.text)
        if parsed is None:
            print(f"[{self.SOURCE}] RECORDER ERROR: detail for {lot_id!r} — unrecognised page shape")
            if SITE_MARKER not in resp.text:
                return 403, None             # HTTP 200 but not a page of this site: a challenge or login wall
        return 200, parsed

    def poll(self, lots: list[dict]) -> list[Observation]:
        if not lots:
            return []
        now = datetime.now(timezone.utc)
        budget = PollBudget()
        observations: list[Observation] = []
        for lot in lots:
            if budget.exhausted:
                print(f"[{self.SOURCE}] RECORDER ERROR: poll() aborted after "
                      f"{budget.consecutive} consecutive failures — {budget.stats(len(lots))}")
                break
            lot_id = str(lot["source_lot_id"])
            status_code, detail = self._fetch_detail(lot_id)
            if detail is not None:
                budget.record(True)
                end_date = parse_enddate(detail.get("end_local"))
                closed = detail.get("sold_label") or (detail.get("price_label") == "Final") \
                    or (end_date is not None and end_date <= now)
                city, state = _city_state(detail.get("auction_title"))
                raw = {
                    "title": detail.get("title") or _plain_text(detail.get("description_html")),
                    "city": city, "state": state, "category": None,
                    "image_url": detail.get("image_url"), "url": self.detail_url(lot_id),
                    "currency": "USD", "site": self.SITE_NAME, "maxanet": detail,
                }
                observations.append(Observation(
                    source=self.SOURCE, source_lot_id=lot_id,
                    status="closed" if closed else "active",
                    raw=_jsonable(raw), current_bid=detail.get("price"),
                    bid_count=detail.get("bid_count"), end_date=end_date,
                ))
                continue
            if status_code in (302, 404):
                # Maxanet answers 302 → /Error/NotFound for an unknown item
                budget.record(True)
                end_date = lot.get("end_date")
                if end_date is not None and end_date <= now:
                    observations.append(Observation(
                        source=self.SOURCE, source_lot_id=lot_id, status="gone",
                        raw={"recorder_probe": {"result": "not_found", "http_status": status_code,
                                                "url": self.detail_url(lot_id)}},
                    ))
                continue
            budget.record(False)
            if status_code in REFUSAL_STATUSES:
                budget.aborted = True
                print(f"[{self.SOURCE}] RECORDER ERROR: poll() stopped — the site refused {lot_id!r} "
                      f"(HTTP {status_code} or a challenge page); no further request in this batch — "
                      f"{budget.stats(len(lots))}")
                break
        self.last_poll_stats = budget.stats(len(lots))
        return observations

    def sold_sweep(self) -> list[Observation]:
        """Past-filter search, newest close first, first page per term. Cards
        carry 'Final Bid : X' + a Sold label but NO dates — `end_date` stays
        None here; `poll()` on a tracked lot records the exact close."""
        try:
            found, any_ok = self._sweep("Past", "enddate_desc", SOLD_SWEEP_PAGES)
        except SourceFetchFailed as e:
            print(f"[{self.SOURCE}] RECORDER ERROR: sold_sweep() stopped — {e}; 0 observations")
            return []
        if not any_ok:
            print(f"[{self.SOURCE}] RECORDER ERROR: sold_sweep() — every search failed, 0 observations")
            return []
        return [
            self._observation_from_card(it, status="closed")
            for it in found.values()
            if self._in_scope(it)
        ]
