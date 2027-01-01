"""Meta (Facebook / Instagram) Lead Ads -> an inquiry + a CRM person. No middleman (no Zapier, no Sheet).

Three ways in, one way through:
  webhook  POST /meta/leads  (automation/web/meta_leads_routes.py) -> `fetch_async(leadgen_id)`
  backstop `poll_once()` every META_LEADS_POLL_SEC in a daemon thread (`start()`)
  inbox    `poll_inbox_once()` in the same thread: Meta also drops the form answers into the Page's Messenger
           ("Hello! I filled out your form ..."). Reading that needs only the Page token we already have, not
           `leads_retrieval`. New messages only (INBOX_LOOKBACK_HOURS): an old lead is never texted late.
All end in `ingest(lead)`, which is idempotent on the Meta lead id (or the Messenger message id).

Read-only against Meta: GET calls with the Page token only. Nothing is ever written to Meta.
Dark-ship gate: without META_PAGE_TOKEN nothing here runs (`enabled()`).

Lead text is typed by a stranger: it is data. It is stored and shown, never acted on.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

log = logging.getLogger(__name__)

GRAPH = "https://graph.facebook.com/v21.0"
TAG = "[FB LEAD FORM]"
ACCOUNT_ID = "fb_lead"
LEAD_FIELDS = "id,created_time,field_data,form_id,ad_id,ad_name,campaign_id,campaign_name,platform,is_organic"
MAX_FORMS = 25          # forms read per poll
MAX_PAGES = 3           # pages of leads per form per poll (100 leads a page)
MESSAGE_CHARS = 1800
ANSWER_CHARS = 300
INBOX_LOOKBACK_HOURS = 6
INBOX_THREADS = 25      # newest Page conversations read per poll

# The network calls run here, never on the event loop and never on the threadpool the DB hops use.
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="meta-leads")
_ingest_lock = threading.Lock()
_cursor: dict[str, int] = {}          # form id -> newest created_time (unix) already read
_forms: dict[str, dict] = {}            # form id -> {name, questions}
_last_perm_log = 0.0
_thread: threading.Thread | None = None


class GraphError(Exception):
    def __init__(self, status: int, code: int | None, message: str):
        super().__init__(f"Graph {status} (code {code}): {message}")
        self.status, self.code, self.message = status, code, message

    @property
    def permission(self) -> bool:
        return self.status in (401, 403) or (self.status == 400 and self.code in (10, 100, 190, 200, 230))


# ───────────────────────────── config ─────────────────────────────

def page_token() -> str:
    return (os.getenv("META_PAGE_TOKEN") or "").strip()


def app_secret() -> str:
    return (os.getenv("META_APP_SECRET") or "").strip()


def verify_token() -> str:
    return (os.getenv("META_LEADS_VERIFY_TOKEN") or "").strip()


def enabled() -> bool:
    return bool(page_token())


def poll_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("META_LEADS_POLL_SEC", "300")))
    except ValueError:
        return 300.0


def lookback_seconds() -> int:
    try:
        return max(600, int(float(os.getenv("META_LEADS_LOOKBACK_HOURS", str(INBOX_LOOKBACK_HOURS))) * 3600))
    except ValueError:
        return INBOX_LOOKBACK_HOURS * 3600        # same as the inbox: every stored lead is texted, so never an old one


# ───────────────────────────── pure parsing ─────────────────────────────

_NAME_KEYS = {"full_name", "name", "fullname"}
_FIRST_KEYS = {"first_name", "firstname"}
_LAST_KEYS = {"last_name", "lastname"}
_PHONE_KEYS = {"phone_number", "phone", "work_phone_number", "mobile", "mobile_phone"}
_EMAIL_KEYS = {"email", "work_email", "email_address"}
_ZIP_KEYS = {"zip", "zip_code", "post_code", "postal_code", "postcode", "zipcode"}
_CITY_KEYS = {"city"}
_STATE_KEYS = {"state", "province", "region"}
_QTY_HINT = re.compile(r"chair|quantit|how_many|how many|qty|number", re.I)
_NOT_QTY = re.compile(r"\bwhen|free[_ ]to", re.I)      # "When are you free to see the chairs?": "2pm" is not a count
_FORM_MSG = re.compile(r"^\s*hello!? i filled out your form\b", re.I)
_LEAD_ID = re.compile(r"\d+|fbmsg[0-9a-f]{16}")


def phone10(value: str | None) -> str | None:
    """Any US phone spelling -> 10 digits. Anything else -> None."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def zip5(value: str | None) -> str | None:
    m = re.match(r"^\s*(\d{5})(?:-\d{4})?\s*$", value or "")
    return m.group(1) if m else None


