"""Admin read side for Sales › Customers (the CRM `contacts` + `messages` tables).

All under `/api/`, behind the session wall. Read-only:
  GET /api/people?q=&waiting=us|them&channel=&limit=&offset=   one row per PERSON
  GET /api/people/person?key=<phone, email or thread>          details + merged timeline
  GET /api/people/stats                                        totals for the chips

The paths say `people`, not `customers`: PR #188 (feat/lead-funnel) already owns
`/api/customers` and the `customers` view key for its map.

Every handler is a plain `def`: FastAPI runs it on the threadpool, so the DB
calls never sit on the event loop. The grouping lives in `automation/customers_store.py`.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from automation import customers_store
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
