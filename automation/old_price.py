"""The price a lot had before the operator lowered it. Shown crossed out next to the price of now.

Only a price the lot was really offered at belongs here (operator, 2026-12-28). The old price hides itself
when the price of now is not lower, so a price raise in the admin never shows a false discount.
"""
from __future__ import annotations

OLD_PRICES: dict[str, float] = {
    "31225-atl": 25,                                # Brown MTS, Atlanta
    "folder:Classico_Ovalback_Columbus_6500": 20,   # oval-back, Columbus
    "9006": 28,                                     # mauve, Phoenix
}


def old_price(row: dict) -> float | None:
    was, now = OLD_PRICES.get(str(row.get("lot_id"))), row.get("price_per_chair")
    return was if was and now and was > float(now) else None


def pct_off(row: dict) -> int | None:
    was = old_price(row)
    return round((was - float(row["price_per_chair"])) / was * 100) if was else None