def _quantity(value: str | None) -> int | None:
    """'200', '200 chairs', '150-200' (the first number), '1,000'. No number -> None."""
    m = re.search(r"\d[\d,]*", value or "")
    if not m:
        return None
    n = int(m.group(0).replace(",", ""))
    return n if 0 < n < 1_000_000 else None


def _label(key: str) -> str:
    return re.sub(r"[_\s]+", " ", key).strip().capitalize()


def parse_lead(lead: dict, form_name: str | None = None, questions: list[dict] | None = None) -> dict:
    """A Graph lead object -> our lead shape. Pure. Unknown questions are kept as 'Question: answer' lines.

    `questions` = the form's own list. An answer to a choice question arrives as an option KEY, and Meta keeps the
    old key when the option text is edited ('within_a_week_' was shown as '1 month+'), so the label is looked up."""
    asked = {str(q.get("key") or ""): q for q in questions or []}
    known: dict[str, str] = {}
    extra: list[str] = []
    quantity = None
    for item in lead.get("field_data") or []:
        key = str(item.get("name") or "").strip()
        values = [str(v).strip() for v in (item.get("values") or []) if str(v).strip()]
        if not key or not values:
            continue
        question = asked.get(key) or {}
        shown = {str(o.get("key")): str(o.get("value")) for o in question.get("options") or [] if o.get("value")}
        value, low = ", ".join(shown.get(v, v) for v in values)[:ANSWER_CHARS], key.lower()
        if low in _NAME_KEYS:
            known["name"] = value
        elif low in _FIRST_KEYS:
            known["first"] = value
        elif low in _LAST_KEYS:
            known["last"] = value
        elif low in _PHONE_KEYS:
            known.setdefault("phone", value)
        elif low in _EMAIL_KEYS:
            known.setdefault("email", value)
        elif low in _ZIP_KEYS:
            known["zip"] = value
        elif low in _CITY_KEYS:
            known["city"] = value
        elif low in _STATE_KEYS:
            known["state"] = value
        else:
            if quantity is None and _QTY_HINT.search(key) and not _NOT_QTY.search(key):
                quantity = _quantity(value)
            extra.append(f"{question.get('label') or _label(key)}: {value}")
    name = known.get("name") or " ".join(x for x in (known.get("first"), known.get("last")) if x)
    email = (known.get("email") or "").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        email = ""
    platform = str(lead.get("platform") or "").lower()
    return {
        "leadgen_id": str(lead.get("id") or "").strip(),
        "created_time": lead.get("created_time"),
        "name": name.strip()[:120],
        "phone": phone10(known.get("phone")),
        "phone_raw": known.get("phone"),
        "email": email or None,
        "zip_code": zip5(known.get("zip")),
        "city": known.get("city"),
        "state": known.get("state"),
        "quantity": quantity,
        "answers": extra,
        "form_id": str(lead.get("form_id") or "") or None,
        "form_name": (form_name or "").strip() or None,
        "ad_id": str(lead.get("ad_id") or "") or None,
        "ad_name": lead.get("ad_name"),
        "campaign_name": lead.get("campaign_name"),
        "platform": {"fb": "Facebook", "ig": "Instagram"}.get(platform, platform or None),
        "organic": bool(lead.get("is_organic")),
    }


def parse_form_message(message: dict) -> dict | None:
    """A Messenger message that carries the form answers -> our lead shape. Any other message -> None. Pure."""
    text = str(message.get("message") or "")
    if not _FORM_MSG.match(text) or not message.get("id"):
        return None
    fields = []
    for line in text.splitlines()[1:]:
        label, sep, value = line.partition(": ")
        if not sep or not value.strip():
            continue
        slug = re.sub(r"\s+", "_", label.strip().lower())
        known = slug in (_NAME_KEYS | _FIRST_KEYS | _LAST_KEYS | _PHONE_KEYS | _EMAIL_KEYS | _ZIP_KEYS
                         | _CITY_KEYS | _STATE_KEYS)
        fields.append({"name": slug if known else label.strip(), "values": [value.strip()]})
    digest = hashlib.sha256(str(message["id"]).encode()).hexdigest()[:16]
    return parse_lead({"id": f"fbmsg{digest}", "created_time": message.get("created_time"), "platform": "fb",
                       "field_data": fields}, "Messenger form")


