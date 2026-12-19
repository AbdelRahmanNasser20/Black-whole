"""Meta lead-ad webhook. Public (Meta calls it), so NOT under `/api/`. Logic: `automation/meta_leads.py`.

  GET  /meta/leads   Meta's one-time handshake: echo `hub.challenge` when `hub.verify_token` is ours.
  POST /meta/leads   a `leadgen` event. Signature checked on the raw body, answered at once;
                     the lead itself is read from Meta on the module's own worker pool.

Dark-ship gate: 404 until META_PAGE_TOKEN is set; POST also needs META_APP_SECRET.
The handlers are `async` only to read the raw body; they make no DB or network call.
"""
from __future__ import annotations

import hmac
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from automation import meta_leads
from automation.web import rate_limit

router = APIRouter()
MAX_BODY = 256 * 1024


def _limit(request: Request, kind: str, limit: int) -> None:
    if not rate_limit.allow(f"meta-leads-{kind}:{rate_limit.client_ip(request)}", limit=limit):
        raise HTTPException(429, "rate_limited")


@router.get("/meta/leads")
async def meta_leads_verify(request: Request):
    if not meta_leads.enabled():
        raise HTTPException(404, "not found")
    _limit(request, "verify", 30)
    q, want = request.query_params, meta_leads.verify_token()
    if not want or q.get("hub.mode") != "subscribe" or not hmac.compare_digest(q.get("hub.verify_token") or "", want):
        raise HTTPException(403, "forbidden")
    return PlainTextResponse(q.get("hub.challenge") or "")


@router.post("/meta/leads")
async def meta_leads_event(request: Request):
    if not (meta_leads.enabled() and meta_leads.app_secret()):
        raise HTTPException(404, "not found")
    _limit(request, "event", 600)
    body = await request.body()
    if len(body) > MAX_BODY or not meta_leads.signature_ok(
            meta_leads.app_secret(), body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(403, "forbidden")
    try:
        payload = json.loads(body)
    except ValueError:
        return {"ok": True, "leads": 0}
    ids = meta_leads.leadgen_ids(payload)
    for lead_id, form_id in ids:
        meta_leads.fetch_async(lead_id, form_id)
    return {"ok": True, "leads": len(ids)}
