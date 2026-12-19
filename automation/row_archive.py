"""Sales › archive an inquiry or a freight quote: hide it, never delete it.

**How it is stored.** No new column, no migration: `status` is free text on both
tables, so an archived row carries ``archived:<the status it had>`` (for example
``archived:contacted``). Unarchive puts the old status back. Every reader that
asks for one real status (`new`, `contacted`, `open` …) already skips these rows,
so the tab badges (`status = 'new'`) never count an archived row.

**Linked.** A row is linked when its phone (last 10 digits) or its email matches
a CRM contact, or, for a quote, when its thread is a CRM thread. "Archive all
linked" touches only those rows; the person view still lists them.

Archiving writes `inquiries.status` / `freight_quotes.status` and nothing else:
never `contacts`, never a pipeline stage, never a message. Never reads `inventory`.
"""
from __future__ import annotations

import logging

from . import db, freight_log
from .customers_store import phone10

log = logging.getLogger(__name__)

ARCHIVED = "archived"
KINDS = {
    # kind: (table, phone column, email column, statuses, status to fall back to on unarchive)
    "inquiries": ("inquiries", "phone", "email", ("new", "contacted", "closed"), "contacted"),
    "quotes": ("freight_quotes", "buyer_phone", "buyer_email", freight_log.QUOTE_STATUSES, "answered"),
}


class NotReady(RuntimeError):
    """`freight_quotes.status` does not exist yet (migration 021 not applied)."""


# ───────────────────────────── pure helpers ─────────────────────────────

def is_archived(status: str | None) -> bool:
    return (status or "").split(":", 1)[0] == ARCHIVED


def archived_value(status: str | None) -> str:
    return f"{ARCHIVED}:{status or 'new'}"


def previous_status(kind: str, status: str | None) -> str:
    """The status an archived row goes back to."""
    statuses, fallback = KINDS[kind][3], KINDS[kind][4]
    prev = (status or "").split(":", 1)[1] if ":" in (status or "") else ""
    return prev if prev in statuses else fallback


def present(row: dict) -> dict:
    """A row for the API: an archived one shows `status='archived'` and `archived=True`."""
    out = dict(row)
    out["archived"] = is_archived(out.get("status"))
    if out["archived"]:
        out["status"] = ARCHIVED
    return out


def split(rows: list[dict], *, archived: bool) -> list[dict]:
    """Only the archived rows, or only the live ones, each passed through `present`."""
    return [present(r) for r in rows if is_archived(r.get("status")) == archived]


def _email(value: str | None) -> str:
    return (value or "").strip().lower()


def contact_keys(contacts: list[dict]) -> tuple[set[str], set[str], set[str]]:
    """(phones, emails, thread urls) of the CRM contacts."""
    phones, emails, threads = set(), set(), set()
    for c in contacts:
        url = c.get("thread_url") or ""
        threads.add(url)
        p = phone10(c.get("phone")) or (phone10(url[4:]) if url.startswith("sms:") else None)
        if p:
            phones.add(p)
        e = _email(c.get("email")) or (_email(url.split(":", 1)[1]) if url.startswith(("email:", "mailto:")) else "")
        if e:
            emails.add(e)
    threads.discard("")
    return phones, emails, threads


def linked_ids(rows: list[dict], contacts: list[dict]) -> list[int]:
    """Ids of the live rows that belong to a known customer."""
    phones, emails, threads = contact_keys(contacts)
    out = []
    for r in rows:
        if is_archived(r.get("status")):
            continue
        if (phone10(r.get("phone")) in phones or _email(r.get("email")) in emails
                or (r.get("thread_url") or None) in threads):
            out.append(int(r["id"]))
    return out


def rows_of_person(rows: list[dict], phone: str | None, email: str | None) -> list[dict]:
    p, e = phone10(phone), _email(email)
    return [r for r in rows if (p and phone10(r.get("phone")) == p) or (e and _email(r.get("email")) == e)]


# ───────────────────────────── DB seams ─────────────────────────────