def marker(leadgen_id: str) -> str:
    return f"leadgen:{leadgen_id}"


def message_of(lead: dict) -> str:
    """The inquiry message. Line 1 = the tag + form name (the no-ZIP exemption reads the tag), last line = the id."""
    lines = [f"{TAG} {lead.get('form_name') or 'lead form'}".strip()]
    place = ", ".join(x for x in (lead.get("city"), lead.get("state")) if x)
    if place:
        lines.append(f"Place: {place}")
    if lead.get("phone_raw") and not lead.get("phone"):
        lines.append(f"Phone as typed: {lead['phone_raw']}")
    lines += lead.get("answers") or []
    src = " · ".join(str(x) for x in (lead.get("platform"), lead.get("campaign_name"), lead.get("ad_name")) if x)
    if src:
        lines.append(f"Ad: {src}")
    body = "\n".join(lines)[:MESSAGE_CHARS]
    return f"{body}\n{marker(lead['leadgen_id'])}"


def signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    """`X-Hub-Signature-256: sha256=<hex hmac of the raw body>`. Constant-time compare."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:].strip().lower())


def leadgen_ids(payload: dict) -> list[tuple[str, str | None]]:
    """A webhook body -> [(leadgen_id, form_id)]. Anything that is not a Page `leadgen` change is ignored."""
    out: list[tuple[str, str | None]] = []
    if not isinstance(payload, dict) or payload.get("object") != "page":
        return out
    for entry in payload.get("entry") or []:
        for change in (entry or {}).get("changes") or []:
            value = (change or {}).get("value") or {}
            lead_id = str(value.get("leadgen_id") or "").strip()
            if (change or {}).get("field") == "leadgen" and lead_id.isdigit():
                out.append((lead_id, str(value.get("form_id") or "") or None))
    return out[:50]


# ───────────────────────────── Graph reader (GET only) ─────────────────────────────

def _get(path: str, **params) -> dict:
    params["access_token"] = page_token()
    url = f"{GRAPH}/{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            err = (json.load(e) or {}).get("error") or {}
        except Exception:  # noqa: BLE001
            err = {}
        raise GraphError(e.code, err.get("code"), str(err.get("message") or "")[:200]) from None


def fetch_lead(leadgen_id: str) -> dict:
    return _get(leadgen_id, fields=LEAD_FIELDS)


def form_info(form_id: str | None) -> dict:
    """{name, questions} of a form, read once per process. {} when Meta refuses."""
    if not form_id:
        return {}
    if form_id not in _forms:
        try:
            _forms[form_id] = _get(form_id, fields="name,questions")
        except GraphError:
            return {}
    return _forms[form_id]


def list_forms() -> list[dict]:
    data = _get("me/leadgen_forms", fields="id,name,status,questions", limit=MAX_FORMS).get("data") or []
    for f in data:
        _forms[str(f.get("id"))] = f
    return data


def leads_since(form_id: str, since_unix: int) -> list[dict]:
    """Leads of one form newer than `since_unix`, oldest pages bounded by MAX_PAGES."""
    flt = json.dumps([{"field": "time_created", "operator": "GREATER_THAN", "value": int(since_unix)}])
    out, after = [], None
    for _ in range(MAX_PAGES):
        params = {"fields": LEAD_FIELDS, "filtering": flt, "limit": 100}
        if after:
            params["after"] = after
        page = _get(f"{form_id}/leads", **params)
        out += page.get("data") or []
        after = ((page.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not (page.get("paging") or {}).get("next"):
            break
    return out


def _unix(created_time) -> int:
    try:
        return int(datetime.strptime(str(created_time), "%Y-%m-%dT%H:%M:%S%z").timestamp())
    except (TypeError, ValueError):
        return 0


# ───────────────────────────── intake ─────────────────────────────

def _already(leadgen_id: str) -> bool:
    from . import db
    return db.fetch_one("SELECT 1 AS x FROM inquiries WHERE message LIKE %s LIMIT 1",
                        (f"%{marker(leadgen_id)}",)) is not None


def _other_way_in(lead_id: str, phone: str | None) -> bool:
    """The same person's form already came in by the other way (Graph lead vs Messenger copy) in the last 3 days."""
    if not phone:
        return False
    from . import db
    op = "NOT LIKE" if lead_id.startswith("fbmsg") else "LIKE"
    return db.fetch_one(
        f"SELECT 1 AS x FROM inquiries WHERE message LIKE %s AND message {op} %s "
        "AND created_at > now() - interval '72 hours' "
        "AND right(regexp_replace(COALESCE(phone, ''), '\\D', '', 'g'), 10) = %s LIMIT 1",
        (f"{TAG}%", "%leadgen:fbmsg%", phone)) is not None


