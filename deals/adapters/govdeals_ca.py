"""GovDeals Canada (govdeals.ca) — the Canadian rows of the GovDeals maestro sweep.

Verified live 2026-12-10 (tests/deals/fixtures/govdeals_ca/SOURCE.md):
govdeals.ca is not a separate catalog. It is the same Liquidity Services app,
business "GD", showing the lots whose country is Canada. The search endpoint the
GovDeals adapter already calls returns those lots in its normal sweep
(`country: "CAN"`, `currencyCode: "CAD"`); it ignores the site's own country
facet filter, so the filter is applied here, on the rows.

So this adapter sends exactly the GovDeals request (same host, path, headers,
body) and keeps the Canadian rows. Every lot it yields is priced in CAD: a
Canadian row with any other currency is refused, never relabelled.
"""
import sys
import time
from datetime import datetime
from typing import Iterator

from deals.adapters.govdeals import GovDealsAdapter
from deals.models import Lot

SITE = "govdeals_ca"
CURRENCY = "CAD"
# robots.txt of www.govdeals.ca: `Crawl-delay: 5` for every user agent.
PACE_SECONDS = 5.0


def is_canadian(raw: dict) -> bool:
    """A govdeals.ca lot: located in Canada and not an AllSurplus ("GI") row."""
    return (raw.get("country") or "").strip().upper() == "CAN" \
        and (raw.get("businessId") or "").strip().upper() != "GI"


def to_ca_lot(lot: Lot) -> Lot:
    """Stamp a mapped GovDeals lot as govdeals_ca. Currency fails loud:
    `mapping.asset_to_lot` reads a missing currencyCode as USD, which is wrong
    for a Canadian lot, so the raw value must say CAD outright."""
    code = (lot.raw.get("currencyCode") or "").strip().upper()
    if code != CURRENCY:
        raise ValueError(f"govdeals_ca lot {lot.native_id} has currency {code or 'missing'!r}, not CAD")
    lot.site = SITE
    lot.currency_code = CURRENCY
    return lot


class GovDealsCaAdapter(GovDealsAdapter):
    site = SITE

    def _search_page(self, category_ids: str, search_text: str, page: int, rows: int = 120) -> list[dict]:
        time.sleep(PACE_SECONDS)
        return super()._search_page(category_ids, search_text, page, rows)

    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None) -> Iterator[Lot]:
        for lot in super().discover(category_ids=category_ids, search_text=search_text,
                                    max_pages=max_pages, end_before=end_before):
            if not is_canadian(lot.raw):
                continue
            try:
                yield to_ca_lot(lot)
            except ValueError as e:
                print(f"[discover] skipping bad record: {e}", file=sys.stderr)
