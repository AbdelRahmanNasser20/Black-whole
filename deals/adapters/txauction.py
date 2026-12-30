"""TXAuction (Gaston & Sheehan Auctioneers, txauction.com) adapter.

The site runs on Auctioneer Software; the page parser, the transport and
``refetch`` are the platform's (``deals/adapters/auctioneersoftware.py``). This
module is the txauction tenant plus the one thing only it does: ``discover``
by keyword search.

Pages used (on top of the platform's ``/auctions`` and lot page):
  * ``/search?search=<term>&page=<n>`` — live lots only (the query filter is
    ``auction_lot_status=100, auction_status=[200]``), 25 per page.
    ``ROOT_QUERY['lots({…})'] = {total, lots:[{__ref}]}``. Search cards carry
    ``lot_location: null``, so the city/state/zip come from ``/auctions``.

Ids: native_id = ``"<auction_id>/<auction_lot_id>"``; the legacy trio is
``models.synth_ids("txauction", native_id, ordinal=10)`` → account_id = -10.

Lot ``title`` on this site is just "Lot 11"; the real text is the
description. ``derive_title`` takes its first sentence. Quantity follows the
"(500) MTS Seating …" prefix convention (see auction_extractors.quantity_infer).
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime
from functools import partial
from typing import Iterator

import requests  # noqa: F401  (tests patch txauction.requests.get)

from deals.adapters import auctioneersoftware as asw
from deals.adapters.auctioneersoftware import (  # noqa: F401  (this module's public names)
    RAW_MAX_BYTES, _query_value, _resolved_lot, _status, auction_index_total,
    extract_apollo_state, parse_auction_index, parse_catalog_page, parse_lot_page,
    parse_price, state_code)
from deals.models import Lot

SITE = "txauction"
ORDINAL = 10                    # permanent — feeds synth_ids account_id = -10
BASE_URL = "https://www.txauction.com"
SEARCH_PAGE_SIZE = 25           # server-fixed
DELAY_S = asw.DELAY_S
UA = "Mozilla/5.0 (BLACKWHOLE deal tracker; contact: abdel@black-whole.com)"
# tz "UTC": a time without an offset was always read as UTC here — unchanged.
TENANT = asw.Tenant(SITE, ORDINAL, BASE_URL, "TXAuction", "UTC",
                    user_agent=UA, title_from_description=True)

# Live-lot search is full-text over the description, so broad terms are cheap
# (the site has a few hundred live lots at a time). Non-chair hits (artwork
# that mentions a chair) are dropped later by the research profile.
SEARCH_TERMS = ["chair", "chairs", "banquet", "stackable", "stacking", "seating"]

lot_url = partial(asw.lot_url, TENANT)
card_to_lot = partial(asw.card_to_lot, tenant=TENANT)
lot_to_snapshot = partial(asw.lot_to_snapshot, tenant=TENANT)
derive_title = partial(asw.derive_title, fallback="TXAuction lot")


def search_url(term: str, page: int) -> str:
    return f"{BASE_URL}/search?{urllib.parse.urlencode({'search': term, 'page': page})}"


def parse_search_page(html: str) -> tuple[int, list[dict]]:
    """/search page → (total live hits, lot cards on this page)."""
    state = extract_apollo_state(html)
    res = _query_value(state["ROOT_QUERY"], "lots(")
    if not isinstance(res, dict):
        raise ValueError("txauction: search page has no lots() query")
    cards = [_resolved_lot(state, r) for r in res.get("lots") or []]
    return int(res.get("total") or 0), [c for c in cards if c.get("auction_lot_id")]


class TXAuctionAdapter(asw.AuctioneerSoftwareAdapter):
    def __init__(self, terms: list[str] | None = None, *, delay_s: float = DELAY_S,
                 session=None):
        super().__init__(TENANT, delay_s=delay_s, session=session)
        self.terms = list(terms) if terms else list(SEARCH_TERMS)

    def discover(self, *, category_ids: str = "", search_text: str = "",
                 max_pages: int = 60, end_before: datetime | None = None, **kw) -> Iterator[Lot]:
        terms = [search_text] if search_text else self.terms
        locations = self.locations()
        seen: set[str] = set()
        for term in terms:
            for page in range(1, max_pages + 1):
                total, cards = parse_search_page(self._get(search_url(term, page)))
                yield from self._lots(cards, locations, seen, end_before)
                if len(cards) < SEARCH_PAGE_SIZE or page * SEARCH_PAGE_SIZE >= total:
                    break
