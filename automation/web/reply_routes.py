"""Web side of the reply watcher (automation/reply_watcher.py).

  POST /hooks/composio             public, signed by Composio: "a mail landed" -> sweep that inbox in the background
  GET  /admin/replies/<id>         admin: the reply and its draft, with Send / Skip (the Telegram link opens this)
  POST /api/replies/<id>/send      admin: send the (edited) draft
  POST /api/replies/<id>/skip      admin: drop the draft

The hook does not trust its own payload: it only names a mailbox, and the watcher reads that mailbox itself.
Env: COMPOSIO_WEBHOOK_SECRET. Without it the hook answers 404.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import HTMLResponse

from automation import reply_watcher, sales_send

router = APIRouter()
MAX_AGE = 300
MAX_BODY = 1_000_000


def verify(body: bytes, headers, secret: str, now: float | None = None) -> bool:
    """HMAC-SHA256 over `{webhook-id}.{webhook-timestamp}.{raw body}`, base64, in `webhook-signature: v1,<sig>`."""
    msg_id, stamp = headers.get("webhook-id", ""), headers.get("webhook-timestamp", "")
    if not (secret and msg_id and stamp.isdigit()):
        return False
    if abs((time.time() if now is None else now) - int(stamp)) > MAX_AGE:
        return False
    want = base64.b64encode(hmac.new(secret.encode(), f"{msg_id}.{stamp}.".encode() + body, hashlib.sha256).digest())
    given = [part.partition(",")[2] for part in headers.get("webhook-signature", "").split()]
    return any(hmac.compare_digest(want, g.encode()) for g in given)


@router.post("/hooks/composio")
async def composio_hook(request: Request, background: BackgroundTasks) -> Response:
    secret = os.getenv("COMPOSIO_WEBHOOK_SECRET", "").strip()
    if not secret:
        return Response(status_code=404)
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        return Response(status_code=413)
    body = await request.body()
    if not verify(body, request.headers, secret):
        return Response(status_code=401)
    try:
        account = (json.loads(body).get("metadata") or {}).get("connected_account_id")
    except (ValueError, AttributeError):
        return Response(status_code=400)
    if account:
        background.add_task(reply_watcher.sweep_account, str(account))
    return Response(status_code=204)      # Composio wants an answer within 3 seconds


_STATUS = {"send_off": 503, "day_cap": 429, "too_soon": 429, "do_not_contact": 409, "not_waiting": 409,
           "provider": 502, "unknown": 502}


@router.post("/api/replies/{lead_id}/send")
def reply_send(lead_id: int, payload: dict):
    try:
        return reply_watcher.send(lead_id, str(payload.get("subject") or ""), str(payload.get("body") or ""))
    except sales_send.SendError as err:
        raise HTTPException(_STATUS.get(err.code, 422), {"error": err.code, **err.extra})


@router.post("/api/replies/{lead_id}/skip")
def reply_skip(lead_id: int):
    if not reply_watcher.skip(lead_id):
        raise HTTPException(409, {"error": "not_waiting"})
    return {"ok": True}


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Reply from {who}</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:640px;margin:0 auto;padding:20px;color:#1b1b1b;background:#fff}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#f4f4f2;padding:12px;border-radius:8px}}
input,textarea{{width:100%;box-sizing:border-box;font:inherit;padding:10px;border:1px solid #aaa;border-radius:8px}}
label{{display:block;margin:14px 0 4px;font-weight:600}}button{{font:inherit;padding:12px 20px;border-radius:8px;
border:1px solid #1b1b1b;background:#fff;margin:16px 8px 0 0}}#send{{background:#1b1b1b;color:#fff}}
.warn{{background:#fff3cd;padding:10px;border-radius:8px}}</style>
<h1>{who}</h1><p>{summary}</p><pre>{reply}</pre>
<p><a href="{gmail}">Open in Gmail</a> (inbox {inbox})</p>{warning}{form}<p id="out" role="status">{state}</p></html>"""

_FORM = """<label>To</label><div>{to}</div>{subject}
<label for="body">Email</label><textarea id="body" rows="16">{body}</textarea>
<button id="send">Send</button><button id="skip">Skip</button>
<script>
const out = document.getElementById("out"), buttons = document.querySelectorAll("button");
const SAY = {{send_off: "Sending is switched off.", day_cap: "The daily limit is reached.",
  too_soon: "Too soon after the last email. Wait a moment.", do_not_contact: "This person said no before.",
  not_waiting: "This draft was already handled.", secret: "Remove the gate or door code first.",
  empty: "The email or subject is empty.", provider: "Gmail refused it. Nothing was sent."}};
async function go(what, data) {{
  buttons.forEach(b => b.disabled = true); out.textContent = "Working...";
  try {{
    const r = await fetch("/api/replies/{id}/" + what, {{method: "POST",
      headers: {{"Content-Type": "application/json"}}, body: JSON.stringify(data)}});
    if (r.ok) {{ out.textContent = what === "send" ? "Sent." : "Skipped."; return; }}
    const d = (await r.json()).detail || {{}};
    out.textContent = SAY[d.error] || d.detail || "It did not work.";
    if (d.error === "unknown") return;
  }} catch (e) {{ out.textContent = "No answer. Reload this page to see if it was sent."; return; }}
  buttons.forEach(b => b.disabled = false);
}}
document.getElementById("send").onclick = () => go("send", {{
  subject: (document.getElementById("subject") || {{}}).value || "", body: document.getElementById("body").value}});
document.getElementById("skip").onclick = () => go("skip", {{}});
</script>"""


@router.get("/admin/replies/{lead_id}", response_class=HTMLResponse)
def reply_page(lead_id: int):
    lead = reply_watcher.get(lead_id)
    if not lead or lead["status"] == "ignored":
        raise HTTPException(404, "no such reply")
    e = lambda key: html.escape(str(lead.get(key) or ""))  # noqa: E731
    form = ""
    if lead["status"] == "drafted":
        subject = ("" if lead["in_thread"] else
                   f'<label for="subject">Subject</label><input id="subject" value="{e("draft_subject")}">')
        form = _FORM.format(id=int(lead_id), to=e("draft_to"), subject=subject, body=e("draft_body"))
    state = {"sent": f"Sent to {e('draft_to')}.", "skipped": "Skipped.",
             "sending": "A send started and did not report back. Look in Sent before you write again.",
             "unknown": "Gmail gave no answer. Look in Sent before you write again."}.get(lead["status"], "")
    return HTMLResponse(_PAGE.format(
        who=e("from_name") or e("from_email"), summary=e("summary"), reply=e("reply_text"), inbox=e("inbox"),
        gmail=f"https://mail.google.com/mail/?authuser={e('inbox')}#all/{e('message_id')}",
        warning=f'<p class="warn">{e("warning")}</p>' if lead["warning"] else "", form=form, state=state),
        headers={"Cache-Control": "no-store"})
