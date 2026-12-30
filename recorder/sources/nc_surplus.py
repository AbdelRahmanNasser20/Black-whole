"""NC State Surplus Property (`recoup.bid.assetworks.com`) source adapter —
AssetWorks "Bid" on Oracle APEX. NOT the AssetWorks PHP iBid that Illinois
runs (`ibid_il.py`): no `browse.php` / `item.php` here, nothing to share.

LIVE RECON (verified 2026-12-30):

- The NC Department of Administration page
  `www.doa.nc.gov/divisions/state-surplus-property` links "Online Bidding" to
  `https://recoup.bid.assetworks.com/bid/f?p=2501:4000` — APEX 24.1.7 app
  2501 (`apex.env`), ORDS on Tomcat, footer "Copyright AssetWorks USA, Inc."
- `robots.txt` is HTTP 404 on the host (`/robots.txt` and `/bid/robots.txt`):
  no rules, no Crawl-delay. We still wait 2 s between requests
  (`register_host_interval`). No CAPTCHA, no bot wall, listings and lot pages
  are public (`APP_USER: "nobody"`); only bidding needs an account.
- Terms & Conditions (`f?p=2501:3003`): bidding, sale and payment rules only —
  nothing about automated access or copying. They do say the close can move:
  "auctions may automatically extend due to last-minute bid activity", so
  `poll()` re-reads the end date every time.
- Listing: the landing page `GET /bid/f?p=2501:4000` renders an EMPTY Cards
  region and loads it with the APEX region fetch:
  `POST /bid/wwv_flow.ajax?p_context=2501:4000:<session>` (form-encoded:
  `p_flow_id`, `p_flow_step_id`, `p_instance`, `p_request=PLUGIN=<ajaxIdentifier>`,
  `p_json={"regions":[{"id","ajaxIdentifier","fetchData":{"version":1,
  "firstRow","maxRows"}}],"salt"}`). Session id, salt, region id, ajax
  identifier and the column order all come from the landing page, and the
  POST needs the landing page's `ORA_WWV_APP_2501` cookie — one
  `requests.Session` per sweep. The answer is the bare fragment
  `"fetchedData":{"values":[[...]],"firstRow":1,"totalRows":365}` (no outer
  braces). One call returned the whole catalog (365 rows) although it asked
  for 100; the adapter still walks `firstRow` until `totalRows` is reached.
  Lots are counted by distinct `AUCTION_ID`, not by rows: a page that brings
  no new id (a server that ignores `firstRow`) or fewer distinct lots than
  `totalRows` is a failed fetch.
  Sending `pageItems` with the page's protected-item checksum answered
  `ORA-20987 Checksum format error`; the fetch works without it.
- Card columns: `AUCTION_ID`, `CARD_DESC` (title, usually ending ", City, NC"),
  `CARD_TEXT` (category), `CARD_INITIALS` ("Featured" or null), `CARD_TITLE1`
  (image URL), `CARD_PRICE` ("$5,005.05"), `END_DATE` ("01/11/2027 11:18:00"),
  `APEX$FULL_CARD_LINK`. **No bid count and no description on a card.**
  `CARD_PRICE` is the current bid, or the OPENING amount while a lot has no
  bid (66011: card "$100.00", lot page start amount 100, no bidder) — the
  card cannot tell the two apart. discover() stores it as `current_bid`
  with `bid_count=None`; poll() reads the lot page and is exact.
- Lot page: `GET /bid/f?p=2501:4001::::4001:AI_STORE,P4001_BPN,P4001_AUCTION_ID:NCS,4000,<id>`
  — a server-rendered form; every fact is a `P4001_*` input: `DESCRIPTION`
  (title), `START_DATE`, `END_DATE`, `CURRENT_BIDDER` (public display name),
  `CURRENT_BID_AMT` ("$2.75", blank = no bid yet), `CURRENT_BID_DATE`,
  `AUCTION_NUMBER`, `ITEM_NUMBER`, `CATEGORY`, `EXTENDED_DESCRIPTION` (HTML),
  `ADDRESS_1`, `CITY`, `STATE`, `COUNTY`, `ZIP`, `AUCTION_START_AMT`,
  `IS_EXPIRED_BIT`, `IS_SUSPENDED_BIT`, `RELIST_CNT`. The page also carries
  the leading bidder's name and id and a staff e-mail (`CURRENT_BIDDER`,
  `CURRENT_BIDDER_ID`, `CREATOR`, `CREATOR_ID`): **never stored** — `raw`
  keeps the `ITEM_KEEP` allow-list only. **Not sealed**: the
  current bid is public while the lot is live. **No bid count anywhere** —
  `bid_count` is 0 when the page shows no current bid, else None.
- Closed lot: the same page keeps answering after the close with
  `IS_EXPIRED_BIT=1`, the final `CURRENT_BID_AMT` and the end date (65000,
  closed 2026-11-23, read on 2026-12-30). There is no public closed/awarded
  list, so `sold_sweep()` is `[]` and finals come from `poll()`. The Agency
  "reserves the right to reject any or all bids" — the final bid is the high
  bid at close, not a confirmed award.
- Unknown id (99999999): HTTP 200 with a 5 KB "Error processing condition."
  alert page and no `P4001_*` items → `gone` once past `end_date`. Any other
  page without `P4001_AUCTION_ID` is drift or a block: a failure, never gone.
  A 401/403/407/429, or a 200 page that is not this APEX app at all (no
  `pFlowId`: a challenge or login wall), ends poll() at once — no further
  request in that call.
- Time zone: the landing page states "All Auction times are based on Eastern
  Standard Time"; the pages print naive wall-clock "MM/DD/YYYY HH:MM:SS".
  Read as America/New_York (DST-aware), converted to UTC. Proven on December
  pages only — re-verify after 2027-03-14 (recorder/README.md). A wall time
  that does not exist in that zone (02:30 on the spring-forward day) reads
  None: if the server really runs on fixed EST, that is the first sign.
- Scope: every lot in the site's FURNITURE category, plus any lot whose card
  title matches `FURNITURE_TERMS`. 365 live lots / 30 FURNITURE / 31 kept at
  probe time. discover() costs 2 requests; no lot page is fetched there.
- IDs: `source_lot_id` = the numeric `AUCTION_ID` as a string ("66011");
  ASCII digits only, checked before the id goes into a link.
- Bad rows: a card with no usable id, a title that is not text or an
  unreadable price is skipped and counted (one log line per sweep); every
  in-scope card refused is a failed fetch.
- Money: USD, one strict amount (`base.parse_amount`). Location: the lot page's `CITY`/`STATE`; discover() takes the
  city from the title's ", City, NC" tail when it is there (else None).

raw keys (stable, read by the web layer): `title`, `city`, `state`,
`category`, `image_url`, `url`, `currency`, plus the card row by column name
under `card` (discover) or the lot page's `ITEM_KEEP` items under `item` and
its photo links under `images` (poll). Item values are cut at
`FIELD_MAX_CHARS` (the description repeats long boilerplate).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from recorder.models import Observation
from recorder.sources.base import (
    REFUSAL_STATUSES, PollBudget, RowRefused, SourceFetchFailed, is_furniture_text, local_to_utc,
    parse_amount, polite_get, polite_post, register_host_interval,
)

SOURCE = "nc_surplus"

HOST = "recoup.bid.assetworks.com"
BASE_URL = f"https://{HOST}/bid"
APP_ID = "2501"
HOME_PAGE = "4000"
HOME_URL = f"{BASE_URL}/f?p={APP_ID}:{HOME_PAGE}"
AJAX_URL = f"{BASE_URL}/wwv_flow.ajax"
FURNITURE_CATEGORY = "FURNITURE"
SITE_TZ = ZoneInfo("America/New_York")
PAGE_SIZE = 100          # the Cards region's own `pageSize`
MAX_PAGES = 20
FIELD_MAX_CHARS = 2000
NOT_FOUND_MARKER = "Error processing condition."
CARD_COLUMNS = ("AUCTION_ID", "CARD_DESC", "CARD_TEXT", "CARD_TITLE1", "CARD_PRICE", "END_DATE")
# Every page of this APEX app carries it (lot page, landing page, the "Error
# processing condition." page). A 200 page without it is not the site.
APP_MARKER = "pFlowId"
# The lot-page items kept in raw["item"]: what the code reads plus plain lot
# facts. An allow-list on purpose — the page also has the leading bidder's
# display name and id, a staff e-mail and a staff user id.
ITEM_KEEP = tuple(f"P4001_{name}" for name in (
    "AUCTION_ID", "ITEM_ID", "AUCTION_NUMBER", "ITEM_NUMBER", "DESCRIPTION", "EXTENDED_DESCRIPTION",
    "CATEGORY", "HAS_TITLE_FLAG", "START_DATE", "END_DATE", "CURRENT_BID_AMT", "CURRENT_BID_DATE",
    "CURRENT_BID_INCREMENT", "AUCTION_START_AMT", "RESERVE_PRICE_BIT", "BUY_NOW_BIT",
    "ADDRESS_1", "CITY", "STATE", "COUNTY", "ZIP",
    "IS_ACTIVE_BIT", "IS_EXPIRED_BIT", "IS_SUSPENDED_BIT", "RELIST_CNT",
))

# No robots.txt on the host (404), so no published Crawl-delay: 2 s by choice.
register_host_interval(HOST, 2.0)

_CITY_RE = re.compile(r",\s*([A-Za-z][A-Za-z .'\-]*?),\s*N\.?C\.?\s*$")
_CARDS_INIT = "apex.widget.templateReportRegionInit("
_LOT_ID_RE = re.compile(r"[0-9]{1,12}\Z")       # ASCII digits (`str.isdigit` takes any Unicode digit)


def item_url(lot_id: str) -> str:
    return f"{BASE_URL}/f?p={APP_ID}:4001::::4001:AI_STORE,P4001_BPN,P4001_AUCTION_ID:NCS,{HOME_PAGE},{lot_id}"


def _money(value: Any) -> Decimal | None:
    """ONE strict amount ("$5,005.05"), else None — digits are never glued."""
    return parse_amount(value)


def _price(value: Any, lot_id: str) -> Decimal | None:
    """None for an empty cell; RowRefused for one that holds something that
    is not an amount — never a lot stored as "no price"."""
    if value is None or value == "":
        return None
    amount = _money(value)
    if amount is None:
        raise RowRefused(f"lot {lot_id}: unreadable price {str(value)[:40]!r}")
    return amount


def _lot_id(value: Any) -> str | None:
    """`AUCTION_ID` as ASCII digits, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    text = str(value)
    return text if _LOT_ID_RE.match(text) else None


