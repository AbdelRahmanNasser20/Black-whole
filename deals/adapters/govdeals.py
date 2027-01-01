import sys, os, time, uuid, requests
from datetime import datetime, timezone
from typing import Iterator
from deals.models import Lot, Snapshot, lot_key
from deals.mapping import asset_to_lot, photo_paths_to_urls

# reuse the proven maestro key-resolver + constants from the existing extractor
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "auction_extractors"))
import govdeals_chairs_extraction as _g   # noqa: E402

# Liquidity Services runs GovDeals ("GD") and AllSurplus ("GI") on the same
# maestro host and key. Verified live 2026-10-02: a search body with top-level
# "businessId": "GI" returns only AllSurplus lots (~1,470 live, USD/EUR/GBP/
# ZAR/...); the detail endpoint needs {"businessId": "GI"} for a GI lot (GD →
# empty shell); the bidbox ignores its business segment. "AD" lots are US
# GovDeals lots — there is no separate AD sweep.
_ORIGINS = {"GD": "https://www.govdeals.com", "GI": "https://www.allsurplus.com"}


class GovDealsAdapter:
    site = "govdeals"

    def __init__(self, business_id: str = "GD"):
        self.business_id = business_id
        # HTTP status of the last fetch_detail (204 = purged / no such pair).
        self.last_detail_status: int | None = None

    def _headers(self) -> dict:
        origin = _ORIGINS.get(self.business_id, _ORIGINS["GD"])
        return {"x-api-key": _g._resolve_maestro_key(), "x-user-id": "-1",
                "x-api-correlation-id": str(uuid.uuid4()), "Content-Type": "application/json",
                "Origin": origin, "Referer": origin + "/",
                "User-Agent": _g._BROWSER_UA}

    def _search_body(self, category_ids: str, search_text: str, page: int, rows: int = 120) -> dict:
        body = {"categoryIds": category_ids, "searchText": search_text, "isQAL": False,
                "page": page, "displayRows": rows, "sortField": "auctionclose", "sortOrder": "asc",
                "requestType": "search", "responseStyle": "fullResponse", "facets": [], "facetsFilter": ""}
        if self.business_id != "GD":
            # GD keeps the exact body it has always sent (tested byte-identical).
            body["businessId"] = self.business_id
        return body

    def _search_page(self, category_ids: str, search_text: str, page: int, rows: int = 120) -> list[dict]:
        body = self._search_body(category_ids, search_text, page, rows)
        r = requests.post(f"{_g.MAESTRO_URL}{_g.MAESTRO_SEARCH_PATH}", json=body,
                          headers=self._headers(), timeout=30)
        r.raise_for_status()
        return r.json().get("assetSearchResults") or []

    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None) -> Iterator[Lot]:
        for page in range(1, max_pages + 1):
            batch = self._search_page(category_ids, search_text, page)
            if not batch:
                return
            for raw in batch:
                try:
                    lot = asset_to_lot(raw)
                except ValueError as e:
                    print(f"[discover] skipping bad record {raw.get('assetId')}: {e}", file=sys.stderr)
                    continue
                if end_before is not None and lot.end_utc >= end_before:
                    continue
                yield lot

    def refetch(self, keys: list[tuple[int, int, int]]) -> dict[str, Snapshot]:
        wanted = {lot_key(*k) for k in keys}
        found: dict[str, Snapshot] = {}
        # sweep the auctionclose-sorted firehose until we've matched all wanted keys or run dry
        for page in range(1, 60):
            batch = self._search_page("", "", page)
            if not batch:
                break
            for raw in batch:
                try:
                    lot = asset_to_lot(raw)
                except ValueError as e:
                    print(f"[refetch] skipping bad record {raw.get('assetId')}: {e}", file=sys.stderr)
                    continue
                k = lot_key(lot.asset_id, lot.account_id, lot.auction_id)
                if k in wanted and k not in found:
                    found[k] = Snapshot(lot.asset_id, lot.account_id, lot.auction_id,
                                        datetime.now().astimezone(),
                                        lot.bid_count, lot.current_bid, lot.end_utc, lot.status)
            if len(found) == len(wanted):
                break
        return found

    def closing(self, until: datetime, *, rows: int = 500, max_pages: int = 6
                ) -> tuple[dict[str, Snapshot | None], datetime]:
        """Every lot that closes before `until`, from the close-sorted list.

        Returns (lots by key, the close time the read reached). A row that does
        not parse maps to None: the lot is there, so it is not closed. A failed
        request raises: a half-read list must never look like "these lots are gone".
        """
        found: dict[str, Snapshot | None] = {}
        reached = datetime.max.replace(tzinfo=timezone.utc)
        now = datetime.now().astimezone()
        for page in range(1, max_pages + 1):
            if page > 1:
                time.sleep(1.0)
            batch = self._search_page("", "", page, rows)
            last_end = None
            for raw in batch:
                k = lot_key(int(raw["assetId"]), int(raw["accountId"]), int(raw.get("auctionId") or 0))
                try:
                    lot = asset_to_lot(raw)
                except ValueError as e:
                    print(f"[closing] unreadable row {k}: {e}", file=sys.stderr)
                    found[k] = None
                    continue
                last_end = lot.end_utc
                found[k] = Snapshot(lot.asset_id, lot.account_id, lot.auction_id, now,
                                    lot.bid_count, lot.current_bid, lot.end_utc, lot.status)
            if len(batch) < rows:
                return found, reached                 # the whole list was read
            if last_end is not None and last_end > until:
                return found, last_end
            reached = last_end or reached
        return found, reached

    def fetch_detail(self, asset_id: int, account_id: int) -> dict:
        """Per-lot detail from maestro. The body {businessId, siteId} is load-bearing:
        without it the endpoint still 200s but returns assetPhotos=[].

        A purged lot (or a wrong asset/account pair) answers 204 with no body:
        returned as `{}` (like `fetch_bid_state`), with `last_detail_status`
        = 204 so callers that must tell "purged" from "empty JSON" still can."""
        r = requests.post(f"{_g.MAESTRO_URL}/assets/{asset_id}/{account_id}/false",
                          json={"businessId": self.business_id, "siteId": 1},
                          headers=self._headers(), timeout=30)
        self.last_detail_status = getattr(r, "status_code", None)
        r.raise_for_status()
        return r.json() if r.content else {}

    def fetch_bid_state(self, asset_id: int, account_id: int, auction_id: int) -> dict:
        """Live bid state for one lot — the ONLY endpoint that names a bidder.

        The search firehose carries `highBidder` (a numeric id) but no name;
        this one adds `highBidderUsername` masked to two characters, plus the
        competition signals `visitors` / `hits` / `watcherCount`. Costs one
        request per lot, so it's driven off a target list (see
        `store.bidder_targets`), never the whole sweep.

        Same asset-then-account arg order as the lot URL and `fetch_detail` —
        swapped args return an empty body, not an error.
        """
        r = requests.get(f"{_g.MAESTRO_URL}/bids/bidbox/{self.business_id}/{asset_id}/{account_id}/{auction_id}",
                         headers=self._headers(), timeout=30)
        r.raise_for_status()
        return r.json() if r.content else {}

    def fetch_gallery(self, asset_id: int, account_id: int) -> list[str]:
        try:
            detail = self.fetch_detail(asset_id, account_id)
        except Exception as e:
            print(f"[gallery] fetch failed for {asset_id}/{account_id}: {e}", file=sys.stderr)
            return []
        return photo_paths_to_urls(detail.get("assetPhotos") or [])
