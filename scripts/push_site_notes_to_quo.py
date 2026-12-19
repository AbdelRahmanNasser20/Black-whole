"""Copy the notes written on the admin Sales views to the matching Quo contact, each line once.

    .venv/bin/python scripts/push_site_notes_to_quo.py            # dry run: counts only, sends nothing
    .venv/bin/python scripts/push_site_notes_to_quo.py --apply    # create the Quo contact notes

A site note is one line `YYYY-MM-DD site: text` in the CRM `contacts.notes`
(automation/customer_notes.py). For every such line not yet in `crm_note_pushes`
(migration 043, PENDING) the script finds the Quo contact by phone, else email, and adds the
line as a contact note. It never creates, renames or edits a Quo contact, and sends no message.

Quo public API, version 2026-03-30 (key in `QUO_API_KEY`, sent as the `Authorization` header):
  GET  https://api.quo.com/contacts/search?phoneNumber=+1XXXXXXXXXX   (or ?email=)
  POST https://api.quo.com/contacts/{contactId}/notes   {"text": "..."}   (2,000 characters at most)
Docs: https://www.quo.com/docs/2026-03-30/contact-notes/create-a-contact-note.md

The marker row is written BEFORE the note is sent: a crash loses one push, never sends twice.
A failed send removes its own marker, so the next run tries again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from automation import config  # noqa: E402,F401  (loads .env)
from automation import db  # noqa: E402
from automation.customers_store import phone10  # noqa: E402

API = "https://api.quo.com"
VERSION = "2026-03-30"
TARGET = "quo"
SITE_LINE = re.compile(r"^\d{4}-\d{2}-\d{2} site: \S")

_ROWS_SQL = "SELECT thread_url, phone, email, notes FROM contacts WHERE notes LIKE %s"
_DONE_SQL = "SELECT thread_url, line_hash FROM crm_note_pushes WHERE target = %s"
_CLAIM_SQL = """
INSERT INTO crm_note_pushes (target, thread_url, line_hash) VALUES (%s, %s, %s)
ON CONFLICT DO NOTHING
"""
_FILL_SQL = """
UPDATE crm_note_pushes SET quo_contact_id = %s, quo_note_id = %s
WHERE target = %s AND thread_url = %s AND line_hash = %s
"""
_RELEASE_SQL = "DELETE FROM crm_note_pushes WHERE target = %s AND thread_url = %s AND line_hash = %s"


def line_hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def site_lines(notes: str | None) -> list[str]:
    """The lines the site wrote. Lines from the intake, Muse or a call sync are not ours to push."""
    return [ln.strip() for ln in (notes or "").splitlines() if SITE_LINE.match(ln.strip())]


def pending(rows: list[dict], done: set[tuple[str, str]]) -> list[dict]:
    """One item per site line that has no marker yet."""
    out = []
    for row in rows:
        for line in site_lines(row.get("notes")):
            if (row["thread_url"], line_hash(line)) not in done:
                out.append({"thread_url": row["thread_url"], "phone": phone10(row.get("phone")) or
                            phone10(row["thread_url"][4:] if row["thread_url"].startswith("sms:") else ""),
                            "email": (row.get("email") or "").strip().lower() or None, "line": line})
    return out


def _call(method: str, path: str, key: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": key, "Quo-Api-Version": VERSION,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return json.loads(res.read() or b"{}")


def find_contact(item: dict, key: str) -> str | None:
    """The Quo contact id for this person, or None. More than one match = None (never guess)."""
    for name, value in (("phoneNumber", f"+1{item['phone']}" if item["phone"] else None), ("email", item["email"])):
        if not value:
            continue
        found = _call("GET", "/contacts/search?" + urllib.parse.urlencode({name: value}), key).get("data") or []
        if len(found) == 1:
            return found[0]["id"]
        if found:
            return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="create the Quo contact notes (default: dry run)")
    ap.add_argument("--limit", type=int, default=50, help="most notes to push in one run")
    args = ap.parse_args()

    rows = db.fetch_all(_ROWS_SQL, ("%site: %",))
    try:
        done = {(r["thread_url"], r["line_hash"]) for r in db.fetch_all(_DONE_SQL, (TARGET,))}
    except Exception as err:
        print(f"crm_note_pushes is not readable ({type(err).__name__}). Apply migration 043 first:\n"
              "  .venv/bin/python scripts/apply_sql.py scripts/sql/043_crm_note_pushes.sql")
        return 2
    todo = pending(rows, done)[: args.limit]
    print(f"{len(todo)} site note line(s) to push")
    if not args.apply:
        print("Dry run. Nothing was sent. Add --apply to create the notes in Quo.")
        return 0
    key = os.getenv("QUO_API_KEY", "").strip()
    if not key:
        print("QUO_API_KEY is not set.")
        return 2

    pushed = skipped = failed = 0
    for item in todo:
        mark = (TARGET, item["thread_url"], line_hash(item["line"]))
        try:
            contact_id = find_contact(item, key)
        except urllib.error.URLError as err:
            print(f"Quo search failed: {err}")
            return 1
        if not contact_id:
            skipped += 1        # no Quo contact, or more than one: left for the next run
            continue
        if not db.execute(_CLAIM_SQL, mark):
            continue            # another run has this line
        try:
            note = _call("POST", f"/contacts/{contact_id}/notes", key, {"text": item["line"][:2000]})
            db.execute(_FILL_SQL, (contact_id, (note.get("data") or {}).get("id"), *mark))
            pushed += 1
        except Exception as err:
            db.execute(_RELEASE_SQL, mark)
            failed += 1
            print(f"push failed ({type(err).__name__}); the line stays pending")
    print(f"pushed {pushed}, no single Quo contact {skipped}, failed {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