def parse_site_time(text: str | None) -> datetime | None:
    """'01/11/2027 09:57:00' (site wall clock, US Eastern) → aware UTC."""
    if not isinstance(text, str):
        return None
    try:
        local = datetime.strptime(text.strip(), "%m/%d/%Y %H:%M:%S")
    except ValueError:
        return None
    return local_to_utc(local, SITE_TZ)


def _is_furniture_text(text: Any) -> bool:
    return is_furniture_text(text)


# --- landing page + cards ------------------------------------------------

def parse_home(html: str) -> dict | None:
    """What the Cards fetch needs from the landing page, or None when the
    page is not the bid home (drift, block, maintenance)."""
    soup = BeautifulSoup(html, "html.parser")
    instance, salt = soup.find(id="pInstance"), soup.find(id="pSalt")
    start = html.find(_CARDS_INIT)
    if instance is None or salt is None or start < 0:
        return None
    try:
        config, _ = json.JSONDecoder().raw_decode(html, start + len(_CARDS_INIT))
        columns = {name: spec["index"] for name, spec in config["columns"][0].items()}
        tokens = {"instance": instance["value"], "salt": salt["value"],
                  "region_id": config["regionId"], "ajax_id": config["ajaxIdentifier"], "columns": columns}
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    if any(c not in columns for c in CARD_COLUMNS):
        return None
    return tokens


