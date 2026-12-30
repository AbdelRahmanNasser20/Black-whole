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
        count is kept.
    `GET /Mobile/AuctionLot?id=N` — the lot page (HTML).
- **Some lots are only mirrored here and are bid on GovDeals.** Their page
  says "This lot is auctioned on a third-party auction site" with a
  govdeals.com link, their price here never leaves the starting bid, and
  the feed has no flag for it. The `govdeals` source owns those lots, so
  discover() reads the lot page of every furniture match and skips them
  (1 of the 2 chair lots probed).
- Open-lot fields used: `LotID` (`source_lot_id`), `LotName` (title),
  `ItemName` (category), `LotDescription`, `VIN`, `CurrentPrice` (the
  buy-now price on a `BuyNowOnly` lot), `NumberOfBids`, `ClosingDateTime`,
  `LotEnded`, `AttachmentID` (thumbnail), `LotLocationLine3` ("City ST zip").
- Timezone: `ClosingDateTime` ("12/30/2026 04:00 PM") is naive
  **America/Denver**. Proof: the response `Date` header plus the row's
  `RemainingSeconds` is the absolute close (20:47:19 GMT + 7,961 s =
  23:00:00 UTC = 4:00 PM MST) — tested on every fixture row.
- Scope: `FURNITURE_TERMS` on title + category + description, minus lots
  with a `VIN` (vehicle descriptions say "seating").
- Lot page for buyers: `https://spoaucv2.dts.utah.gov/Mobile/AuctionLot?id=<LotID>`.
- A closed lot leaves the open feed. With a sale it shows in the sold feed
  (same day in the capture; the exact lag is not measured, hence
  `GONE_GRACE`). An unknown id is in neither.

raw keys (stable, read by the web layer): `title`, `city`, `state`,
`category`, `image_url`, `url`, `currency`, plus the untouched feed record
under `utah_surplus` (open) or `utah_surplus_sold` (sold, with
`bid_history_total` when fetched).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import requests

from recorder.models import Observation
from recorder.sources.base import FURNITURE_TERMS, SourceFetchFailed, polite_get, polite_post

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

_CITY_STATE_RE = re.compile(r"^\s*(.+?)\s+([A-Z]{2})\s+\d{5}")


def _money(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _parse_close(value: Any) -> datetime | None:
    """`ClosingDateTime` (naive America/Denver) → tz-aware UTC."""
    try:
        local = datetime.strptime(str(value or ""), "%m/%d/%Y %I:%M %p")
    except ValueError:
        return None
    return local.replace(tzinfo=SITE_TZ).astimezone(timezone.utc)


def _is_furniture(rec: dict) -> bool:
    if rec.get("VIN"):
        return False
    text = " ".join(str(rec.get(k) or "") for k in ("LotName", "ItemName", "LotDescription")).lower()
    return any(term in text for term in FURNITURE_TERMS)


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
    return THIRD_PARTY_MARKER in resp.text


def _bid_count(lot_id: str) -> int | None:
    rows = _table(BIDHISTORY_URL, {"lotId": int(lot_id)})
    return None if rows is None else len(rows)


def _lot_url(lot_id: Any) -> str:
    return f"{LOT_URL}?id={lot_id}"


def _image_url(rec: dict) -> str | None:
    return f"{FRONTEND_URL}/Mobile/ShowThumbImage/{rec['AttachmentID']}" if rec.get("AttachmentID") else None


def _to_observation(rec: dict) -> Observation:
    place = _CITY_STATE_RE.match(rec.get("LotLocationLine3") or "")
    raw = {
        "title": rec.get("LotName"),
        "city": place.group(1) if place else None,
        "state": place.group(2) if place else "UT",
        "category": rec.get("ItemName"),
        "image_url": _image_url(rec),
        "url": _lot_url(rec.get("LotID")),
        "currency": "USD",
        "utah_surplus": rec,
    }
    bids = rec.get("NumberOfBids")
    return Observation(
        source=SOURCE,
        source_lot_id=str(rec["LotID"]),
        status="closed" if rec.get("LotEnded") else "active",
        raw=raw,
        current_bid=_money(rec.get("CurrentPrice")),
        bid_count=bids if isinstance(bids, int) else None,
        end_date=_parse_close(rec.get("ClosingDateTime")),
    )


def _sold_observation(rec: dict, lot: dict) -> Observation:
    lot_id = str(rec["LotID"])
    raw = {
        "title": None,                      # the sold feed has no title
        "city": None,
        "state": "UT",
        "category": rec.get("Rubric"),
        "image_url": _image_url(rec),
        "url": _lot_url(lot_id),
        "currency": "USD",
        "utah_surplus_sold": rec,
    }
    bid_count = _bid_count(lot_id)
    if bid_count is not None:
        raw["bid_history_total"] = bid_count
    return Observation(
        source=SOURCE, source_lot_id=lot_id, status="closed", raw=raw,
        current_bid=_money(rec.get("Price")), bid_count=bid_count,
        end_date=lot.get("end_date"),       # `DateSold` is a date only; keep the close we tracked
    )


class UtahSurplusSource:
    SOURCE = SOURCE

    def discover(self) -> list[Observation]:
        records = _table(LOTS_URL, {})
        if records is None:
            raise SourceFetchFailed("discover() aborted — open-lot feed failed", url=LOTS_URL)
        matched = [r for r in records if r.get("LotID") is not None and _is_furniture(r)]
        out: list[Observation] = []
        for rec in matched:
            third_party = _is_third_party(str(rec["LotID"]))
            if third_party is None:
                raise SourceFetchFailed(f"discover() aborted — lot page {rec['LotID']} failed", url=LOT_URL)
            if not third_party:
                out.append(_to_observation(rec))
        print(f"[{SOURCE}] discover: {len(records)} open lots, {len(matched)} furniture matches, "
              f"{len(matched) - len(out)} on a third-party site (skipped), {len(out)} kept")
        return out

    def poll(self, lots: list[dict]) -> list[Observation]:
        if not lots:
            return []
        records = _table(LOTS_URL, {})
        if records is None:
            raise SourceFetchFailed("poll() aborted — open-lot feed failed", url=LOTS_URL)
        open_by_id = {str(r.get("LotID")): r for r in records}
        observations: list[Observation] = []
        missing: list[dict] = []
        for lot in lots:
            rec = open_by_id.get(str(lot["source_lot_id"]))
            if rec is not None:
                observations.append(_to_observation(rec))
            else:
                missing.append(lot)
        if not missing:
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
        sold_by_id = {str(r.get("LotID")): r for r in sold}
        for lot in missing:
            lot_id = str(lot["source_lot_id"])
            rec = sold_by_id.get(lot_id)
            end_date = lot.get("end_date")
            if rec is not None:
                observations.append(_sold_observation(rec, lot))
            elif end_date is not None and end_date + GONE_GRACE <= now:
                observations.append(Observation(
                    source=SOURCE, source_lot_id=lot_id, status="gone",
                    raw={"recorder_probe": {"result": "not_found", "http_status": 200, "url": SOLD_URL}},
                ))
        return observations

    def sold_sweep(self) -> list[Observation]:
        """Nothing: a sold row has a category name and a price but no title,
        so `FURNITURE_TERMS` cannot scope it. `poll()` reads the sold feed
        for the lots discover() tracked."""
        return []