def _alert(row: dict, lead: dict) -> None:
    from . import telegram_alerts
    contact = " / ".join(x for x in (row.get("email"), row.get("phone")) if x)
    bits = [f"🟢 NEW LEAD · Facebook lead form #{row['id']}", f"{row.get('name') or '—'} — {contact}"]
    meta = " · ".join(str(x) for x in (
        lead.get("form_name"), f"ZIP {row['zip_code']}" if row.get("zip_code") else None,
        f"qty {row['quantity_interested']}" if row.get("quantity_interested") else None) if x)
    if meta:
        bits.append(meta)
    bits.append("→ black-whole.com/admin (Sales)")
    telegram_alerts.send_message_sync("\n".join(bits), topic="leads")


def _to_crm(row: dict, lead: dict) -> None:
    """The operator's lead list (`lead_crm`: Notion today, any CRM later). Off until LEAD_CRM_SINKS is set."""
    from . import lead_crm
    lead_crm.push({"id": str(row["id"]), "kind": "buy", "name": lead.get("name"), "phone": lead.get("phone"),
                   "email": lead.get("email"), "zip_code": lead.get("zip_code"),
                   "quantity_interested": lead.get("quantity"), "message": message_of(lead)}, "new")


def ingest(lead: dict) -> dict:
    """One parsed lead -> ONE inquiry, ONE CRM person, ONE Telegram alert. A repeat of the same Meta id is a no-op."""
    from . import customer_notes, inventory
    lead_id = lead.get("leadgen_id") or ""
    if not _LEAD_ID.fullmatch(lead_id):
        return {"stored": False, "reason": "no_id"}
    if not (lead.get("phone") or lead.get("email")):
        log.warning("meta lead %s has no usable phone or email; not stored", lead_id)
        return {"stored": False, "reason": "no_contact"}
    with _ingest_lock:                                   # webhook + poll may carry the same lead at once
        if _already(lead_id) or _other_way_in(lead_id, lead.get("phone")):
            return {"stored": False, "reason": "duplicate"}
        row = inventory.create_inquiry(
            kind="buy", name=lead.get("name") or "Facebook lead", email=lead.get("email"),
            phone=lead.get("phone"), message=message_of(lead), quantity_interested=lead.get("quantity"),
            zip_code=lead.get("zip_code"))
    for step in (lambda: customer_notes.add_note(
                     phone=lead.get("phone"), email=lead.get("email"), name=lead.get("name"),
                     text=f"Facebook lead form \"{lead.get('form_name') or 'lead form'}\", inquiry #{row['id']}"
                          + (f", {lead['quantity']} chairs" if lead.get("quantity") else ""),
                     label="fb lead", account_id=ACCOUNT_ID),
                 lambda: _alert(row, lead),
                 lambda: _to_crm(row, lead)):
        try:                                             # bookkeeping never loses the stored lead
            step()
        except Exception:  # noqa: BLE001
            log.warning("meta lead %s: a follow-up step failed", lead_id, exc_info=True)
    try:
        from .web import readcache
        readcache.invalidate_all()
    except Exception:  # noqa: BLE001
        pass
    return {"stored": True, "inquiry_id": row["id"]}


def fetch_and_ingest(leadgen_id: str, form_id: str | None = None) -> dict:
    try:
        raw = fetch_lead(leadgen_id)
        form = form_info(form_id or str(raw.get("form_id") or "") or None)
        return ingest(parse_lead(raw, form.get("name"), form.get("questions")))
    except GraphError as e:
        _log_graph(e, f"lead {leadgen_id}")
        return {"stored": False, "reason": "graph"}
    except Exception:  # noqa: BLE001
        log.exception("meta lead %s failed", leadgen_id)
        return {"stored": False, "reason": "error"}


def fetch_async(leadgen_id: str, form_id: str | None = None):
    """Hand one webhook lead to the worker pool; the request answers at once."""
    return _POOL.submit(fetch_and_ingest, leadgen_id, form_id)


