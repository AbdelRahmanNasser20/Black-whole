"""Sales › Customers: ONE screen = the customer list and the map of the SAME filtered people.

Read-only. `build()` is pure: the callers pass the rows and the geo resolver.
- People = `customers_store.group_people` (one row and one pin per PERSON), with their lots.
- One filter set for the list and the map: search, sources, lots, stages, last-contact dates,
  minimum chairs, "waiting on us", and the map area (`bbox`).
- A person with no ZIP and no city stays in the list (`lat` is None). With a map area chosen
  they are left out, because nobody can say they are inside it.
- Site leads (inquiries, subscribers) that are NOT a CRM person yet are extra map layers.
  A lead who is already a person is drawn once, as the person.
- Lots come from `sales_map._lot_items` (an allow-list of keys, never the storage note).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import customer_lots, customers_store, sales_map

# Order = the order of the stage chips and of the stage picker.
STAGES = {"new": "New", "needs_reply": "Needs reply", "qualifying": "Qualifying", "routing": "Routing",
          "negotiating": "Negotiating", "closing": "Closing", "parked": "Parked", "won": "Won", "lost": "Lost"}
NO_STAGE = "none"
LIST_MAX = 500
NEXT_CHARS = 200
_NEXT = re.compile(r"\bNext:\s*(.+?)\s*$", re.S)


# ───────────────────────────── pure helpers ─────────────────────────────

def next_step(summary: str | None) -> str | None:
    """'Journey … | Next: Call her.' -> 'Call her.'  No 'Next:' -> None."""
    m = _NEXT.search(summary or "")
    return m.group(1)[:NEXT_CHARS] if m else None


def parse_bbox(value: str | None) -> tuple[float, float, float, float] | None:
    """'south,west,north,east' -> four floats. Empty -> None. Anything else raises ValueError."""
    if not value:
        return None
    parts = value.split(",")
    if len(parts) != 4:
        raise ValueError("bbox needs south,west,north,east")
    s, w, n, e = (float(p) for p in parts)
    if not (-90 <= s <= n <= 90 and -180 <= w <= 180 and -180 <= e <= 180):
        raise ValueError("bbox out of range")
    return (s, w, n, e)


def in_bbox(lat, lon, bbox) -> bool:
    """True when the point is inside. A box that crosses the date line (west > east) wraps."""
    if lat is None or lon is None:
        return False
    s, w, n, e = bbox
    if not s <= lat <= n:
        return False
    return w <= lon <= e if w <= e else (lon >= w or lon <= e)


def clean_stages(stages) -> set[str]:
    """None or empty -> no stage filter. An unknown key raises ValueError."""
    chosen = set(stages or ())
    bad = chosen - set(STAGES) - {NO_STAGE}
    if bad:
        raise ValueError(f"unknown stage: {sorted(bad)[0]}")
    return chosen


def _stage_key(stage: str | None) -> str:
    return stage if stage in STAGES else NO_STAGE


def _window(since: str | None, until: str | None):
    start, end = sales_map.parse_day(since), sales_map.parse_day(until)
    return (datetime.combine(start, datetime.min.time(), timezone.utc) if start else None,
            datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc) if end else None)


def _in_window(ts, start, end) -> bool:
    if not (start or end):
        return True
    at = sales_map._aware(ts)
    return not (at is None or (start and at < start) or (end and at >= end))


def _person_row(p: dict, item: dict) -> dict:
    return {"key": p["key"], "name": p["name"], "phone": p["phone"], "email": p["email"], "place": item["place"],
            "chairs": p["chairs"], "stage": p["stage"], "sources": p["sources"], "lots": p.get("lots") or [],
            "channels": p["channels"], "threads": p["threads"], "waiting": p["waiting_on"] == "us",
            "last_at": p["last_at"], "snippet": p["last_snippet"], "next": next_step(p["summary"]),
            "lat": item["lat"], "lon": item["lon"], "precision": item["precision"]}


def _lead_hit(it: dict, words: list[str], digits: str) -> bool:
    if not words:
        return True
    if len(digits) >= 3 and digits in re.sub(r"\D", "", it.get("phone") or ""):
        return True
    hay = " ".join(str(it.get(f) or "") for f in ("name", "phone", "email", "place")).lower()
    return all(w in hay for w in words)


def build(contacts: list[dict], inquiries: list[dict], subscribers: list[dict], lots: list[dict], *,
          resolve: Callable, q: str = "", sources=None, lot_filter=None, stages=None,
          since: str | None = None, until: str | None = None, min_chairs: int = 0, waiting: bool = False,
          bbox: str | None = None, links=(), inventory_lots=(), limit: int = LIST_MAX) -> dict:
    """The whole screen: the list rows, the pins of the same people, the lead layers, the lots, the chips."""
    chosen = customers_store.clean_sources(sources)
    lot_set = customer_lots.clean_lots(lot_filter)
    stage_set = clean_stages(stages)
    box = parse_bbox(bbox)
    start, end = _window(since, until)
    links, inventory_lots = list(links), list(inventory_lots)
    everyone = customer_lots.attach(customers_store.group_people(contacts), contacts, links, inventory_lots)

    in_sources = customers_store.filter_people(everyone, sources=sources)
    base = customers_store.filter_people(everyone, q=q, waiting="us" if waiting else "", sources=sources,
                                         lots=lot_filter)
    base = [p for p in base if (not min_chairs or (p["chairs"] or 0) >= min_chairs)
            and _in_window(p["last_at"], start, end)]
    rows = [_person_row(p, it) for p, it in zip(base, sales_map._buyers(base, contacts, resolve))]
    if box:
        rows = [r for r in rows if in_bbox(r["lat"], r["lon"], box)]
    stage_counts = {k: 0 for k in (*STAGES, NO_STAGE)}
    for r in rows:
        stage_counts[_stage_key(r["stage"])] += 1
    if stage_set:
        rows = [r for r in rows if _stage_key(r["stage"]) in stage_set]

    # Site leads who are not a CRM person yet. A stage filter hides them: a lead has no stage.
    person_keys = {p["key"] for p in everyone}
    idx = customer_lots.index(contacts, links, inventory_lots)
    words, digits = q.lower().split(), re.sub(r"\D", "", q)
    leads = {"inquiries": [], "subscribers": []}
    if "site" in chosen and not stage_set:
        for it in (sales_map._inquiry_items(inquiries, resolve, idx)
                   + sales_map._subscriber_items(subscribers, resolve, idx)):
            if it["key"] in person_keys or it["lat"] is None:
                continue
            if (not customer_lots.matches(it, lot_set) or (min_chairs and (it["chairs"] or 0) < min_chairs)
                    or (waiting and not it["waiting"]) or not _in_window(it["last_at"], start, end)
                    or not _lead_hit(it, words, digits) or (box and not in_bbox(it["lat"], it["lon"], box))):
                continue
            leads[it["layer"]].append(it)

    counts = customers_store.by_source(everyone)
    located = [r for r in rows if r["lat"] is not None]
    return {
        "total": len(rows),
        "waiting_us": sum(r["waiting"] for r in rows),
        "located": len(located),
        "unknown": len(rows) - len(located),
        "people": rows[:max(1, limit)],
        # every located person, also past the list cap: the map never drops a pin
        "pins": [{"key": r["key"], "lat": r["lat"], "lon": r["lon"], "name": r["name"] or r["phone"] or r["email"],
                  "stage": r["stage"], "waiting": r["waiting"]} for r in located],
        "leads": leads,
        "lots": sales_map._lot_items(lots, resolve),
        "chips": {
            "sources": [{"key": k, "label": label, "count": counts[k], "on": k in chosen,
                         "default": k in customers_store.DEFAULT_SOURCES}
                        for k, label in customers_store.SOURCES.items()],
            "lots": customer_lots.chips(in_sources, inventory_lots, lot_set),
            "stages": [{"key": k, "label": label, "count": stage_counts[k], "on": k in stage_set}
                       for k, label in (*STAGES.items(), (NO_STAGE, "No stage"))],
        },
    }


def payload(**filters) -> dict:
    links, inventory_lots = sales_map._lot_data()
    return build(sales_map._contacts(), sales_map._inquiries(), sales_map._subscribers(), sales_map._lots(),
                 resolve=sales_map._resolve, links=links, inventory_lots=inventory_lots, **filters)
