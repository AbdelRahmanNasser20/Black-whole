"""Sales › Quotes: several freight quotes from one customer are ONE card.

A group = the quotes that share a phone (last 10 digits), else a lower-case email.
A quote with neither stays alone. When the CRM knows the person, the group carries
their name and pipeline stage (read-only, from `contacts`; never `inventory`).
Pure functions plus one small read; `freight_log` stays the only reader of `freight_quotes`.
"""
from __future__ import annotations

import logging

from . import db
from .customers_store import phone10

log = logging.getLogger(__name__)


def key_of(row: dict) -> str:
    """The customer key of a quote: 10 digits, else the email, else the row itself."""
    phone = phone10(row.get("buyer_phone"))
    email = (row.get("buyer_email") or "").strip().lower()
    return phone or email or f"quote:{row.get('id')}"


def count_groups(rows: list[dict]) -> int:
    """How many customers these quotes belong to (the Sales badge counts customers, not rows)."""
    return len({key_of(r) for r in rows})


def _people_rows() -> list[dict]:
    return db.fetch_all(
        "SELECT thread_url, phone, email, buyer_name, pipeline_stage FROM contacts "
        "WHERE NOT COALESCE(is_hidden, false) ORDER BY last_msg_at DESC NULLS LAST")


def people_index(rows: list[dict]) -> dict[str, dict]:
    """customer key -> {name, stage}; the first (newest) row that has a value wins."""
    out: dict[str, dict] = {}
    for r in rows:
        url = r.get("thread_url") or ""
        phone = phone10(r.get("phone")) or (phone10(url[4:]) if url.startswith("sms:") else None)
        email = (r.get("email") or "").strip().lower()
        if not email and url.startswith(("email:", "mailto:")):
            email = url.split(":", 1)[1].strip().lower()
        for key in filter(None, (phone, email)):
            who = out.setdefault(key, {"name": None, "stage": None})
            who["name"] = who["name"] or r.get("buyer_name") or None
            who["stage"] = who["stage"] or r.get("pipeline_stage") or None
    return out


def known_people() -> dict[str, dict]:
    """The CRM index. An extra: a failure reads as "nobody known" and the quotes still list."""
    try:
        return people_index(_people_rows())
    except Exception:  # noqa: BLE001
        log.warning("quote groups: CRM lookup failed", exc_info=True)
        return {}


def group(quotes: list[dict], people: dict[str, dict] | None = None) -> list[dict]:
    """Quotes (newest first) -> groups, in the order of each group's newest quote."""
    people = people or {}
    groups: dict[str, dict] = {}
    for q in quotes:
        key = key_of(q)
        g = groups.get(key)
        if g is None:
            phone = phone10(q.get("buyer_phone"))
            email = (q.get("buyer_email") or "").strip().lower()
            who = people.get(phone or "") or people.get(email) or {}
            g = groups[key] = {
                "key": key, "name": who.get("name"), "stage": who.get("stage"),
                "known": bool(who), "phone": phone, "email": email or None,
                "newest_at": q.get("quoted_at"), "quotes": [],
            }
        g["quotes"].append(q)
    out = list(groups.values())
    for g in out:
        g["count"] = len(g["quotes"])
        g["ids"] = [q["id"] for q in g["quotes"]]
        g["unhandled"] = any(q.get("status") == "new" for q in g["quotes"])
    return out
