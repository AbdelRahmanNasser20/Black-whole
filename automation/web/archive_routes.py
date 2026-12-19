"""Sales › archive an inquiry or a freight quote (hide, never delete). Store: `automation/row_archive.py`.

All under `/api/`, behind the session wall. Plain `def` handlers (FastAPI threadpool).
  POST /api/inquiries/{id}/archive | /unarchive
  POST /api/freight-quotes/{id}/archive | /unarchive
  GET  /api/sales/archive-linked            how many live rows belong to a known customer
  POST /api/sales/archive-linked {kind}     archive those rows (kind = inquiries | quotes)
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from automation import row_archive
from automation.web import readcache

router = APIRouter()


def _one(kind: str, row_id: int, fn):
    try:
        out = fn(kind, row_id)
    except row_archive.NotReady as e:
        raise HTTPException(409, str(e))
    if out is None:
        raise HTTPException(404, "not found")
    return out


@router.post("/api/inquiries/{row_id}/archive")
def inquiry_archive(row_id: int):
    return _one("inquiries", row_id, row_archive.archive)


@router.post("/api/inquiries/{row_id}/unarchive")
def inquiry_unarchive(row_id: int):
    return _one("inquiries", row_id, row_archive.unarchive)


@router.post("/api/freight-quotes/{row_id}/archive")
def quote_archive(row_id: int):
    return _one("quotes", row_id, row_archive.archive)


@router.post("/api/freight-quotes/{row_id}/unarchive")
def quote_unarchive(row_id: int):
    return _one("quotes", row_id, row_archive.unarchive)


@router.get("/api/sales/archive-linked")
@readcache.cached()
def archive_linked_counts():
    return row_archive.linked_counts()


@router.post("/api/sales/archive-linked")
def archive_linked(payload: dict):
    try:
        return row_archive.archive_linked((payload or {}).get("kind") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except row_archive.NotReady as e:
        raise HTTPException(409, str(e))
