"""Sales › Customers / Map: the lots a person is after. Read-only.

A person is tied to a lot by, in this order:
1. an explicit link: `contacts.listing_lot_id`, a per-lot buyer list (`lists.lot_key = 'lot:<id>'`
   + `list_members`), or a site row that names the lot (`inquiries`, `freight_quotes`, `deposits`);
2. the listing title of a thread (`contacts.fb_listing_title`), only when it equals the title of
   exactly ONE lot. Two lots with the same title = no link.
A person with no link is under `NONE` ("No lot yet"): a chip like the others, nobody is dropped.

`load()` is the one DB path (two reads). Everything else is pure. From `inventory` only the six
columns of `_LOTS_SQL` are read: an explicit list, never `*`.
"""
from __future__ import annotations

import re

from . import db
from .customers_store import _row_email, _row_phone, phone10

NONE = "none"
NONE_LABEL = "No lot yet"
LIVE_STATUSES = ("listed", "owned", "won_pickup", "active_bid")   # = inventory.CATALOG_FEED_STATUSES
LABEL_CHARS = 34

_LOTS_SQL = "SELECT lot_id, title, city, state, status, fake_sold_out FROM inventory"

_LINKS_SQL = """
SELECT m.thread_url, NULL::text AS phone, NULL::text AS email, substr(l.lot_key, 5) AS lot_id
FROM list_members m JOIN lists l ON l.name = m.list_name
WHERE left(l.lot_key, 4) = 'lot:'
UNION ALL
SELECT NULL::text, phone, email, lot_id::text FROM inquiries WHERE lot_id IS NOT NULL
UNION ALL
SELECT thread_url, buyer_phone, buyer_email, lot_id::text FROM freight_quotes WHERE lot_id IS NOT NULL
UNION ALL
SELECT NULL::text, buyer_phone, buyer_email, lot_id::text FROM deposits WHERE lot_id IS NOT NULL
"""


def load() -> tuple[list[dict], list[dict]]:
    """(links, lots). links = rows of thread_url / phone / email / lot_id."""
    return db.fetch_all(_LINKS_SQL), db.fetch_all(_LOTS_SQL)


# ───────────────────────────── pure ─────────────────────────────

def _email(value) -> str | None:
    return (value or "").strip().lower() or None


def norm_title(title) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))


def title_index(lots: list[dict]) -> dict[str, str]:
    """Normalised title -> lot id, only for a title that ONE lot has."""
    seen: dict[str, set] = {}
    for lot in lots:
        key = norm_title(lot.get("title"))
        if key:
            seen.setdefault(key, set()).add(str(lot["lot_id"]))
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def is_live(lot: dict | None) -> bool:
    return bool(lot) and lot.get("status") in LIVE_STATUSES and not lot.get("fake_sold_out")


def label(lot_id: str, lot: dict | None) -> str:
    """A short chip name: 'Phoenix · Mauve Banquet Chairs'. A lot that is not in inventory = 'Lot <id>'."""
    if not lot:
        return f"Lot {lot_id}"
    title = re.split(r" — | \(|, ", (lot.get("title") or "").replace("_", " ").strip())[0].strip()
    if len(title) > LABEL_CHARS:
        title = title[:LABEL_CHARS - 1].rstrip() + "…"
    return " · ".join(p for p in ((lot.get("city") or "").strip(), title) if p) or f"Lot {lot_id}"


def describe(lot_ids, by_id: dict[str, dict]) -> list[dict]:
    """Lot ids -> [{key, label, live}], live lots first."""
    out = [{"key": i, "label": label(i, by_id.get(i)), "live": is_live(by_id.get(i))} for i in sorted(set(lot_ids))]
    return sorted(out, key=lambda c: (not c["live"], c["label"].lower()))