def parse_cards(text: str, columns: dict[str, int]) -> tuple[list[dict], int] | None:
    """(card rows keyed by column name, totalRows), or None when the body is
    not a Cards answer."""
    body = text.strip()
    if not body.startswith("{"):
        body = "{" + body + "}"          # the site answers a bare `"fetchedData":{...}`
    try:
        parsed = json.loads(body)
        fetched = parsed.get("fetchedData") or parsed["regions"][0]["fetchedData"]
        rows = [{name: row[i] for name, i in columns.items()} for row in fetched["values"]]
        return rows, int(fetched["totalRows"])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def _fetch_catalog() -> list[dict]:
    """Every live card on the site, one per lot id. Raises SourceFetchFailed
    on any fetch failure, page-shape drift, a repeated page or a catalog
    with fewer distinct lots than the site states."""
    session = requests.Session()
    try:
        resp = polite_get(HOME_URL, session=session)
    except requests.exceptions.RequestException as e:
        raise SourceFetchFailed(f"discover() aborted — landing page request failed: {e}", url=HOME_URL)
    if resp.status_code != 200:
        raise SourceFetchFailed(f"discover() aborted — landing page HTTP {resp.status_code}", url=HOME_URL)
    tokens = parse_home(resp.text)
    if tokens is None:
        raise SourceFetchFailed("discover() aborted — landing page shape not recognised")

    url = f"{AJAX_URL}?p_context={APP_ID}:{HOME_PAGE}:{tokens['instance']}"
    by_id: dict[str, dict] = {}
    fetched = bad = 0                     # rows received; rows without a usable id
    total = None
    for _ in range(MAX_PAGES):
        p_json = {"regions": [{"id": tokens["region_id"], "ajaxIdentifier": tokens["ajax_id"],
                               "fetchData": {"version": 1, "firstRow": fetched + 1, "maxRows": PAGE_SIZE}}],
                  "salt": tokens["salt"]}
        data = {"p_flow_id": APP_ID, "p_flow_step_id": HOME_PAGE, "p_instance": tokens["instance"],
                "p_debug": "", "p_request": f"PLUGIN={tokens['ajax_id']}", "p_json": json.dumps(p_json)}
        try:
            resp = polite_post(url, data=data, session=session,
                               headers={"X-Requested-With": "XMLHttpRequest", "Referer": HOME_URL})
        except requests.exceptions.RequestException as e:
            raise SourceFetchFailed(f"discover() aborted — cards request failed: {e}", url=AJAX_URL)
        if resp.status_code != 200:
            raise SourceFetchFailed(f"discover() aborted — cards HTTP {resp.status_code}", url=AJAX_URL)
        page = parse_cards(resp.text, tokens["columns"])
        if page is None:
            raise SourceFetchFailed(f"discover() aborted — cards answer not recognised: {resp.text[:120]!r}")
        page_rows, total = page
        fetched += len(page_rows)
        before, bad_before = len(by_id), bad
        for row in page_rows:
            lot_id = _lot_id(row.get("AUCTION_ID"))
            if lot_id is None:
                bad += 1
            else:
                by_id.setdefault(lot_id, row)
        if len(by_id) == before and bad - bad_before < len(page_rows):   # ids on the page, none new
            raise SourceFetchFailed(
                f"discover() aborted — the server sent a page with no new lot ({len(by_id)} distinct lots "
                f"of {total} stated after {fetched} rows): the same page again, not the whole catalog")
        if fetched >= total or not page_rows:
            break
    if fetched and not by_id:
        raise SourceFetchFailed(
            f"discover() aborted — shape drift: none of {fetched} cards has a usable AUCTION_ID")
    if total is None or len(by_id) + bad < total:
        raise SourceFetchFailed(
            f"discover() aborted — cards stopped at {len(by_id)} distinct lots of {total} stated")
    if bad:
        print(f"[{SOURCE}] RECORDER ERROR: discover() — {bad} of {fetched} cards skipped (no usable AUCTION_ID)")
    return list(by_id.values())