def _check(kind: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    if kind == "quotes" and not freight_log.schema_ready():
        raise NotReady(freight_log.MIGRATION_HINT)


def _status(kind: str, row_id: int) -> str | None:
    """The stored status, '' for a row without one, None when the id does not exist."""
    row = db.fetch_one(f"SELECT status FROM {KINDS[kind][0]} WHERE id = %s", (int(row_id),))
    return None if row is None else (row.get("status") or "")


def _set(kind: str, row_id: int, status: str) -> None:
    stamp = ", status_changed_at = now()" if kind == "quotes" else ""
    db.execute(f"UPDATE {KINDS[kind][0]} SET status = %s{stamp} WHERE id = %s", (status, int(row_id)))


def _keys(kind: str) -> list[dict]:
    """id, status and the matching keys of every row: nothing else is selected."""
    table, phone, email = KINDS[kind][:3]
    thread = "thread_url" if kind == "quotes" else "NULL AS thread_url"
    return db.fetch_all(f"SELECT id, status, {phone} AS phone, {email} AS email, {thread} FROM {table}")


def _contacts() -> list[dict]:
    return db.fetch_all("SELECT thread_url, phone, email FROM contacts")


def _archive_many(kind: str, ids: list[int]) -> int:
    stamp = ", status_changed_at = now()" if kind == "quotes" else ""
    return db.execute(
        f"UPDATE {KINDS[kind][0]} SET status = %s || COALESCE(status, 'new'){stamp} "
        "WHERE id = ANY(%s) AND split_part(COALESCE(status, ''), ':', 1) <> %s",
        (ARCHIVED + ":", list(ids), ARCHIVED),
    ) or 0


def _archived_count(kind: str) -> int:
    row = db.fetch_one(
        f"SELECT count(*) AS n FROM {KINDS[kind][0]} WHERE split_part(COALESCE(status, ''), ':', 1) = %s",
        (ARCHIVED,))
    return int((row or {}).get("n") or 0)


def _person_inquiries() -> list[dict]:
    return db.fetch_all(
        "SELECT id, kind, status, created_at, quantity_interested, zip_code, lot_id, phone, email "
        "FROM inquiries ORDER BY created_at DESC")


def _person_quotes() -> list[dict]:
    status = "status" if freight_log.schema_ready() else "'new' AS status"
    return db.fetch_all(
        f"SELECT id, {status}, quoted_at, quantity, origin_zip, dest_zip, lot_id, "
        "buyer_phone AS phone, buyer_email AS email FROM freight_quotes ORDER BY quoted_at DESC")


# ───────────────────────────── API ─────────────────────────────

def archive(kind: str, row_id: int) -> dict | None:
    """Hide one row. None when the id does not exist. A second call changes nothing."""
    _check(kind)
    cur = _status(kind, row_id)
    if cur is None:
        return None
    changed = not is_archived(cur)
    if changed:
        _set(kind, row_id, archived_value(cur))
    return {"id": int(row_id), "archived": True, "changed": changed}


def unarchive(kind: str, row_id: int) -> dict | None:
    """Show one row again with the status it had. None when the id does not exist."""
    _check(kind)
    cur = _status(kind, row_id)
    if cur is None:
        return None
    changed = is_archived(cur)
    status = previous_status(kind, cur) if changed else cur
    if changed:
        _set(kind, row_id, status)
    return {"id": int(row_id), "archived": False, "changed": changed, "status": status}


def archived_count(kind: str) -> int:
    """For the "Show archived (N)" toggle. An extra: a failure reads 0 and never breaks the list."""
    try:
        if kind == "quotes" and not freight_log.schema_ready():
            return 0
        return _archived_count(kind)
    except Exception:  # noqa: BLE001
        log.warning("archived count failed for %s", kind, exc_info=True)
        return 0


def linked_counts() -> dict:
    """How many live rows "Archive all linked" would hide, per kind."""
    contacts = _contacts()
    out = {}
    for kind in KINDS:
        ready = kind != "quotes" or freight_log.schema_ready()
        out[kind] = len(linked_ids(_keys(kind), contacts)) if ready else 0
    return out


def archive_linked(kind: str) -> dict:
    """Hide every live row of `kind` that belongs to a known customer."""
    _check(kind)
    ids = linked_ids(_keys(kind), _contacts())
    return {"kind": kind, "archived": _archive_many(kind, ids) if ids else 0}


def site_rows(phone: str | None, email: str | None) -> dict:
    """One person's inquiries and freight quotes, archived ones included (marked)."""
    if not (phone10(phone) or _email(email)):
        return {"inquiries": [], "quotes": []}
    try:
        inquiries, quotes = _person_inquiries(), _person_quotes()
    except Exception:  # noqa: BLE001 - an extra on the person view; the timeline still loads
        log.warning("site rows failed", exc_info=True)
        return {"inquiries": [], "quotes": []}
    strip = lambda r: {k: v for k, v in present(r).items() if k not in ("phone", "email")}  # noqa: E731
    return {"inquiries": [strip(r) for r in rows_of_person(inquiries, phone, email)],
            "quotes": [strip(r) for r in rows_of_person(quotes, phone, email)]}
