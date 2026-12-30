"""GET /api/market/competitors: the newest rival-listing snapshot for the admin Competitors tab.

Under `/api/`, so the session wall covers it. Plain `def` (threadpool), memoised. ADMIN-ONLY: other sellers'
photos and text, for scouting; never expose it on a public path. Store: `automation/competitors.py`.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from automation import competitors
from automation.web import readcache

router = APIRouter()


@router.get("/api/market/competitors")
@readcache.cached()
def market_competitors():
    try:
        return competitors.page_data()
    except Exception as e:  # noqa: BLE001 - the page shows the reason and a Retry button
        raise HTTPException(503, f"competitors read failed: {type(e).__name__}")
