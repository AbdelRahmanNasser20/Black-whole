"""Where a lead is, and how far the nearest in-stock lot is (admin Sales rows).

Pure: the caller passes the geo functions (``automation.alerts.geo``) and the
``inventory.list_catalog_feed()`` rows. Only the keys built here leave: a
lot's id, city/state and whole miles. Never raises: a row that cannot be
placed gets ``place`` and ``nearest`` set to None.
"""
from __future__ import annotations

import re
from typing import Callable


def _in_stock(row: dict) -> bool:
    if row.get("fake_sold_out"):
        return False
    try:
        return int(row.get("quantity_remaining") or 0) > 0
    except (TypeError, ValueError):
        return False


def annotate(items: list[dict], lots: list[dict], *,
             zip_place: Callable[[str | None], tuple],
             resolve: Callable[[str | None, str | None, str | None], tuple],
             distance: Callable[[float, float, float, float], float]) -> list[dict]:
    """Add ``place`` ("El Paso, TX") and ``nearest`` ({lot_id, place, miles}) to each item."""
    points = []
    for row in lots:
        if not _in_stock(row):
            continue
        try:
            lat, lon = resolve(row.get("city"), row.get("state"), row.get("zip_code"))[:2]
        except Exception:  # noqa: BLE001 - geo table missing: no distances, rows still load
            lat = lon = None
        if lat is None or lon is None:
            continue
        place = ", ".join(p for p in (row.get("city"), row.get("state")) if p)
        points.append((str(row.get("lot_id")), place, lat, lon))
    for q in items:
        q["place"] = q["nearest"] = None
        z = re.sub(r"\D", "", str(q.get("zip_code") or ""))
        if len(z) != 5:
            continue
        try:
            city, state = zip_place(z)
            lat, lon = resolve(None, None, z)[:2]
        except Exception:  # noqa: BLE001
            continue
        q["place"] = ", ".join(p for p in (city, state) if p) or None
        if lat is None or lon is None or not points:
            continue
        lot_id, place, miles = min(
            ((i, p, distance(lat, lon, la, lo)) for i, p, la, lo in points), key=lambda t: t[2])
        q["nearest"] = {"lot_id": lot_id, "place": place, "miles": round(miles)}
    return items
