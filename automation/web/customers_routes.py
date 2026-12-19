"""Admin read side for Sales › Customers (the CRM `contacts` + `messages` tables).

All under `/api/`, behind the session wall. Read-only, except the one note write:
  GET /api/people?q=&waiting=us|them&channel=&limit=&offset=   one row per PERSON
  GET /api/people/person?key=<phone, email or thread>          details + merged timeline
  GET /api/people/stats                                        totals for the chips
  GET /api/people/notes?keys=<phone10 or email, comma list>     note lines per person
  POST /api/people/notes {phone, email, name, text}             append one note to the person

The paths say `people`, not `customers`: PR #188 (feat/lead-funnel) already owns
`/api/customers` and the `customers` view key for its map.

Every handler is a plain `def`: FastAPI runs it on the threadpool, so the DB
calls never sit on the event loop. The grouping lives in `automation/customers_store.py`.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from automation import customer_notes, customers_store
from automation.web import readcache

router = APIRouter()


@router.get("/api/people")
@readcache.cached()
def people_list(q: str = "", waiting: str = "", channel: str = "", limit: int = 200, offset: int = 0):
    if waiting and waiting not in customers_store.WAITING:
        raise HTTPException(400, "unknown waiting filter")
    return customers_store.list_people(q=q.strip()[:80], waiting=waiting, channel=channel.strip().lower(),
                                       limit=max(1, min(limit, 500)), offset=max(0, offset))


@router.get("/api/people/stats")
@readcache.cached()
def people_stats():
    return customers_store.stats()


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
