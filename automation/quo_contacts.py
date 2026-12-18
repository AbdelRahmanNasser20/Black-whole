"""A Quo (ex-OpenPhone) contact for every new subscriber that has a US phone.

Contact creation only: this module never sends a text and never places a call
(`quo_text.py` owns the one automatic text, behind its own switches).

- Dark-ship gate: no `QUO_API_KEY` = no outbound call. `QUO_CONTACTS_ENABLED=0`
  turns it off with the key set.
- `submit(row)` is called by `inventory.create_subscriber` for a NEW row. The
  work runs on this module's own one-thread pool, after the lead is on file:
  never on the event loop, never on the shared `asyncio.to_thread` pool. One
  thread also keeps "search, then create" in order, so two signups with one
  phone cannot both create.
- Search or skip: Quo has no phone filter, so the pass reads the contact list
  and skips a phone that is already there. If the list cannot be read, nothing
  is created (a duplicate is worse than a missing contact).
- Every failure is logged and swallowed. A signup never fails because of Quo.

This account has no custom fields: the note (chairs, city/state/ZIP, source)
goes in `role`, the same place the hand-made contacts keep it.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .lead_funnel import _SOURCE_LABELS, e164

API = "https://api.openphone.com/v1/contacts"
TIMEOUT_SEC = 30
MAX_PAGES = 40          # 50 contacts a page
_pool: ThreadPoolExecutor | None = None


def enabled() -> bool:
    return bool(os.getenv("QUO_API_KEY")) and os.getenv("QUO_CONTACTS_ENABLED", "1").strip() != "0"


def _http(method: str, url: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": os.environ["QUO_API_KEY"], "Content-Type": "application/json",
                 "User-Agent": "blackwhole-site/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as r:
        return json.loads(r.read() or b"{}")


def existing_phones(http=_http) -> set[str]:
    """Every phone in the Quo contact list, as +1XXXXXXXXXX. Raises when the list is not complete."""
    phones: set[str] = set()
    token = None
    for _ in range(MAX_PAGES):
        q = {"maxResults": 50, **({"pageToken": token} if token else {})}
        page = http("GET", f"{API}?{urllib.parse.urlencode(q)}")
        for c in page.get("data") or []:
            for p in (c.get("defaultFields") or {}).get("phoneNumbers") or []:
                n = e164(p.get("value"))
                if n:
                    phones.add(n)
        token = page.get("nextPageToken")
        if not token:
            return phones
    raise RuntimeError("Quo contact list is longer than MAX_PAGES")


def note(sub: dict) -> str:
    """`Buyer · 250 chairs · Apple Valley CA 92307 · src site freight quote`"""
    qty = sub.get("quantity_wanted")
    place = " ".join(str(x).strip() for x in (sub.get("city"), sub.get("state"), sub.get("zip_code")) if x)
    src = _SOURCE_LABELS.get(sub.get("source") or "", sub.get("source"))
    return " · ".join(x for x in ("Buyer", f"{qty} chairs" if qty else "", place, f"src {src}" if src else "") if x)


def payload(sub: dict, phone: str) -> dict:
    first, _, last = (sub.get("name") or "").strip().partition(" ")
    if not first:
        first, last = "Chair buyer", f"({phone[2:5]})"
    fields = {"firstName": first, "lastName": last.strip() or None, "role": note(sub),
              "phoneNumbers": [{"name": "Phone", "value": phone}]}
    email = (sub.get("email") or "").strip()
    if email:
        fields["emails"] = [{"name": "Email", "value": email}]
    return {"defaultFields": fields}


def create_for(sub: dict, http=_http) -> str:
    """'created' | 'exists' | 'no_phone' | 'off' | 'failed'. Never raises."""
    try:
        if not enabled():
            return "off"
        phone = e164((sub or {}).get("phone"))
        if not phone:
            return "no_phone"
        if phone in existing_phones(http):
            return "exists"
        http("POST", API, payload(sub, phone))
        return "created"
    except Exception as e:  # noqa: BLE001 — bookkeeping never breaks a signup
        print(f"[quo-contacts] subscriber {(sub or {}).get('id')} not created: {type(e).__name__}: {str(e)[:160]}")
        return "failed"


def submit(sub: dict | None) -> bool:
    """Queue the contact for a new subscriber. True when queued. Never raises."""
    global _pool
    try:
        if not sub or not enabled() or not e164(sub.get("phone")):
            return False
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="quo-contacts")
        _pool.submit(create_for, dict(sub))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[quo-contacts] not queued: {e!r}")
        return False
