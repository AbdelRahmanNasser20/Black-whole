"""Routes for Last Call: every tracked lot that ended cheap.

    GET /deals/last-call        the page (indexable; the rows come from the JSON)
    GET /deals/api/last-call    the rows

**The gate is here, on the server.** The full history (filters, sort, paging) is
for a signed-in platform user on plan `pro`, or the operator's admin session.
Everyone else gets `last_call.preview()`: the newest 10 rows and the true totals,
whatever the query string says, so the history cannot be walked for free. The
plan is read from `platform_users` on every request; nothing the client sends
is trusted. An auth or DB failure reads as the preview.

Both answers are per-viewer: `Cache-Control: private, no-store`, never in
`edge_cache.PATHS`, never through `readcache`. The scrape guard rate-limits the
JSON like every `/deals/api/` path. Handlers are plain `def`: they touch the DB.
"""
from __future__ import annotations

import importlib
import logging
from datetime import date

from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse

from .. import config
from . import auth as auth_svc
from . import last_call, lot_pages, platform_auth, platform_finds, public_deals

log = logging.getLogger(__name__)
router = APIRouter()
PRIVATE = {"Cache-Control": "private, no-store"}
PRICE = "$5/month"


def _app():
    return importlib.import_module("automation.web.app")   # lazy: app imports this module


def access(request: Request) -> tuple[str, bool]:
    """("full" | "preview", signed in?). Full = admin session, or plan `pro`."""
    if auth_svc.request_has_session(request):
        return "full", True
    try:
        user = platform_auth.maybe_user(request)
        if user is None:
            return "preview", False
        plan = platform_finds.saved_plan(user["user_id"])[0]
    except Exception:  # noqa: BLE001 - a failed lookup never opens the gate
        log.warning("last call: plan lookup failed; serving the preview", exc_info=True)
        return "preview", False
    return ("full" if plan == "pro" else "preview"), True


def _photos(out: dict, signed_in: bool) -> dict:
    try:
        show = lot_pages.show_photos(signed_in)
    except Exception:  # noqa: BLE001 - no setting read, no photos
        show = False
    return out if show else last_call.strip_photos(out)


@router.get("/deals/last-call", response_class=HTMLResponse)
def last_call_page(request: Request):
    level, signed_in = access(request)
    webapp = _app()
    memo = last_call.snapshot()             # memo only: starts the background read, never waits
    return webapp.templates.TemplateResponse(request, "deals_last_call.html", {
        "base_url": config.PLATFORM_BASE_URL,
        "robots_index": not request.query_params,
        "access": level, "signed_in": signed_in, "price": PRICE,
        "billing_live": webapp._platform_billing_live(),
        "counts": (memo or {}).get("counts"),
        "share_pct": round(last_call.SHARE * 100),
    }, headers=PRIVATE if signed_in else None)


@router.get("/deals/api/last-call")
def last_call_api(
    request: Request, kind: str | None = Query(None, max_length=20),
    q: str | None = Query(None, max_length=80), category: str | None = Query(None, max_length=40),
    state: str | None = Query(None, max_length=2), site: str | None = Query(None, max_length=40),
    near: str | None = Query(None, max_length=80),
    radius: float | None = Query(None, ge=1, le=public_deals.RADIUS_MAX),
    min_price: float | None = Query(None, ge=0), max_price: float | None = Query(None, ge=0),
    closed_from: date | None = None, closed_to: date | None = None,
    sort: str | None = Query(None, max_length=20), page: int = Query(1, ge=1), per_page: int = 25,
):
    level, signed_in = access(request)
    if level != "full":
        # The fixed preview. No filter, sort or page is read on this branch.
        out = last_call.preview()
        out["upgrade"] = {"price": PRICE, "billing_live": _app()._platform_billing_live(),
                          "signed_in": signed_in}
        return JSONResponse(jsonable_encoder(_photos(out, signed_in)), headers=PRIVATE)
    try:
        filters = last_call.clean_filters(
            kind=kind, q=q, category=category, state=state, site=site, min_price=min_price,
            max_price=max_price, closed_from=closed_from, closed_to=closed_to, sort=sort)
        origin = public_deals.resolve_origin(near, radius)
        out = last_call.fetch_page(filters, origin=origin, page=page, per_page=per_page)
    except Exception:  # noqa: BLE001 - a slow or failed read is a 503 with words, never a 500
        log.warning("last call: page read failed", exc_info=True)
        return JSONResponse({"detail": "last_call_unavailable"}, status_code=503, headers=PRIVATE)
    return JSONResponse(jsonable_encoder(_photos(out, signed_in)), headers=PRIVATE)
