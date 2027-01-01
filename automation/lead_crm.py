"""A lead -> the operator's outside CRM list. One neutral record, any number of sinks.

Why this file exists (operator, 2026-12-31): a Facebook form lead must also land in his lead list (Notion "Recent
leads" today), and the list may be another product later. So nothing here knows Notion:

  record(lead, event)  builds ONE plain dict from our own inquiry row. No CRM names in it.
  push(lead, event)    hands that dict to every sink named in LEAD_CRM_SINKS. It never raises.
  register(name, f)    adds a sink. A sink is any object with `upsert(record)`.

To move to another CRM: write `lead_crm_<name>.py` with one class that has `upsert(record)`, register it at the
bottom of this file, set LEAD_CRM_SINKS=<name>. The callers (`meta_leads.ingest`, `lead_confirm._text`) do not change.

Events:  "new"    = the lead was stored (nobody answered yet)
         "texted" = the confirmation text went out

Dark-ship gate: LEAD_CRM_SINKS unset = no sink, no network call. Each sink also needs its own keys.
Never on the event loop: both callers run in their own daemon threads.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from typing import Callable

log = logging.getLogger(__name__)

EVENTS = ("new", "texted")
_FACTORIES: dict[str, Callable[[], object | None]] = {}
_INBOX = re.compile(r"^Inbox URL: (https://business\.facebook\.com/\S+)$", re.M)
_FB_TAG = "[FB LEAD FORM]"


def register(name: str, factory: Callable[[], object | None]) -> None:
    """`factory()` returns a sink, or None when its keys are not set."""
    _FACTORIES[name] = factory


def sinks() -> list:
    out = []
    for name in (os.getenv("LEAD_CRM_SINKS") or "").replace(" ", "").split(","):
        factory = _FACTORIES.get(name)
        sink = factory() if factory else None
        if sink:
            out.append(sink)
    return out


def _answer(message: str, label: str) -> str | None:
    from . import lead_confirm as lc
    pattern = dict(lc._ANSWERS)[label]
    m = pattern.search(message)
    return lc._safe(m.group(1)) if m else None


def record(lead: dict, event: str, now: datetime | None = None) -> dict:
    """Our inquiry row (the shape `lead_confirm` reads) -> the neutral record every sink gets. Pure but for the
    viewing-place read, which may fail without harm."""
    from . import lead_confirm as lc
    from .customers_store import phone10
    message = lead.get("message") or ""
    fb = message.startswith(_FB_TAG)
    link = _INBOX.search(message)
    interest = None
    try:
        spot = lc.viewing_spot(lead.get("zip_code"), lc._spots()) if fb else None
        interest = (spot or {}).get("interest")
    except Exception:  # noqa: BLE001 - the chair name is an extra
        pass
    return {
        "key": f"inquiry:{lead.get('id')}",
        "event": event,
        "at": now or datetime.now(timezone.utc),
        "name": " ".join((lead.get("name") or "").split()) or None,
        "phone": phone10(lead.get("phone")),                 # 10 digits or None
        "email": (lead.get("email") or "").strip().lower() or None,
        "zip_code": lead.get("zip_code") or None,
        "place": lc._place(lead.get("zip_code")) or None,    # "Columbus OH"
        "chairs": lead.get("quantity_interested") or None,
        "side": "seller" if lead.get("kind") == "sell" else "buyer",
        "source": "facebook_form" if fb else "site",
        "use": _answer(message, "For"),                      # "Church / congregation"
        "needed": _answer(message, "Needed in"),             # "3 month"
        "fulfilment": _answer(message, "Delivery or pickup"),
        "free_day": lc._day(message),                        # "Saturday" when they named one weekday
        "interest": interest,                                # the operator's name for the chairs near them
        "link": link.group(1) if link else None,             # the Messenger thread, when the form opened one
    }


def describe(rec: dict) -> str:
    """One plain line about the request, for any CRM's notes field."""
    bits = [f"{rec['chairs']} chairs" if rec.get("chairs") else "chairs",
            f"for {rec['use'].lower()}" if rec.get("use") else "",
            f"needed in {rec['needed']}" if rec.get("needed") else "",
            rec.get("fulfilment", "").lower() if rec.get("fulfilment") else "",
            f"free {rec['free_day']}" if rec.get("free_day") else ""]
    where = "Facebook form" if rec.get("source") == "facebook_form" else "site form"
    return f"{where}: " + ", ".join(b for b in bits if b)


def push(lead: dict, event: str, now: datetime | None = None) -> int:
    """Send the lead to every live sink. Returns how many took it. Never raises: the CRM list is bookkeeping."""
    if event not in EVENTS:
        return 0
    try:
        live = sinks()
        if not live:
            return 0
        rec = record(lead, event, now)
    except Exception:  # noqa: BLE001
        log.warning("lead crm: no record for lead %s", lead.get("id"), exc_info=True)
        return 0
    done = 0
    for sink in live:
        try:
            sink.upsert(rec)
            done += 1
        except Exception:  # noqa: BLE001 - one sink down never stops the next, the text or the lead
            log.warning("lead crm: sink %s failed for %s", type(sink).__name__, rec["key"], exc_info=True)
    return done


def _notion():
    from . import lead_crm_notion
    return lead_crm_notion.from_env()


register("notion", _notion)
