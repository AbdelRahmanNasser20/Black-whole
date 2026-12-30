"""Utah State Surplus (`spoaucv2.dts.utah.gov`) source adapter — Web Data
Corporation "Surplus Property Software" (ASP.NET MVC 5 + jQuery on IIS).

NOT the MNBid software. The 2026-12-10 recon guessed AuctionSoftware.com
from a page marker: the SignalR hub here is named `mnBidHub` (Minnesota ran
this vendor before it moved). There is no React bundle, no separate API host
and no `Origin` check, so nothing is shared with `mnbid.py`.

LIVE RECON (verified 2026-12-30, logged out, 17 requests, every one HTTP 200
except robots.txt):

- `robots.txt` is 404 (no rules, no Crawl-delay) — the 1 s per-host floor
  applies. `/` 302s to the legacy `/secure/default.aspx`, which redirects to
  `/Mobile/`, the live site. No bot wall, no CAPTCHA; a login is needed only
  to bid. Terms (`POST /Mobile/LoadTerms`, "Auction Terms", posted
  5/15/2026) cover bidding, payment and removal only; § 6 says the site's
  information falls under the Utah public-records act. Nothing on automated
  access.
- Every data call is a POST that answers a JSON **string** holding JSON
  (`"{\\r\\n  \\"Table\\": [...]}"`); `{"Table": []}` is the clean empty
  answer. A JSON request body binds the same as the site's form posts.
    `POST /Mobile/GetLotsDataJs` `{}` — the WHOLE open catalog in one call
        (67 lots, 190 KB; 13 furniture matches at probe time).
    `POST /Mobile/GetSoldLotsDataJs` `{"year","make","model" (""),
        "taxonomyID": "-1", "fromDate", "toDate" (MM/DD/YYYY, inclusive)}` —
        sold lots: `LotID`, `Rubric` (the category name, NO title),
        `Price`, `DateSold` (date only). 55 rows for 14 days.
    `POST /Mobile/GetLotBidHistoryJs` `{"lotId": N}` — one row per bid; it
        still answers after close. Rows hold bidder ids, so only the row
        count is kept. After the first failed answer poll() asks this route
        no more in that call.
    `GET /Mobile/AuctionLot?id=N` — the lot page (HTML).
- **Some lots are only mirrored here and are bid on GovDeals.** Their page
  says "This lot is auctioned on a third-party auction site" with a
  govdeals.com link, their price here never leaves the starting bid, and
  the feed has no flag for it (the two chair rows of the capture differ in
  no field that says so). The `govdeals` source owns those lots, so
  discover() reads the lot page of every furniture match and skips them
  (1 of the 2 chair lots probed). At most `MAX_LOT_PAGES` lot pages per
  discover(), soonest close first; a match past the budget is NOT recorded
  in that sweep (it could be a mirror) and the count is logged.
- Open-lot fields used: `LotID` (`source_lot_id`), `LotName` (title),
  `ItemName` (category), `LotDescription`, `VIN`, `CurrentPrice` (the
  buy-now price on a `BuyNowOnly` lot), `NumberOfBids`, `ClosingDateTime`,
  `LotEnded`, `AttachmentID` (thumbnail), `LotLocationLine3` ("City ST zip").
- Timezone: `ClosingDateTime` ("12/30/2026 04:00 PM") is naive
  **America/Denver**. Proof: the response `Date` header plus the row's
  `RemainingSeconds` is the absolute close (20:47:19 GMT + 7,961 s =
  23:00:00 UTC = 4:00 PM MST) — tested on every fixture row.
- Scope: `base.is_furniture_text` on title + category + description, minus
  lots whose `VIN` field holds a VIN (vehicle descriptions say "seating";
  "N/A", "0", "-" are placeholders, not a VIN).
- Bad rows: a row with no usable `LotID` or an unreadable price is skipped
  and counted (one log line per sweep). Rows but no `LotID`/`LotName` key on
  any of them, or every match refused, is a failed fetch — never `[]`.
- Lot page for buyers: `https://spoaucv2.dts.utah.gov/Mobile/AuctionLot?id=<LotID>`.
- A closed lot leaves the open feed. With a sale it shows in the sold feed
  (same day in the capture; the exact lag is not measured, hence
  `GONE_GRACE`). An unknown id is in neither.

raw keys (stable, read by the web layer): `title`, `city`, `state`,
`category`, `image_url`, `url`, `currency`, plus the feed record under
`utah_surplus` (open) or `utah_surplus_sold` (sold, with `bid_history_total`
when fetched). The record is stored as served minus any key that names a
person (`_PRIVATE_KEY_RE`: bidder, winner, buyer, e-mail, phone, …) — the
feeds carry none today.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import requests

from recorder.models import Observation
from recorder.sources.base import (
    RowRefused, SourceFetchFailed, is_furniture_text, local_to_utc, parse_amount, polite_get, polite_post,
)

SOURCE = "utah_surplus"

FRONTEND_URL = "https://spoaucv2.dts.utah.gov"
LOTS_URL = f"{FRONTEND_URL}/Mobile/GetLotsDataJs"
SOLD_URL = f"{FRONTEND_URL}/Mobile/GetSoldLotsDataJs"
BIDHISTORY_URL = f"{FRONTEND_URL}/Mobile/GetLotBidHistoryJs"
LOT_URL = f"{FRONTEND_URL}/Mobile/AuctionLot"
SITE_TZ = ZoneInfo("America/Denver")
SOLD_LOOKBACK_DAYS = 14
# A lot missing from both feeds is `gone` only this long after its close, so
# a sold row that shows up late is not lost.
GONE_GRACE = timedelta(hours=24)
THIRD_PARTY_MARKER = "auctioned on a third-party auction site"
# Lot pages read per discover() (one per furniture match, to spot a GovDeals
# mirror). 13 matches of 67 lots at probe time; 60 s at the 1 s floor.
MAX_LOT_PAGES = 60

_CITY_STATE_RE = re.compile(r"^\s*(.+?)\s+([A-Z]{2})\s+\d{5}")
_LOT_ID_RE = re.compile(r"[0-9]{1,12}\Z")
_VIN_RE = re.compile(r"(?=.*\d)[A-HJ-NPR-Z0-9]{11,17}\Z")     # 17 since 1981, shorter before
_GOVDEALS_LINK_RE = re.compile(r"href=[\"'][^\"']*govdeals\.com", re.I)
_PRIVATE_KEY_RE = re.compile(r"bidder|winner|buyer|e-?mail|phone|indiv|user|contact", re.I)


def _money(value: Any) -> Decimal | None:
    """A finite amount >= 0 (number, or "$1,250.00"), else None."""
    return parse_amount(value)


def _price(rec: dict, key: str) -> Decimal | None:
    """None when the row has no price; RowRefused when it has one that
    cannot be read — never a row stored as "no price"."""
    value = rec.get(key)
    if value is None or value == "":
        return None
    amount = _money(value)
    if amount is None:
        raise RowRefused(f"lot {rec.get('LotID')!r}: unreadable {key} {str(value)[:40]!r}")
    return amount


def _lot_id(rec: dict) -> str | None:
    """`LotID` as ASCII digits, or None (missing, null, not a whole number)."""
    value = rec.get("LotID")
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    text = str(value)
    return text if _LOT_ID_RE.match(text) else None


def _public_record(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if not _PRIVATE_KEY_RE.search(str(k))}


def _parse_close(value: Any) -> datetime | None:
    """`ClosingDateTime` (naive America/Denver) → tz-aware UTC."""
    try:
        local = datetime.strptime(str(value or ""), "%m/%d/%Y %I:%M %p")
    except ValueError:
        return None
    return local_to_utc(local, SITE_TZ)


def _is_furniture(rec: dict) -> bool:
    if _VIN_RE.match(str(rec.get("VIN") or "").strip().upper()):
        return False
    return is_furniture_text(" ".join(str(rec.get(k) or "") for k in ("LotName", "ItemName", "LotDescription")))


def _table(url: str, payload: dict) -> list[dict] | None:
    """The answer's `Table` rows, or None on any failure (transport,
    non-200, a body that is not the JSON-in-a-string `{"Table": [...]}`)."""
    try:
        resp = polite_post(url, json=payload)
    except requests.exceptions.RequestException as e:
        print(f"[{SOURCE}] RECORDER ERROR: request failed: {e}")
        return None
    if resp.status_code != 200:
        print(f"[{SOURCE}] RECORDER ERROR: HTTP {resp.status_code} on {url}")
        return None
    try:
        body = json.loads(resp.json())
    except (ValueError, TypeError):
        print(f"[{SOURCE}] RECORDER ERROR: non-JSON response from {url}")
        return None
    if not isinstance(body, dict) or not isinstance(body.get("Table"), list):
        print(f"[{SOURCE}] RECORDER ERROR: unexpected response shape from {url}")
        return None
    return [r for r in body["Table"] if isinstance(r, dict)]


def _is_third_party(lot_id: str) -> bool | None:
    """True when the lot page sends bidders to another auction site, None
    when the page could not be read."""
    try:
        resp = polite_get(LOT_URL, params={"id": lot_id})
    except requests.exceptions.RequestException as e:
        print(f"[{SOURCE}] RECORDER ERROR: request failed: {e}")
        return None
    if resp.status_code != 200 or f'id="LotID" value="{lot_id}"' not in resp.text:
        print(f"[{SOURCE}] RECORDER ERROR: lot page {lot_id} unreadable (HTTP {resp.status_code})")
        return None
    text = re.sub(r"\s+", " ", resp.text).lower()
    return THIRD_PARTY_MARKER in text or bool(_GOVDEALS_LINK_RE.search(resp.text))


def _bid_count(lot_id: str) -> int | None:
    """The number of bids — the rows name bidders and are never kept."""
    if not _LOT_ID_RE.match(lot_id):
        return None
    rows = _table(BIDHISTORY_URL, {"lotId": int(lot_id)})
    return None if rows is None else len(rows)


def _lot_url(lot_id: Any) -> str:
    return f"{LOT_URL}?id={lot_id}"


def _image_url(rec: dict) -> str | None:
    attachment = rec.get("AttachmentID")
    if isinstance(attachment, bool) or not _LOT_ID_RE.match(str(attachment or "")):
        return None
    return f"{FRONTEND_URL}/Mobile/ShowThumbImage/{attachment}"


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _to_observation(rec: dict) -> Observation:
    """Raises RowRefused for a row with no usable `LotID` or an unreadable price."""
    lot_id = _lot_id(rec)
    if lot_id is None:
        raise RowRefused(f"row without a usable LotID ({str(rec.get('LotID'))[:40]!r})")
    place = _CITY_STATE_RE.match(_text(rec.get("LotLocationLine3")) or "")
    raw = {
        "title": _text(rec.get("LotName")),
        "city": place.group(1) if place else None,
        "state": place.group(2) if place else "UT",
        "category": _text(rec.get("ItemName")),
        "image_url": _image_url(rec),
        "url": _lot_url(lot_id),
        "currency": "USD",
        "utah_surplus": _public_record(rec),
    }
    bids = rec.get("NumberOfBids")
    return Observation(
        source=SOURCE,
        source_lot_id=lot_id,
        status="closed" if rec.get("LotEnded") is True else "active",
        raw=raw,
        current_bid=_price(rec, "CurrentPrice"),
        bid_count=bids if isinstance(bids, int) and not isinstance(bids, bool) and 0 <= bids < 10 ** 6 else None,
        end_date=_parse_close(rec.get("ClosingDateTime")),
    )


_ASK = object()     # _sold_observation: read the bid history (the default)


def _sold_observation(rec: dict, lot: dict, bid_count: Any = _ASK) -> Observation:
    lot_id = _lot_id(rec)
    if lot_id is None:
        raise RowRefused(f"sold row without a usable LotID ({str(rec.get('LotID'))[:40]!r})")
    raw = {
        "title": None,                      # the sold feed has no title
        "city": None,
        "state": "UT",
        "category": rec.get("Rubric"),
        "image_url": _image_url(rec),
        "url": _lot_url(lot_id),
        "currency": "USD",
        "utah_surplus_sold": _public_record(rec),
    }
    if bid_count is _ASK:
        bid_count = _bid_count(lot_id)
    if bid_count is not None:
        raw["bid_history_total"] = bid_count
    return Observation(
        source=SOURCE, source_lot_id=lot_id, status="closed", raw=raw,
        current_bid=_price(rec, "Price"), bid_count=bid_count,
        end_date=lot.get("end_date"),       # `DateSold` is a date only; keep the close we tracked
    )


def _by_lot_id(records: list[dict]) -> dict[str, dict]:
    """Rows keyed by lot id: the first row of an id wins, a row without a
    usable id is left out."""
    out: dict[str, dict] = {}
    for rec in records:
        lot_id = _lot_id(rec)
        if lot_id is not None:
            out.setdefault(lot_id, rec)
    return out


def _open_feed(what: str) -> dict[str, dict]:
    """The open catalog by lot id. Raises SourceFetchFailed when the fetch
    failed OR the feed has rows but not the keys we read (a renamed key must
    not look like "0 furniture lots")."""
    records = _table(LOTS_URL, {})
    if records is None:
        raise SourceFetchFailed(f"{what} aborted — open-lot feed failed", url=LOTS_URL)
    by_id = _by_lot_id(records)
    if records and (not by_id or not any(isinstance(r.get("LotName"), str) for r in records)):
        raise SourceFetchFailed(
            f"{what} aborted — shape drift: {len(records)} rows in the open-lot feed, "
            f"{len(by_id)} with a usable LotID, and LotID/LotName are missing on all of them "
            f"(keys seen: {sorted(records[0])[:8]})")
    if len(by_id) < len(records):
        print(f"[{SOURCE}] RECORDER NOTE: {what} — {len(records) - len(by_id)} of {len(records)} "
              "feed rows skipped (duplicate or no usable LotID)")
    return by_id


class UtahSurplusSource:
    SOURCE = SOURCE

    def discover(self) -> list[Observation]:
        by_id = _open_feed("discover()")
        far = datetime.max.replace(tzinfo=timezone.utc)
        matched = sorted((item for item in by_id.items() if _is_furniture(item[1])),
                         key=lambda item: _parse_close(item[1].get("ClosingDateTime")) or far)
        over_budget = max(0, len(matched) - MAX_LOT_PAGES)
        out: list[Observation] = []
        refused = third_party_count = 0
        for lot_id, rec in matched[:MAX_LOT_PAGES]:
            try:
                obs = _to_observation(rec)
            except RowRefused as e:
                refused += 1
                if refused == 1:
                    print(f"[{SOURCE}] RECORDER ERROR: discover() — row skipped: {e}")
                continue
            third_party = _is_third_party(lot_id)
            if third_party is None:
                raise SourceFetchFailed(f"discover() aborted — lot page {lot_id} failed", url=LOT_URL)
            if third_party:
                third_party_count += 1
            else:
                out.append(obs)
        if refused and refused == len(matched[:MAX_LOT_PAGES]):
            raise SourceFetchFailed(
                f"discover() aborted — shape drift: all {refused} furniture rows were unreadable")
        if over_budget:
            print(f"[{SOURCE}] RECORDER ERROR: discover() — {over_budget} of {len(matched)} furniture matches "
                  f"NOT read this sweep (budget: {MAX_LOT_PAGES} lot pages); they are not recorded")
        print(f"[{SOURCE}] discover: {len(by_id)} open lots, {len(matched)} furniture matches, "
              f"{third_party_count} on a third-party site (skipped), {refused} unreadable (skipped), "
              f"{len(out)} kept")
        return out

    def poll(self, lots: list[dict]) -> list[Observation]:
        if not lots:
            return []
        open_by_id = _open_feed("poll()")
        observations: list[Observation] = []
        missing: list[dict] = []
        refused = 0
        for lot in lots:
            rec = open_by_id.get(str(lot["source_lot_id"]))
            if rec is None:
                missing.append(lot)
                continue
            try:
                observations.append(_to_observation(rec))
            except RowRefused:
                refused += 1
        if not missing:
            if refused:
                print(f"[{SOURCE}] RECORDER ERROR: poll() — {refused} unreadable rows skipped")
            return observations
        now = datetime.now(timezone.utc)
        today = now.astimezone(SITE_TZ)
        sold = _table(SOLD_URL, {
            "year": "", "make": "", "model": "", "taxonomyID": "-1",
            "fromDate": (today - timedelta(days=SOLD_LOOKBACK_DAYS)).strftime("%m/%d/%Y"),
            "toDate": today.strftime("%m/%d/%Y"),
        })
        if sold is None:
            print(f"[{SOURCE}] RECORDER ERROR: poll() — sold feed failed, "
                  f"{len(missing)} lots not in the open feed left undecided")
            return observations
        sold_by_id = _by_lot_id(sold)
        ask_history = True          # False after the first failed bid-history answer
        for lot in missing:
            lot_id = str(lot["source_lot_id"])
            rec = sold_by_id.get(lot_id)
            end_date = lot.get("end_date")
            if rec is not None:
                bid_count = _bid_count(lot_id) if ask_history else None
                if ask_history and bid_count is None:
                    ask_history = False
                    print(f"[{SOURCE}] RECORDER ERROR: poll() — bid history failed for lot {lot_id}; "
                          "not asked again in this batch (closed lots keep bid_count=None)")
                try:
                    observations.append(_sold_observation(rec, lot, bid_count))
                except RowRefused:
                    refused += 1
            elif end_date is not None and end_date + GONE_GRACE <= now:
                observations.append(Observation(
                    source=SOURCE, source_lot_id=lot_id, status="gone",
                    raw={"recorder_probe": {"result": "not_found", "http_status": 200, "url": SOLD_URL}},
                ))
        if refused:
            print(f"[{SOURCE}] RECORDER ERROR: poll() — {refused} unreadable rows skipped")
        return observations

    def sold_sweep(self) -> list[Observation]:
        """Nothing: a sold row has a category name and a price but no title,
        so the furniture filter cannot scope it. `poll()` reads the sold feed
        for the lots discover() tracked."""
        return []