def _card_observation(card: dict) -> Observation:
    """Raises RowRefused for a card with no usable id, a title that is not
    text or an unreadable price."""
    lot_id = _lot_id(card.get("AUCTION_ID"))
    if lot_id is None:
        raise RowRefused(f"card without a usable AUCTION_ID ({str(card.get('AUCTION_ID'))[:40]!r})")
    title = card.get("CARD_DESC")
    if title is None:
        title = ""
    if not isinstance(title, str):
        raise RowRefused(f"lot {lot_id}: CARD_DESC is not text ({str(title)[:40]!r})")
    m_city = _CITY_RE.search(title)
    raw = {
        "title": title,
        "city": m_city.group(1).strip() if m_city else None,
        "state": "NC",
        "category": card.get("CARD_TEXT"),
        "image_url": card.get("CARD_TITLE1"),
        "url": item_url(lot_id),
        "currency": "USD",
        "card": card,
    }
    return Observation(
        source=SOURCE, source_lot_id=lot_id, status="active", raw=raw,
        current_bid=_price(card.get("CARD_PRICE"), lot_id), bid_count=None,
        end_date=parse_site_time(card.get("END_DATE")),
    )


# --- lot page --------------------------------------------------------------

def parse_item(html: str) -> dict | None:
    """The lot page's `P4001_*` items + photo links, or None when the page is
    not a lot page."""
    soup = BeautifulSoup(html, "html.parser")
    fields: dict[str, str] = {}
    for el in soup.find_all(["input", "textarea"], id=re.compile(r"^P4001_")):
        value = el.get("value") if el.name == "input" else el.get_text()
        fields[el["id"]] = (value or "")[:FIELD_MAX_CHARS]
    if not fields.get("P4001_AUCTION_ID"):
        return None
    images: list[str] = []
    for img in soup.find_all("img", src=re.compile(r"opsimages.*_IMAGE\.", re.I)):
        if img["src"] not in images:
            images.append(img["src"])
    return {"fields": fields, "images": images}


