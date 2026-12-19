"""Sales › Map: inquiries, subscribers and CRM people as pins, our catalog lots as a fixed layer.

Read-only. `build()` is pure: the callers pass the rows and the geo resolver.
- Buyers = the CRM people of `customers_store.group_people` (one pin per PERSON).
- A stored lat/lon pair is trusted only when `geo_source` says who wrote it. A legacy pair
  is a state centroid, so every other row is resolved from its ZIP or its city.
- A person with no ZIP and no city is put in `unknown`. Nobody is dropped silently.
- Lots come from `inventory.list_catalog_feed()` through an allow-list of keys.
- The source `old_marketplace` (the retired Marketplace account) is off unless asked for.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from . import customer_lots, customers_store
from .customers_store import BASE_TTL
from .web import readcache

SOURCES = customers_store.SOURCES            # one source list for the map and the Customers list
DEFAULT_SOURCES = customers_store.DEFAULT_SOURCES
source_of = customers_store.source_of
TRUSTED_GEO = ("operator", "chat_gazetteer", "chat_llm")
PIN_PRECISION = ("zip", "city")
DETAIL_CHARS = 300
_INTERNAL = ("[PLATFORM PAGE]", "[LIQUIDATORS PAGE]")


# ───────────────────────────── pure helpers ─────────────────────────────

def parse_day(value: str | None) -> date | None:
    """'2026-12-10' -> date. Empty -> None. Anything else raises ValueError."""
    return date.fromisoformat(value) if value else None


def _aware(ts) -> datetime | None:
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
        except ValueError:
            return None
    if not isinstance(ts, datetime):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _place(city, state, zip_code) -> str | None:
    return " ".join(p for p in (", ".join(p for p in (city, state) if p), zip_code) if p) or None


def _zip5(value) -> str | None:
    z = re.sub(r"\D", "", str(value or ""))
    return z if len(z) == 5 else None


def _locate(resolve: Callable, city, state, zip_code) -> tuple:
    """(lat, lon, precision) from the ZIP or the city. A state alone is not a pin."""
    try:
        lat, lon, precision = resolve(city, state, _zip5(zip_code))
    except Exception:  # noqa: BLE001 - the geo table is missing: the person goes to `unknown`
        return (None, None, None)
    if lat is None or lon is None or precision not in PIN_PRECISION:
        return (None, None, None)
    return (float(lat), float(lon), precision)


def _item(layer: str, *, key, id=None, name=None, phone=None, email=None, place=None, chairs=None,
          sources=(), last_at=None, waiting=False, status=None, detail=None, point=(None, None, None),
          lots=()) -> dict:
    return {"lots": list(lots), "layer": layer, "key": key, "id": id, "name": name, "phone": phone, "email": email, "place": place,
            "chairs": chairs, "sources": list(sources), "last_at": last_at, "waiting": bool(waiting),
            "status": status, "detail": (detail or "")[:DETAIL_CHARS] or None,
            "lat": point[0], "lon": point[1], "precision": point[2]}


def _lead_key(row: dict, prefix: str) -> str:
    return (customers_store.phone10(row.get("phone")) or (row.get("email") or "").strip().lower()
            or f"{prefix}:{row.get('id')}")


def _buyers(people: list[dict], contacts: list[dict], resolve: Callable) -> list[dict]:
    by_url = {r["thread_url"]: r for r in contacts}
    out = []
    for p in people:
        threads = [by_url[u] for u in p["thread_urls"]]
        first = lambda f: next((t[f] for t in threads if t.get(f)), None)  # noqa: E731
        city, state, zip_code = first("city"), first("state"), first("zip")
        trusted = next((t for t in threads if t.get("geo_source") in TRUSTED_GEO and t.get("lat") is not None
                        and t.get("lon") is not None and t.get("geo_precision") in PIN_PRECISION), None)
        point = ((float(trusted["lat"]), float(trusted["lon"]), trusted["geo_precision"]) if trusted
                 else _locate(resolve, city, state, zip_code))
        out.append(_item("buyers", key=p["key"], name=p["name"] or p["phone"] or p["email"], phone=p["phone"],
                         email=p["email"], place=_place(city, state, zip_code), chairs=p["chairs"],
                         sources=p["sources"], last_at=p["last_at"],
                         waiting=p["waiting_on"] == "us", status=p["stage"], detail=p["last_snippet"], point=point,
                         lots=p.get("lots") or ()))
    return out


def _inquiry_items(inquiries: list[dict], resolve: Callable, idx: dict) -> list[dict]:
    out = []
    for q in inquiries:
        if (q.get("message") or "").startswith(_INTERNAL):
            continue                                    # a platform access request is not a chair lead
        out.append(_item("inquiries", key=_lead_key(q, "inquiry"), id=q.get("id"), name=q.get("name"),
                         phone=q.get("phone"), email=q.get("email"), place=_place(None, None, _zip5(q.get("zip_code"))),
                         chairs=q.get("quantity_interested"), sources=["site"], last_at=q.get("created_at"),
                         waiting=q.get("status") == "new", status=q.get("status"),
                         detail=f"{q.get('kind') or 'buy'}: {q.get('message') or ''}".rstrip(": "),
                         point=_locate(resolve, None, None, q.get("zip_code")),
                         lots=customer_lots.lots_of(idx, phones=[q.get("phone")], emails=[q.get("email")],
                                                    extra=[q.get("lot_id")])))
    return out


def _subscriber_items(subscribers: list[dict], resolve: Callable, idx: dict) -> list[dict]:
    out = []
    for s in subscribers:
        if s.get("status") == "unsubscribed":
            continue
        wants = " · ".join(str(s[f]) for f in ("chair_type", "use_case", "timeline") if s.get(f))
        out.append(_item("subscribers", key=_lead_key(s, "subscriber"), id=s.get("id"), name=s.get("name"),
                         phone=s.get("phone"), email=s.get("email"),
                         place=_place(s.get("city"), s.get("state"), _zip5(s.get("zip_code"))),
                         chairs=s.get("quantity_wanted"), sources=["site"], last_at=s.get("created_at"),
                         waiting=s.get("status") == "new", status=s.get("status"), detail=wants,
                         point=_locate(resolve, s.get("city"), s.get("state"), s.get("zip_code")),
                         lots=customer_lots.lots_of(idx, phones=[s.get("phone")], emails=[s.get("email")])))
    return out


def _lot_items(lots: list[dict], resolve: Callable) -> list[dict]:
    """Catalog lots as map points. Allow-list: only the keys built here leave the server."""
    out = []
    for row in lots:
        if row.get("fake_sold_out"):
            continue
        lat, lon, _ = _locate(resolve, row.get("city"), row.get("state"), row.get("zip_code"))
        if lat is None:
            continue
        out.append({"lot_id": str(row.get("lot_id")), "title": row.get("title"),
                    "place": _place(row.get("city"), row.get("state"), None),
                    "quantity": row.get("quantity_remaining"), "price_per_chair": row.get("price_per_chair"),
                    "lat": lat, "lon": lon})
    return out


def build(contacts: list[dict], inquiries: list[dict], subscribers: list[dict], lots: list[dict], *,
          resolve: Callable, sources=None, since: str | None = None, until: str | None = None,
          min_chairs: int = 0, waiting: bool = False, links=(), inventory_lots=(), lot_filter=None) -> dict:
    """The whole map payload. `sources=None` = every source but the old Marketplace.
    `links` + `inventory_lots` = `customer_lots.load()`; `lot_filter` = lot ids (and `none`), None = every lot."""
    chosen = customers_store.clean_sources(sources)
    lot_set = customer_lots.clean_lots(lot_filter)
    links, inventory_lots = list(links), list(inventory_lots)
    idx = customer_lots.index(contacts, links, inventory_lots)
    people = customer_lots.attach(customers_store.group_people(contacts), contacts, links, inventory_lots)
    start = parse_day(since)
    end = parse_day(until)
    start_ts = datetime.combine(start, datetime.min.time(), timezone.utc) if start else None
    end_ts = datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc) if end else None

    everyone = (_inquiry_items(inquiries, resolve, idx) + _subscriber_items(subscribers, resolve, idx)
                + _buyers(people, contacts, resolve))
    per_source = {k: 0 for k in SOURCES}
    for it in everyone:
        for s in it["sources"]:
            per_source[s] += 1

    def keep(it: dict) -> bool:
        if not chosen.intersection(it["sources"]):
            return False
        if not customer_lots.matches(it, lot_set):
            return False
        if min_chairs and (it["chairs"] or 0) < min_chairs:
            return False
        if waiting and not it["waiting"]:
            return False
        if start_ts or end_ts:
            at = _aware(it["last_at"])
            if at is None or (start_ts and at < start_ts) or (end_ts and at >= end_ts):
                return False
        return True

    shown = [it for it in everyone if keep(it)]
    layers = {name: [it for it in shown if it["layer"] == name and it["lat"] is not None]
              for name in ("inquiries", "subscribers", "buyers")}
    pinned = {it["key"] for it in shown if it["lat"] is not None}
    unknown, seen = [], set()
    for it in shown:
        if it["lat"] is None and it["key"] not in pinned and it["key"] not in seen:
            seen.add(it["key"])
            unknown.append(it)
    lot_items = _lot_items(lots, resolve)
    return {
        "layers": layers,
        "lots": lot_items,
        "unknown": unknown,
        "counts": {"on_map": len(pinned), "unknown": len(unknown), **{k: len(v) for k, v in layers.items()},
                   "lots": len(lot_items)},
        "sources": [{"key": k, "label": label, "count": per_source[k], "on": k in chosen,
                     "default": k in DEFAULT_SOURCES} for k, label in SOURCES.items()],
        "lot_chips": customer_lots.chips([it for it in everyone if chosen.intersection(it["sources"])],
                                         inventory_lots, lot_set),
    }


# ───────────────────────────── readers ─────────────────────────────

def _contacts() -> list[dict]:
    return customers_store._rows()


@readcache.cached(ttl=BASE_TTL)
def _inquiries() -> list[dict]:
    from . import inventory
    return inventory.list_inquiries()


@readcache.cached(ttl=BASE_TTL)
def _subscribers() -> list[dict]:
    from . import inventory
    return inventory.list_subscribers()


@readcache.cached(ttl=BASE_TTL)
def _lots() -> list[dict]:
    from . import inventory
    return inventory.list_catalog_feed()


def _resolve(city, state, zip_code):
    from .alerts import geo
    return geo.resolve_place(city, state, zip_code)


def _lot_data() -> tuple[list[dict], list[dict]]:
    return customers_store._lot_data()


def base() -> tuple:
    """(contacts, inquiries, subscribers, lots, links, inventory_lots). A cold load runs the reads side by side
    (one pooled connection each) instead of one after the other."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(f) for f in (_contacts, _inquiries, _subscribers, _lots, _lot_data)]
        contacts, inquiries, subscribers, lots, (links, inventory_lots) = [j.result() for j in jobs]
    return contacts, inquiries, subscribers, lots, links, inventory_lots


def payload(**filters) -> dict:
    contacts, inquiries, subscribers, lots, links, inventory_lots = base()
    return build(contacts, inquiries, subscribers, lots, resolve=_resolve,
                 links=links, inventory_lots=inventory_lots, **filters)
