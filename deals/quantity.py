"""Quantity per lot from the listing text — the value knob GovAuctions lacks.

Reuses the operator's own extractor (`auction_extractors.quantity_infer.
explicit_title_quantity`): named patterns only ("Lot of (30)", "Lot of 6",
"qty 12", "approx 16", "lot size 40"), NO blind-integer fallback (a "2009 Ford"
is not 2009 trucks). Deterministic, no LLM, no DB column — the DB is at its
free-tier ceiling (2026-09-04), so quantity is derived at read time.
"""
from __future__ import annotations

import re

from auction_extractors.quantity_infer import explicit_title_quantity

DESCRIPTION_WINDOW = 600  # chars; descriptions are TOAST blobs, don't scan them all
# "$100 Chairs", "$1,250 chairs": a price, never a count. Removed before the extractor
# reads the text, or its "N chairs" pattern takes the dollar amount for the quantity.
_PRICE_RX = re.compile(r"\$\s*\d[\d,]*(?:\.\d+)?")


def lot_quantity(title: str | None, description: str | None = None) -> tuple[int, str]:
    """(quantity, source). quantity >= 1; source in {'title','description','default'}."""
    for text, source in ((title, "title"), ((description or "")[:DESCRIPTION_WINDOW], "description")):
        if not text:
            continue
        hit = explicit_title_quantity(_PRICE_RX.sub(" ", text))
        if hit and hit[0] > 0:
            return int(hit[0]), source
    return 1, "default"


def unit_price(amount: float | None, quantity: int) -> float | None:
    if amount is None:
        return None
    q = quantity if quantity and quantity > 0 else 1
    return round(float(amount) / q, 2)


# "#4142942 - 40 Black Banquet Chairs - Lot B": a count a few words before the PLURAL noun.
# Rank-only (the public "biggest lots first" sort): it never becomes a row's `quantity`
# or a $/unit. 1-3 digits or a thousands comma, so a year or a model number ("2009",
# "HON 4070") is not a count; a number that labels a place or an item is not one either.
_SEATING_COUNT = re.compile(
    r"(?:^|[\s(:~-])(\d{1,3}(?:,\d{3})+|\d{1,3})\)?\s+(?:[a-z][\w'/&-]*\s+){0,4}?chairs\b", re.IGNORECASE)
_LABEL_BEFORE = re.compile(
    r"(?:room|rm|bldg|building|lot|item|unit|model|series|no|number|bin|pallet|skid|floor|suite|bay|row|area|#)"
    r"[.#:]?\s*[(:~-]?$", re.IGNORECASE)


def seating_count(title: str | None) -> int | None:
    m = _SEATING_COUNT.search(_PRICE_RX.sub(" ", title or ""))
    if not m or _LABEL_BEFORE.search(m.string[:m.start(1)]):
        return None
    return int(m.group(1).replace(",", "")) or None


# "150 Student Chairs", "LOT of ~2500 Wire Frame Linkable CHAIRS": a count up
# to four words before the noun. Only used where the noun is known (the
# Tracking tab's chair lots), so a bare leading number can't be a model year.
_NOUN_COUNT = re.compile(
    r"(?:^|[\s(:~])(\d{1,3}(?:,\d{3})+|\d{1,5})\)?\s+(?:[a-z][\w'-]*\s+){0,4}?chairs?\b",
    re.IGNORECASE)


def chair_quantity(title: str | None) -> tuple[int | None, str]:
    """(quantity, source) for a chair lot's title; (None, 'unknown') when the
    title names no count — never a default 1, which would pass the lot total
    off as a per-chair price."""
    if not title:
        return None, "unknown"
    hit = explicit_title_quantity(title)
    if hit and hit[0] > 0:
        return int(hit[0]), "title"
    m = _NOUN_COUNT.search(title)
    if m:
        n = int(m.group(1).replace(",", ""))
        if n > 0:
            return n, "title"
    return None, "unknown"