def _fetch_item(lot_id: str, session: requests.Session) -> tuple[str, dict | None]:
    """('ok', parsed) | ('not_found', None) | ('failed', None) |
    ('refused', None) — the site turned us away; the caller stops asking."""
    url = item_url(lot_id)
    try:
        resp = polite_get(url, session=session)
    except requests.exceptions.RequestException as e:
        print(f"[{SOURCE}] RECORDER ERROR: lot {lot_id} request failed: {e}")
        return "failed", None
    if resp.status_code != 200:
        print(f"[{SOURCE}] RECORDER ERROR: lot {lot_id} HTTP {resp.status_code}")
        return ("refused" if resp.status_code in REFUSAL_STATUSES else "failed"), None
    if APP_MARKER not in resp.text:
        print(f"[{SOURCE}] RECORDER ERROR: lot {lot_id} — HTTP 200 but not a page of this site "
              "(challenge or login wall)")
        return "refused", None
    parsed = parse_item(resp.text)
    if parsed is not None and parsed["fields"]["P4001_AUCTION_ID"] == lot_id:
        return "ok", parsed
    if parsed is None and NOT_FOUND_MARKER in resp.text:
        return "not_found", None
    print(f"[{SOURCE}] RECORDER ERROR: lot {lot_id} — unrecognised page shape")
    return "failed", None


