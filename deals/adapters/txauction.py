"""TXAuction (Gaston & Sheehan Auctioneers, txauction.com) adapter.

The site runs on Auctioneer Software; the page parser, the transport,
``discover`` and ``refetch`` are the platform's
(``deals/adapters/auctioneersoftware.py``). This module is the txauction tenant.

``discover`` is the platform's bounded catalog walk (``/auctions`` →
``/auctions/<id>?page=N``). Until 2026-12-30 it was a keyword search
(``/search?search=<term>``). The site's robots.txt, read that day, disallows
every URL with a ``search``, ``filter``, ``sort`` or ``pageSize`` query, so no
code here builds one. The walk yields EVERY lot of the catalogs it opens; the
research profile picks the chair lots later (mirror-auctions, photo archive).
``parse_search_page`` stays only to read the saved 2026-10-10 fixtures.

Ids: native_id = ``"<auction_id>/<auction_lot_id>"``; the legacy trio is
``models.synth_ids("txauction", native_id, ordinal=10)`` → account_id = -10.

Lot ``title`` on this site is just "Lot 11"; the real text is the
description. ``derive_title`` takes its first sentence. Quantity follows the
"(500) MTS Seating …" prefix convention (see auction_extractors.quantity_infer).
"""
from __future__ import annotations

from functools import partial

import requests  # noqa: F401  (tests patch txauction.requests.get)

from deals.adapters import auctioneersoftware as asw
from deals.adapters.auctioneersoftware import (  # noqa: F401  (this module's public names)
    RAW_MAX_BYTES, _query_value, _resolved_lot, _status, auction_index_total,
    extract_apollo_state, parse_auction_index, parse_catalog_page, parse_lot_page,
    parse_price, state_code)

SITE = "txauction"
ORDINAL = 10                    # permanent — feeds synth_ids account_id = -10
BASE_URL = "https://www.txauction.com"
DELAY_S = asw.DELAY_S
UA = asw.UA                     # generic: names no operator and no project
# companyInfo.timezone on the site = "US/Central" (tests/deals/fixtures/txauction/probe/sample.html).
# Until 2026-12-30 this was "UTC": a time without an offset was read 5 or 6 hours early.
TENANT = asw.Tenant(SITE, ORDINAL, BASE_URL, "TXAuction", "America/Chicago",
                    user_agent=UA, title_from_description=True)

lot_url = partial(asw.lot_url, TENANT)
card_to_lot = partial(asw.card_to_lot, tenant=TENANT)
lot_to_snapshot = partial(asw.lot_to_snapshot, tenant=TENANT)
derive_title = partial(asw.derive_title, fallback="TXAuction lot")


def parse_search_page(html: str) -> tuple[int, list[dict]]:
    """A saved /search page → (total live hits, lot cards on this page).
    Fixtures only: the adapter never requests a search URL (robots.txt)."""
    state = extract_apollo_state(html)
    res = _query_value(state["ROOT_QUERY"], "lots(")
    if not isinstance(res, dict):
        raise ValueError("txauction: search page has no lots() query")
    cards = [_resolved_lot(state, r) for r in res.get("lots") or []]
    return int(res.get("total") or 0), [c for c in cards if c.get("auction_lot_id")]


class TXAuctionAdapter(asw.AuctioneerSoftwareAdapter):
    def __init__(self, *, delay_s: float | None = None, session=None):
        super().__init__(TENANT, delay_s=delay_s, session=session)
