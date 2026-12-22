"""Sales notes and the stage: what the operator writes about a PERSON from a Sales row.

The only writes this repo makes to the CRM table `contacts`: it appends a dated line
(`YYYY-MM-DD site: text`) to `contacts.notes`, and `set_stage` sets `pipeline_stage` on every
thread row of one person (with a dated note line that says what changed). A person is found by 10-digit phone, else
by lower-case email — the same rule as `customers_store`. A person the CRM does not know
gets a contact row keyed like the CRM's own intake (`sms:+1XXXXXXXXXX`, else `mailto:<email>`).

Never overwrites a note, never deletes, never reads `inventory`.
"""
from __future__ import annotations

import re
from datetime import date

from . import db
from .customers_store import phone10

NOTE_CHARS = 500        # one note
NOTES_CHARS = 8000      # all notes on one contact row
KEYS_MAX = 300

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DIGITS10 = r"right(regexp_replace(COALESCE(phone, ''), '\D', '', 'g'), 10)"

_MATCH_SQL = f"""
SELECT thread_url, phone, email, notes, last_msg_at, pipeline_stage FROM contacts
WHERE {_DIGITS10} = ANY(%s) OR lower(COALESCE(email, '')) = ANY(%s) OR thread_url = ANY(%s)
"""

_CREATE_SQL = """
INSERT INTO contacts (thread_url, platform, buyer_name, phone, email, account_id, pipeline_stage)
VALUES (%s, %s, %s, %s, %s, %s, 'new')
ON CONFLICT (thread_url) DO NOTHING
"""

_APPEND_SQL = """
UPDATE contacts SET notes = concat_ws(E'\\n', NULLIF(notes, ''), %s::text), updated_at = now()
WHERE thread_url = %s
"""


_STAGE_SQL = """
UPDATE contacts SET pipeline_stage = %s, updated_at = now() WHERE thread_url = ANY(%s)
"""

# The CRM's own stage list (facebook_scraper_Claude). Keep the two in step.
STAGES = ("new", "needs_reply", "qualifying", "routing", "negotiating", "closing", "parked", "won", "lost")


# ───────────────────────────── pure helpers ─────────────────────────────

def clean_email(value: str | None) -> str | None:
    email = (value or "").strip().lower()
    return email if _EMAIL.match(email) else None


def key_of(phone: str | None, email: str | None) -> str | None:
    """The person key the browser uses too: 10 digits, else the lower-case email."""
    return phone10(phone) or clean_email(email)


def lines_of(notes: str | None) -> list[str]:
    return [ln.strip() for ln in (notes or "").splitlines() if ln.strip()]


def note_line(text: str | None, today: str, label: str = "site") -> str:
    body = re.sub(r"\s+", " ", text or "").strip()[:NOTE_CHARS]
    if not body:
        raise ValueError("empty")
    return f"{today} {label}: {body}"


def _merged(rows: list[dict]) -> list[str]:
    out: list[str] = []
    for row in rows:
        for line in lines_of(row.get("notes")):
            if line not in out:
                out.append(line)
    return out


# ───────────────────────────── DB ─────────────────────────────

def _today() -> str:
    return date.today().isoformat()


def _match_many(phones: list[str], emails: list[str]) -> list[dict]:
    urls = [f"sms:+1{p}" for p in phones] + [f"mailto:{e}" for e in emails]
    return db.fetch_all(_MATCH_SQL, (phones, emails, urls))


def _matches(phone: str | None, email: str | None) -> list[dict]:
    """Every contact row of this person. Phone wins: an email is used only without a phone."""
    return _match_many([phone] if phone else [], [email] if email and not phone else [])


def _create(thread_url: str, platform: str, name: str | None, phone: str | None, email: str | None,
            account_id: str = "site_form") -> None:
    db.execute(_CREATE_SQL, (thread_url, platform, name, phone, email, account_id))