def _item_observation(lot_id: str, parsed: dict) -> Observation:
    f = parsed["fields"]
    current_bid = _price(f.get("P4001_CURRENT_BID_AMT"), lot_id)
    raw = {
        "title": f.get("P4001_DESCRIPTION"),
        "city": f.get("P4001_CITY") or None,
        "state": f.get("P4001_STATE") or "NC",
        "category": f.get("P4001_CATEGORY"),
        "image_url": (parsed["images"] or [None])[0],
        "url": item_url(lot_id),
        "currency": "USD",
        "item": {k: f[k] for k in ITEM_KEEP if k in f},
        "images": parsed["images"],
    }
    return Observation(
        source=SOURCE, source_lot_id=lot_id,
        status="closed" if f.get("P4001_IS_EXPIRED_BIT") == "1" else "active",
        raw=raw, current_bid=current_bid,
        bid_count=0 if current_bid is None and not f.get("P4001_CURRENT_BIDDER") else None,
        end_date=parse_site_time(f.get("P4001_END_DATE")),
    )


class NCSurplusSource:
    SOURCE = SOURCE
    last_poll_stats: dict | None = None      # read by the CLI for the source breaker

    def discover(self) -> list[Observation]:
        catalog = _fetch_catalog()
        out: list[Observation] = []
        refused = 0
        for card in catalog:
            if not (card.get("CARD_TEXT") == FURNITURE_CATEGORY or _is_furniture_text(card.get("CARD_DESC"))):
                continue
            try:
                out.append(_card_observation(card))
            except RowRefused as e:
                refused += 1
                if refused == 1:
                    print(f"[{SOURCE}] RECORDER ERROR: discover() — card skipped: {e}")
        if refused and not out:
            raise SourceFetchFailed(
                f"discover() aborted — shape drift: all {refused} furniture cards were unreadable")
        print(f"[{SOURCE}] discover(): {len(out)} furniture lots of {len(catalog)} live site-wide"
              + (f", {refused} unreadable (skipped)" if refused else ""))
        return out

    def poll(self, lots: list[dict]) -> list[Observation]:
        if not lots:
            return []
        now = datetime.now(timezone.utc)
        session = requests.Session()
        budget = PollBudget()
        observations: list[Observation] = []
        for lot in lots:
            if budget.exhausted:
                print(f"[{SOURCE}] RECORDER ERROR: poll() aborted after "
                      f"{budget.consecutive} consecutive failures — {budget.stats(len(lots))}")
                break
            lot_id = str(lot["source_lot_id"])
            if not _LOT_ID_RE.match(lot_id):
                continue
            result, parsed = _fetch_item(lot_id, session)
            if result == "ok":
                try:
                    observations.append(_item_observation(lot_id, parsed))
                except RowRefused as e:
                    print(f"[{SOURCE}] RECORDER ERROR: poll() — lot skipped: {e}")
                    result = "failed"
            budget.record(result not in ("failed", "refused"))
            if result == "refused":
                budget.aborted = True
                print(f"[{SOURCE}] RECORDER ERROR: poll() stopped — the site refused lot {lot_id}; "
                      f"no further request in this batch — {budget.stats(len(lots))}")
                break
            if result == "not_found":
                end_date = lot.get("end_date")
                if end_date is not None and end_date <= now:
                    observations.append(Observation(
                        source=SOURCE, source_lot_id=lot_id, status="gone",
                        raw={"recorder_probe": {"result": "not_found", "http_status": 200,
                                                "url": item_url(lot_id)}},
                    ))
        self.last_poll_stats = budget.stats(len(lots))
        return observations

    def sold_sweep(self) -> list[Observation]:
        """The site has no public closed/awarded list — finals come from
        `poll()` (the lot page keeps its final bid after the close)."""
        return []
