"""Admin read side for Sales › Customers (the CRM `contacts` + `messages` tables).

All under `/api/`, behind the session wall. Read-only, except the one note write:
  GET /api/people?q=&waiting=us|them&channel=&sources=&lots=&limit=&offset=   one row per PERSON
  GET /api/people/person?key=<phone, email or thread>          details + merged timeline
  GET /api/people/stats?sources=&lots=                         totals for the chips
  (`sources` = comma list of customers_store.SOURCES keys; empty = all but the old Marketplace)
  (`lots` = comma list of lot ids and `none` = "No lot yet"; empty = no lot filter; automation/customer_lots.py)
  GET /api/people/notes?keys=<phone10 or email, comma list>     note lines per person
  POST /api/people/notes {phone, email, name, text}             append one note to the person
  POST /api/people/stage {key, stage}                           move the person to a stage (every thread row)
  GET /api/people/compose?key=                                  what the reply composer shows (channels, limits)
  POST /api/people/send {key, channel, body, subject}           ONE text or email, operator-pressed (sales_send.py)
  POST /api/people/draft {key, body}                            keep the text as a `site draft:` note, nothing sent
  GET /api/sales-crm?q=&sources=&lots=&stages=&since=&until=&min_chairs=&waiting=&bbox=   the one Customers
      screen: list rows + pins of the same people + lead layers + lots + chips (automation/sales_crm.py)
  GET /api/sales-map?sources=&lots=&since=&until=&min_chairs=&waiting= pins for Sales > Map (automation/sales_map.py)

The paths say `people`, not `customers`: PR #188 (feat/lead-funnel) already owns
`/api/customers` and the `customers` view key for its map.

Every handler is a plain `def`: FastAPI runs it on the threadpool, so the DB
calls never sit on the event loop. The grouping lives in `automation/customers_store.py`.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from automation import customer_notes, customers_store, sales_crm, sales_map, sales_send
from automation.web import readcache

router = APIRouter()


def _sources(value: str) -> list[str] | None:
    """`a,b` -> ['a', 'b']. Empty = None = the default set (every source but the old Marketplace)."""
    return [s.strip() for s in value.split(",") if s.strip()] or None


@router.get("/api/people")
@readcache.cached()
def people_list(q: str = "", waiting: str = "", channel: str = "", sources: str = "", lots: str = "",
                limit: int = 200, offset: int = 0):
    if waiting and waiting not in customers_store.WAITING:
        raise HTTPException(400, "unknown waiting filter")
    try:
        return customers_store.list_people(q=q.strip()[:80], waiting=waiting, channel=channel.strip().lower(),
                                           sources=_sources(sources), lots=_sources(lots),
                                           limit=max(1, min(limit, 500)), offset=max(0, offset))
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.get("/api/people/stats")
@readcache.cached()
def people_stats(sources: str = "", lots: str = ""):
    try:
        return customers_store.stats(_sources(sources), _sources(lots))
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.get("/api/people/person")
@readcache.cached()
def people_person(key: str):
    found = customers_store.person(key)
    if found is None:
        raise HTTPException(404, "no such customer")
    return found


@router.get("/api/people/notes")
@readcache.cached()
def people_notes(keys: str = ""):
    return {"notes": customer_notes.notes_for([k.strip().lower() for k in keys.split(",") if k.strip()])}


@router.post("/api/people/notes")
def people_add_note(payload: dict):
    """Append one note to the person behind a Sales row. The write middleware drops the 15 s memo."""
    body = payload or {}
    try:
        return customer_notes.add_note(phone=body.get("phone"), email=body.get("email"),
                                       name=body.get("name"), text=body.get("text"))
    except ValueError as err:
        raise HTTPException(422, {"error": str(err)})


@router.get("/api/sales-map")
@readcache.cached()
def sales_map_points(sources: str = "", lots: str = "", since: str = "", until: str = "", min_chairs: int = 0,
                     waiting: int = 0):
    """Sales > Map. No `sources` = every source but the old Marketplace account."""
    try:
        return sales_map.payload(sources=_sources(sources), lot_filter=_sources(lots), since=since.strip() or None, until=until.strip() or None,
                                 min_chairs=max(0, min_chairs), waiting=bool(waiting))
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.post("/api/people/stage")
def people_set_stage(payload: dict):
    """Move one person to a pipeline stage. The write middleware drops the 15 s memo."""
    body = payload or {}
    try:
        return customer_notes.set_stage(key=body.get("key"), stage=body.get("stage"))
    except ValueError as err:
        raise HTTPException(422, {"error": str(err)})
    except LookupError:
        raise HTTPException(404, {"error": "no_person"})


_SEND_STATUS = {"send_off": 503, "day_cap": 429, "too_soon": 429, "opted_out": 409, "do_not_contact": 409,
                "provider": 502}


def _send_error(err: sales_send.SendError) -> HTTPException:
    return HTTPException(_SEND_STATUS.get(err.code, 422), {"error": err.code, **err.extra})


@router.get("/api/people/compose")
def people_compose(key: str):
    """The reply composer of one person. Not memoised: the limits change with every send."""
    try:
        return sales_send.compose(key)
    except LookupError:
        raise HTTPException(404, {"error": "no_person"})


@router.post("/api/people/send")
def people_send(payload: dict):
    """Send ONE message the operator wrote and confirmed. The destination comes from the CRM row:
    nothing but `key`, `channel`, `body` and `subject` is read from the request."""
    body = payload or {}
    try:
        return sales_send.send(key=body.get("key"), channel=body.get("channel"), body=body.get("body"),
                               subject=body.get("subject"))
    except sales_send.SendError as err:
        raise _send_error(err)
    except LookupError:
        raise HTTPException(404, {"error": "no_person"})


@router.post("/api/people/draft")
def people_draft(payload: dict):
    body = payload or {}
    try:
        return sales_send.save_draft(key=body.get("key"), body=body.get("body"))
    except sales_send.SendError as err:
        raise _send_error(err)
    except ValueError as err:
        raise HTTPException(422, {"error": str(err)})
    except LookupError:
        raise HTTPException(404, {"error": "no_person"})


@router.get("/api/sales-crm")
@readcache.cached()
def sales_crm_screen(q: str = "", sources: str = "", lots: str = "", stages: str = "", since: str = "",
                     until: str = "", min_chairs: int = 0, waiting: int = 0, bbox: str = ""):
    """Sales > Customers: the list and the map of the same filtered people, in one answer."""
    try:
        return sales_crm.payload(q=q.strip()[:80], sources=_sources(sources), lot_filter=_sources(lots),
                                 stages=_sources(stages), since=since.strip() or None, until=until.strip() or None,
                                 min_chairs=max(0, min_chairs), waiting=bool(waiting), bbox=bbox.strip() or None)
    except ValueError as err:
        raise HTTPException(400, str(err))