def _log_graph(e: GraphError, what: str) -> None:
    """A permission problem is one clear line an hour, not one a poll."""
    global _last_perm_log
    if e.permission:
        if time.monotonic() - _last_perm_log >= 3600 or _last_perm_log == 0.0:
            _last_perm_log = time.monotonic()
            log.warning("meta leads: Meta refused %s (%s). The Page token needs leads_retrieval and "
                        "pages_manage_ads. See docs/meta_lead_forms_runbook.md", what, e)
        return
    log.warning("meta leads: %s failed: %s", what, e)


# ───────────────────────────── poll backstop ─────────────────────────────

def poll_once(now: float | None = None) -> dict:
    """Read every form's leads newer than the last one seen. Returns counts; never raises."""
    now = time.time() if now is None else now
    out = {"forms": 0, "seen": 0, "stored": 0, "error": None}
    try:
        forms = list_forms()
    except GraphError as e:
        _log_graph(e, "the lead form list")
        out["error"] = "permission" if e.permission else "graph"
        return out
    except Exception:  # noqa: BLE001
        log.exception("meta leads: form list failed")
        out["error"] = "error"
        return out
    for form in forms[:MAX_FORMS]:
        form_id = str(form.get("id") or "")
        if not form_id:
            continue
        out["forms"] += 1
        since = _cursor.get(form_id, int(now) - lookback_seconds())
        try:
            leads = leads_since(form_id, since)
        except GraphError as e:
            _log_graph(e, f"form {form_id}")
            out["error"] = "permission" if e.permission else "graph"
            continue
        except Exception:  # noqa: BLE001
            log.exception("meta leads: form %s failed", form_id)
            continue
        newest = since
        for raw in leads:
            out["seen"] += 1
            try:
                if ingest(parse_lead(raw, str(form.get("name") or ""), form.get("questions"))).get("stored"):
                    out["stored"] += 1
            except Exception:  # noqa: BLE001
                log.exception("meta leads: ingest failed for a lead of form %s", form_id)
                continue                                  # the cursor stays behind this lead
            newest = max(newest, _unix(raw.get("created_time")))
        _cursor[form_id] = newest
    return out


def inbox_leads(since_unix: int) -> list[dict]:
    """Form answers in the Page's newest Messenger threads, sent by the buyer after `since_unix`, oldest first."""
    page_id = str(_get("me", fields="id").get("id") or "")
    data = _get("me/conversations", limit=INBOX_THREADS,
                fields="id,updated_time,messages.limit(25){id,created_time,from,message}").get("data") or []
    found = []
    for convo in data:
        for m in (convo.get("messages") or {}).get("data") or []:
            sender = str((m.get("from") or {}).get("id") or "")
            if not sender or sender == page_id or _unix(m.get("created_time")) <= since_unix:
                continue
            parsed = parse_form_message(m)
            if parsed:
                found.append(parsed)
    return sorted(found, key=lambda x: _unix(x["created_time"]))


def poll_inbox_once(now: float | None = None) -> dict:
    """Store the new form leads found in Messenger. Never raises."""
    now = time.time() if now is None else now
    out = {"seen": 0, "stored": 0, "error": None}
    try:
        leads = inbox_leads(int(now) - INBOX_LOOKBACK_HOURS * 3600)
    except GraphError as e:
        log.warning("meta leads: the Page inbox could not be read: %s", e)
        out["error"] = "permission" if e.permission else "graph"
        return out
    except Exception:  # noqa: BLE001
        log.exception("meta leads: inbox read failed")
        out["error"] = "error"
        return out
    for lead in leads:
        out["seen"] += 1
        try:
            out["stored"] += bool(ingest(lead).get("stored"))
        except Exception:  # noqa: BLE001 - read again on the next poll
            log.exception("meta leads: ingest failed for an inbox lead")
    return out


def _loop() -> None:
    while True:
        for poll in (poll_once, poll_inbox_once):
            try:
                poll()
            except Exception:  # noqa: BLE001
                log.exception("meta leads: poll crashed")
        time.sleep(poll_seconds() or 300)


def start() -> bool:
    """Start the poll thread once. False when the gate is closed or the poll is switched off (0 seconds)."""
    global _thread
    if not enabled() or poll_seconds() <= 0:
        return False
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name="meta-leads-poll", daemon=True)
        _thread.start()
    return True