def index(rows: list[dict], links: list[dict], lots: list[dict]) -> dict:
    """One lookup for every tie: by thread, by 10-digit phone, by lower-case email."""
    by_id = {str(lot["lot_id"]): lot for lot in lots}
    titles = title_index(lots)
    idx = {"thread": {}, "phone": {}, "email": {}, "lots": by_id}
    by_thread = {r["thread_url"]: r for r in rows}

    def add(lot_id, thread=None, phone=None, email=None):
        if not lot_id:
            return
        row = by_thread.get(thread) if thread else None
        if row:                                           # a thread tie also counts for that contact's phone and email
            phone, email = phone or _row_phone(row), email or _row_email(row)
        for kind, key in (("thread", thread), ("phone", phone10(phone)), ("email", _email(email))):
            if key:
                idx[kind].setdefault(key, set()).add(str(lot_id))

    for row in rows:
        url = row["thread_url"]
        add(row.get("listing_lot_id"), thread=url)                           # explicit
    for link in links:
        add(link.get("lot_id"), link.get("thread_url"), link.get("phone"), link.get("email"))
    explicit = {kind: set(idx[kind]) for kind in ("thread", "phone", "email")}
    for row in rows:                                                          # title match: only with no explicit tie
        lot_id = titles.get(norm_title(row.get("fb_listing_title")))
        url = row["thread_url"]
        if lot_id and url not in explicit["thread"] and phone10(_row_phone(row)) not in explicit["phone"] \
                and _row_email(row) not in explicit["email"]:
            add(lot_id, thread=url)
    return idx


def lots_of(idx: dict, *, threads=(), phones=(), emails=(), extra=()) -> list[dict]:
    found = {str(x) for x in extra if x}
    for kind, keys in (("thread", threads), ("phone", map(phone10, phones)), ("email", map(_email, emails))):
        for key in keys:
            if key:
                found |= idx[kind].get(key, set())
    return describe(found, idx["lots"])


def attach(people: list[dict], rows: list[dict], links: list[dict], lots: list[dict]) -> list[dict]:
    """Give each person of `customers_store.group_people` a `lots` list. Returns the same list."""
    idx = index(rows, links, lots)
    by_thread = {r["thread_url"]: r for r in rows}
    for p in people:
        threads = [by_thread[u] for u in p.get("thread_urls", []) if u in by_thread]
        p["lots"] = lots_of(idx, threads=p.get("thread_urls", []),
                            phones=[p.get("phone"), *map(_row_phone, threads)],
                            emails=[p.get("email"), *map(_row_email, threads)])
    return people


def clean_lots(lots) -> set[str] | None:
    """None or empty -> None = no lot filter."""
    chosen = {str(x) for x in (lots or []) if str(x)}
    return chosen or None


def matches(person: dict, chosen: set[str] | None) -> bool:
    """A person shows when ANY of their lots is chosen, or when `NONE` is chosen and they have no lot."""
    if not chosen:
        return True
    mine = {c["key"] for c in person.get("lots") or []}
    return bool(mine & chosen) or (NONE in chosen and not mine)


def chips(people: list[dict], lots: list[dict], chosen: set[str] | None) -> list[dict]:
    """One chip per live catalog lot and per lot that has a person, then 'No lot yet'.
    `people` = anything with `key` + `lots`; a key that comes twice (a pin and a site row) counts once."""
    by_id = {str(lot["lot_id"]): lot for lot in lots}
    per_key: dict[str, set] = {}
    for p in people:
        per_key.setdefault(p["key"], set()).update(c["key"] for c in p.get("lots") or [])
    counts: dict[str, int] = {}
    for mine in per_key.values():
        for lot_id in mine or {NONE}:
            counts[lot_id] = counts.get(lot_id, 0) + 1
    chosen = chosen or set()
    ids = {i for i, lot in by_id.items() if is_live(lot)} | {i for i in counts if i != NONE}
    out = [{"key": i, "label": label(i, by_id.get(i)), "count": counts.get(i, 0), "on": i in chosen,
            "live": is_live(by_id.get(i))} for i in ids]
    out.sort(key=lambda c: (not c["live"], -c["count"], c["label"].lower()))
    out.append({"key": NONE, "label": NONE_LABEL, "count": counts.get(NONE, 0), "on": NONE in chosen, "live": True})
    return out
