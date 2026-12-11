"""Real estate: the category's native codes and its sub-category rules. Pure.

`real_estate` is a canonical category (operator decision 2026-12-10). A lot is
real estate when its site files it under a real-estate native code
(`deals.categories.canonical_category`). The title alone never makes a lot real
estate: "1 Acre" mosquito traps and "Real Estate" sign posts are goods.

The sub-category is NOT stored. It is derived at read time from the title and
the native code, by one ordered rule list with a Python form (`subcategory`)
and a SQL form (`subcategory_sql`) built from the same constants. The closed
list is `SUBCATEGORIES`; a lot no rule can place is `other`, never a guess.

The rule order matters (see `_RULES`): a "Vacant Land" native code wins over
the title (titles there say "build your dream home"), then the title, then the
remaining codes. Sellers file vacant lots under "Single Family" and "Multi
Family" (GovDeals sample, 2026-12-10), so those codes are only the fallback.
"""
from __future__ import annotations

import re

CATEGORY = "real_estate"
SUBCATEGORIES = ("land", "house", "commercial", "other")

# GovDeals / AllSurplus (maestro) native codes, verified against deal_lots on
# 2026-12-10. Not here on purpose: 957 "Buildings" and 96x/97x/98x "... buildings"
# are sheds, carports and portable buildings (goods that ship).
CODES = frozenset({
    "84",    # Real Estate / Land Parcels
    "956",   # Real Estate - Bid & Assume
    "958",   # Commercial Property
    "959",   # Multi Family Property - Residential
    "95A",   # Real Estate Tax Deed and Lien Sales
    "95B",   # Single Family Property - Residential
    "95C",   # Other Real Estate
    "95E",   # Vacant Land - Agricultural
    "95F",   # Vacant Land - Residential
    "95G",   # Real Estate Foreclosures
    "95H",   # Tax Lien
})
# Ordered rules, first match wins: ("title", sub, regex) or ("code", sub, codes).
# Regexes are written with `\b`; the SQL form swaps in `\y` (Postgres reads `\b`
# as backspace). Keep them plain: both regex dialects must read them the same way.
# Checked against all 10,322 GovDeals real-estate rows on 2026-12-10 (Python and
# SQL forms agree on every row).
_RULES: tuple[tuple[str, str, object], ...] = (
    # A lien certificate is a debt on a property, not the property.
    ("title", "other", r"\btax (?:lien|cert)"),
    # The seller filed it as vacant land. Titles there say "build your dream
    # home" and "near homes"; the code is the better witness.
    ("code", "land", ("95E", "95F")),
    # Said to be empty.
    ("title", "land", r"\bvacant[a-z ]{0,20}\b(?:land|lots?|parcels?|ground)\b"
                      r"|\b(?:undeveloped|unimproved|raw land|buildable|infill)\b|\bhome ?sites?\b"
                      r"|\b(?:residential|city|adjacent|building|zoned) (?:lots?|sites?)\b"),
    # A bare "home" is not here: "mobile homes allowed" and "build your home" are land.
    ("title", "house", r"\b(?:single[- ]family|houses?|dwellings?|duplex|triplex|residence|residential home|fixer)\b"
                       r"|\d[- ]?(?:br|beds?|bedrooms?)\b"),
    ("title", "commercial", r"\b(?:buildings?|warehouses?|storefront"
                            r"|(?:commercial|industrial|retail|office) (?:property|buildings?|space|unit|park))\b"),
    # Size or parcel words with no structure named.
    ("title", "land", r"(?:\d|\b)(?:acres?|ac|acreage)\b|\b(?:parcels?|lots?|land|ranch)\b"),
    # The title says nothing: what the native code says.
    ("code", "house", ("959", "95B")),
    ("code", "commercial", ("958",)),
)
_COMPILED = tuple((kind, sub, re.compile(arg, re.I) if kind == "title" else frozenset(arg))
                  for kind, sub, arg in _RULES)


def is_code(native_id) -> bool:
    return str(native_id or "").strip().upper() in CODES


def subcategory(title, native_id=None) -> str:
    """One of `SUBCATEGORIES` for a real-estate lot. Call it only for a lot
    whose category is `real_estate`."""
    text = str(title or "")
    code = str(native_id or "").strip().upper()
    for kind, sub, arg in _COMPILED:
        if (arg.search(text) if kind == "title" else code in arg):
            return sub
    return "other"


def subcategory_sql(title_col: str = "title", code_col: str = "native_category_id") -> tuple[str, list]:
    """SQL twin of `subcategory`: a CASE expression and its args, same order,
    same constants. The column names are code, never input."""
    parts, args = [], []
    for kind, sub, arg in _RULES:
        assert sub in SUBCATEGORIES
        if kind == "title":
            parts.append(f"WHEN COALESCE({title_col}, '') ~* %s THEN '{sub}'")
            args.append(str(arg).replace(r"\b", r"\y"))
        else:
            parts.append(f"WHEN upper(btrim(COALESCE({code_col}, ''))) = ANY(%s) THEN '{sub}'")
            args.append(sorted(arg))
    return "CASE " + " ".join(parts) + " ELSE 'other' END", args