def _append(thread_url: str, line: str) -> int:
    return db.execute(_APPEND_SQL, (line, thread_url))


# ───────────────────────────── API ─────────────────────────────

def add_note(*, phone: str | None, email: str | None, name: str | None, text: str | None,
             label: str = "site", account_id: str | None = None) -> dict:
    """Append one note to the person. The same line on the same day is stored once."""
    p, e = phone10(phone), clean_email(email)
    if not (p or e):
        raise ValueError("no_person")
    line = note_line(text, _today(), label)
    rows = _matches(p, e)
    have = _merged(rows)
    if line in have:
        return {"key": p or e, "added": False, "notes": have}
    own = f"sms:+1{p}" if p else f"mailto:{e}"
    if not rows:
        _create(own, "sms" if p else "email", (name or "").strip()[:120] or None, f"+1{p}" if p else None, e,
                **({"account_id": account_id} if account_id else {}))
        target = {"thread_url": own, "notes": None}
    else:
        rows.sort(key=lambda r: (r["thread_url"] == own, str(r.get("last_msg_at") or "")), reverse=True)
        target = rows[0]
    if len(target.get("notes") or "") + len(line) + 1 > NOTES_CHARS:
        raise ValueError("full")
    _append(target["thread_url"], line)
    return {"key": p or e, "added": True, "notes": have + [line]}


def _person_rows(key: str) -> list[dict]:
    """Every contact row behind a person key: 10 digits, else an email, else the thread itself."""
    key = (key or "").strip()
    if re.fullmatch(r"\d{10}", key):
        return _match_many([key], [])
    email = clean_email(key)
    if email:
        return _match_many([], [email])
    return db.fetch_all(_MATCH_SQL, ([], [], [key])) if key else []


def _set_stage(thread_urls: list[str], stage: str) -> int:
    return db.execute(_STAGE_SQL, (stage, thread_urls))


def set_stage(*, key: str | None, stage: str | None) -> dict:
    """Move one person to a stage: every thread row of theirs, plus one dated note line.
    ValueError('bad_stage') for a stage the CRM does not know, LookupError for an unknown person."""
    if stage not in STAGES:
        raise ValueError("bad_stage")
    rows = _person_rows(key or "")
    if not rows:
        raise LookupError("no_person")
    rows.sort(key=lambda r: str(r.get("last_msg_at") or ""), reverse=True)
    old = next((r.get("pipeline_stage") for r in rows if r.get("pipeline_stage")), None)
    if all(r.get("pipeline_stage") == stage for r in rows):
        return {"key": key, "stage": stage, "changed": False}
    _set_stage([r["thread_url"] for r in rows], stage)
    line = f"{_today()} site: stage {old or 'none'} -> {stage}"
    if line not in _merged(rows) and len(rows[0].get("notes") or "") + len(line) + 1 <= NOTES_CHARS:
        _append(rows[0]["thread_url"], line)
    return {"key": key, "stage": stage, "changed": True, "from": old}


def _row_keys(row: dict) -> set[str]:
    url = row["thread_url"]
    keys = {phone10(row.get("phone")), clean_email(row.get("email"))}
    if url.startswith("sms:"):
        keys.add(phone10(url[4:]))
    if url.startswith("mailto:"):
        keys.add(clean_email(url[7:]))
    return keys - {None}


def notes_for(keys: list[str]) -> dict[str, list[str]]:
    """{person key: note lines} for the keys that have a note. One query."""
    phones = sorted({k for k in keys if re.fullmatch(r"\d{10}", k or "")})[:KEYS_MAX]
    emails = sorted({k for k in (clean_email(k) for k in keys) if k})[:KEYS_MAX]
    if not (phones or emails):
        return {}
    rows = [(r, _row_keys(r)) for r in _match_many(phones, emails)]
    out: dict[str, list[str]] = {}
    for key in phones + emails:
        lines = _merged([r for r, ks in rows if key in ks])
        if lines:
            out[key] = lines
    return out
