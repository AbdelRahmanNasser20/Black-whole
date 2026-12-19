"""Reply from the page: the operator sends ONE text (Quo) or ONE email to a customer from Sales › Customers.

Nothing here sends on its own. A send happens only when the operator presses Send and confirms, and only when
the gate is open: `SALES_SEND_ENABLED=1` plus the provider key (`QUO_API_KEY` for a text, `RESEND_API_KEY` for
an email). With the gate shut the composer is "draft only" (copy the text, or open the phone's own app) and
`send()` raises `SendOff`.

Rules, all on the server:
  - The destination comes from the CRM row of the person, never from the browser.
  - `SALES_MAX_SENDS_PER_DAY` (40) in any 24 hours and `SALES_MIN_SECONDS_BETWEEN_SENDS` (20) between two sends,
    counted from the stored outgoing rows, so a restart does not reset them. Texts typed in the Quo app count too.
  - No send to a person who answered STOP, or who is marked fraud / do not contact.
  - No send of a text that carries a gate, entry, dock or door code.
  - The `messages` row is written AFTER the provider accepted the message. A text is stored as `quo:<Quo id>`,
    the id the Quo sync (facebook_scraper_Claude/scripts/quo_sync.py) uses, so the sync never stores it twice.

Quick inserts read `inventory` through named columns only. The street address is `inventory.pickup_address`
(operator-entered), only for a lot we hold, and never `storage_note`.

Quo: `POST https://api.quo.com/v1/messages {content, from, to: [E.164]}` -> 202 `{data: {id, createdAt}}`,
key in the `Authorization` header. Shape read from Quo's public API reference (the v1 route, marked
deprecated there; the newer one is the same path with header `Quo-Api-Version: 2026-03-30`).
NOT yet proven with a real send.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone

from . import config, customer_notes, db
from .customers_store import phone10, to_text

log = logging.getLogger(__name__)

QUO_API = "https://api.quo.com/v1"
TEXT_MAX = 1600          # Quo's own limit for one message
EMAIL_MAX = 5000
SUBJECT_MAX = 150
RECENT = 3
HELD_STATUSES = ("owned", "won_pickup")   # a lot we hold: its street address may go to a buyer
CHANNELS = ("text", "email")

# A code that opens something. A unit or suite number is part of an address and may go out.
_SECRET = re.compile(
    r"(?i)\b(gate|entry|access|door|dock|keypad|lock\s?box|combo|combination|passcode|pin)\b[^.\n]{0,24}\d{2,}"
    r"|\bcode\b[^.\n]{0,12}\d{3,}|\d{3,}[^.\n]{0,12}\bcode\b")
_STOP = re.compile(r"(?i)^\W*(stop|stopall|stop all|unsubscribe|cancel|end|quit|opt[\s-]?out|remove me)\b")
_NO_CONTACT = re.compile(r"(?i)\b(fraud|scam|do[\s_-]?not[\s_-]?(contact|chase|call|text)|dnc)\b")
_DIGITS10 = r"right(regexp_replace(COALESCE(phone, ''), '\D', '', 'g'), 10)"

_ROWS_SQL = f"""
SELECT thread_url, platform, account_id, buyer_name, phone, email, notes, tags::text AS tags,
       red_flags::text AS red_flags, last_msg_at
FROM contacts
WHERE {_DIGITS10} = ANY(%s) OR lower(COALESCE(email, '')) = ANY(%s) OR thread_url = ANY(%s)
"""
_RECENT_SQL = """
SELECT thread_url, ts, sender, left(body, 600) AS body FROM messages
WHERE thread_url = ANY(%s) ORDER BY ts DESC, id DESC LIMIT %s
"""
# Our own sends: a text that went through Quo, or an email from this page.
_OURS = "sender = 'seller' AND (message_id LIKE 'quo:%%' OR message_id LIKE 'site-email:%%')"
_SENT_SQL = f"""
SELECT count(*) FILTER (WHERE ts > now() - interval '24 hours') AS day, max(ts) AS last
FROM messages WHERE {_OURS} AND ts > now() - interval '2 days'
"""
_ENSURE_SMS_SQL = """
INSERT INTO contacts (thread_url, platform, account_id, buyer_name, phone, first_seen_at, last_msg_at)
VALUES (%s, 'sms', 'quo', %s, %s, %s, %s) ON CONFLICT (thread_url) DO NOTHING
"""
_INSERT_SQL = """
INSERT INTO messages (thread_url, ts, sender, body, message_id) VALUES (%s, %s, 'seller', %s, %s)
ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING
"""
_BUMP_SQL = """
UPDATE contacts SET last_msg_at = GREATEST(COALESCE(last_msg_at, %s), %s),
       last_outreach_at = GREATEST(COALESCE(last_outreach_at, %s), %s), outreach_channel = %s, updated_at = now()
WHERE thread_url = %s
"""
# Named columns only. `to_jsonb(i) ->> 'x'` reads a column that an older database may not have yet
# (pickup_address = migration 038) as NULL instead of failing. The storage note is never selected.
_LOTS_SQL = """
SELECT lot_id, title, city, state, status, price_per_chair, fake_sold_out,
       to_jsonb(i) ->> 'pickup_address' AS pickup_address, to_jsonb(i) ->> 'fulfillment' AS fulfillment
FROM inventory i WHERE lot_id = ANY(%s)
"""


class SendError(Exception):
    """A refused or failed send. `code` is what the browser branches on."""

    def __init__(self, code: str, **extra):
        super().__init__(code)
        self.code = code
        self.extra = extra


class SendOff(SendError):
    def __init__(self, channel: str = ""):
        super().__init__("send_off", channel=channel)


# ───────────────────────────── settings ─────────────────────────────

def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def max_per_day() -> int:
    return _int_env("SALES_MAX_SENDS_PER_DAY", 40)


def min_gap_seconds() -> int:
    return _int_env("SALES_MIN_SECONDS_BETWEEN_SENDS", 20)


def enabled() -> bool:
    return os.getenv("SALES_SEND_ENABLED", "").strip() == "1"


def _quo_key() -> str:
    return os.getenv("QUO_API_KEY", "").strip()


def _resend_key() -> str:
    return (os.getenv("RESEND_API_KEY", "") or getattr(config, "RESEND_API_KEY", "") or "").strip()


def from_number() -> str:
    """Our Quo number in E.164. Default = the public contact phone."""
    digits = phone10(os.getenv("QUO_FROM_NUMBER", "") or getattr(config, "PUBLIC_CONTACT_PHONE", ""))
    return f"+1{digits}" if digits else ""


def from_email() -> str:
    return (os.getenv("SALES_EMAIL_FROM", "") or getattr(config, "PUBLIC_CONTACT_EMAIL", "") or "").strip()


def can_send(channel: str) -> bool:
    if not enabled():
        return False
    if channel == "text":
        return bool(_quo_key() and from_number())
    if channel == "email":
        return bool(_resend_key() and from_email())
    return False


# ───────────────────────────── pure helpers ─────────────────────────────

def has_secret(text: str | None) -> bool:
    return bool(_SECRET.search(text or ""))


def opted_out(recent: list[dict], thread_url: str) -> bool:
    """True when the newest message FROM the buyer on this thread is a STOP."""
    for m in recent:                                   # newest first
        if m.get("thread_url") == thread_url and m.get("sender") == "buyer":
            return bool(_STOP.match(to_text(m.get("body")) or ""))
    return False


def no_contact(rows: list[dict]) -> bool:
    return any(_NO_CONTACT.search(" ".join(str(r.get(k) or "") for k in ("tags", "red_flags", "notes")))
               for r in rows)


def clean_body(body: str | None, limit: int) -> str:
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise SendError("empty")
    if len(text) > limit:
        raise SendError("too_long", limit=limit)
    if has_secret(text):
        raise SendError("secret")
    return text


def wait_seconds(last: datetime | None, now: datetime, gap: int) -> int:
    if not last or gap <= 0:
        return 0
    return max(0, int(gap - (now - last).total_seconds() + 0.999))


def lot_inserts(lots: list[dict]) -> list[dict]:
    """The quick inserts: lot name, price, city, and the street address of a lot we hold. An allow-list."""
    out = []
    for lot in lots:
        name = " ".join(str(lot.get("title") or "").replace("_", " ").split())[:80]
        if not name:
            continue
        place = ", ".join(p for p in ((lot.get("city") or "").strip(), (lot.get("state") or "").strip()) if p)
        out.append({"label": "Lot name", "text": name})
        price = lot.get("price_per_chair")
        if price:
            out.append({"label": "Price per chair", "text": f"${float(price):,.2f}".replace(".00", "") + " per chair"})
        if place:
            out.append({"label": "Lot city", "text": place})
        address = " ".join(str(lot.get("pickup_address") or "").split())
        held = lot.get("status") in HELD_STATUSES and (lot.get("fulfillment") or "") != "dropship"
        if address and held and not has_secret(address) and "#" not in address:
            out.append({"label": "Pickup address", "text": address})
    seen, unique = set(), []
    for it in out:
        if (it["label"], it["text"]) not in seen:
            seen.add((it["label"], it["text"]))
            unique.append(it)
    return unique[:12]


def draft_hook(person: dict, recent: list[dict]) -> str | None:
    """Where a suggested reply will plug in later (the CRM's drafter + `bot_drafter.redact`). No model here:
    it answers None, and the composer opens empty."""
    return None


# ───────────────────────────── DB ─────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rows(key: str) -> list[dict]:
    """Every contact row behind a person key: 10 digits, else an email, else the thread itself."""
    key = (key or "").strip()
    if re.fullmatch(r"\d{10}", key):
        return db.fetch_all(_ROWS_SQL, ([key], [], [f"sms:+1{key}"]))
    email = customer_notes.clean_email(key)
    if email:
        return db.fetch_all(_ROWS_SQL, ([], [email], [f"mailto:{email}"]))
    return db.fetch_all(_ROWS_SQL, ([], [], [key])) if key else []


def _recent(thread_urls: list[str], limit: int = 40) -> list[dict]:
    return db.fetch_all(_RECENT_SQL, (thread_urls, limit)) if thread_urls else []


def _sent() -> dict:
    return db.fetch_one(_SENT_SQL) or {"day": 0, "last": None}


def _lots(lot_ids: list[str]) -> list[dict]:
    return db.fetch_all(_LOTS_SQL, (lot_ids,)) if lot_ids else []


def _person_lot_ids(key: str) -> list[str]:
    """The lots this person is tied to (the lot filter's own answer). A failed read = no inserts."""
    try:
        from . import customers_store
        people, _ = customers_store._people(customers_store._rows())
        found = next((p for p in people if p["key"] == key), None)
        return [c["key"] for c in (found or {}).get("lots") or [] if c.get("key") not in (None, "none")]
    except Exception:  # noqa: BLE001 - the inserts are an extra
        log.warning("lot inserts failed", exc_info=True)
        return []


def _store(thread_url: str, ts, body: str, message_id: str, channel: str) -> int:
    with db.connect() as conn:
        n = conn.execute(_INSERT_SQL, (thread_url, ts, body, message_id)).rowcount
        conn.execute(_BUMP_SQL, (ts, ts, ts, ts, channel, thread_url))
    return n


def _ensure_sms(thread_url: str, name: str | None, phone: str, ts) -> None:
    db.execute(_ENSURE_SMS_SQL, (thread_url, name, phone, ts, ts))


# ───────────────────────────── providers ─────────────────────────────

def _send_text(to: str, body: str) -> dict:
    """One text through Quo. -> {"id", "ts"}. Raises SendError('provider')."""
    import requests
    try:
        r = requests.post(f"{QUO_API}/messages", timeout=20,
                          headers={"Authorization": _quo_key(), "Content-Type": "application/json"},
                          json={"content": body, "from": from_number(), "to": [to]})
    except requests.RequestException as err:
        raise SendError("provider", detail=f"Quo did not answer ({type(err).__name__})") from None
    if r.status_code not in (200, 201, 202):
        raise SendError("provider", detail=f"Quo said {r.status_code}", status=r.status_code)
    data = (r.json() or {}).get("data") or {}
    if not data.get("id"):
        raise SendError("provider", detail="Quo gave no message id")
    return {"id": data["id"], "ts": data.get("createdAt")}


def _send_email(to: str, subject: str, body: str) -> dict:
    """One plain email through the repo's Resend sender. -> {"id", "ts"}. Raises SendError('provider')."""
    import html

    from .alerts import email_sender as es
    from .alerts.resend_sender import ResendEmailSender
    sender = ResendEmailSender(api_key=_resend_key())
    page = "<div style=\"white-space:pre-wrap;font:15px/1.5 sans-serif\">" + html.escape(body) + "</div>"
    result = sender.send(es.EmailMessage(to=to, subject=subject, html=page, text=body,
                                         from_email=from_email(), reply_to=from_email()))
    if not result.ok or not result.provider_message_id:
        raise SendError("provider", detail=(result.error or "the email provider refused it")[:200])
    return {"id": result.provider_message_id, "ts": None}


# ───────────────────────────── API ─────────────────────────────

def _targets(rows: list[dict]) -> dict:
    """{'text': {'to', 'thread_url'}, 'email': {...}} from the person's own rows."""
    out: dict = {}
    ordered = sorted(rows, key=lambda r: str(r.get("last_msg_at") or ""), reverse=True)
    phone = next((p for p in (phone10(r.get("phone")) or (phone10(r["thread_url"][4:])
                                                          if r["thread_url"].startswith("sms:") else None)
                              for r in ordered) if p), None)
    if phone:
        out["text"] = {"to": f"+1{phone}", "thread_url": f"sms:+1{phone}"}
    for r in ordered:
        email = customer_notes.clean_email(r.get("email")) or (
            customer_notes.clean_email(r["thread_url"][7:]) if r["thread_url"].startswith("mailto:") else None)
        if email:
            own = next((x["thread_url"] for x in ordered if x["thread_url"] == f"mailto:{email}"), None)
            mail = next((x["thread_url"] for x in ordered if x.get("platform") == "email"
                         and customer_notes.clean_email(x.get("email")) == email), None)
            out["email"] = {"to": email, "thread_url": own or mail or r["thread_url"]}
            break
    return out


def _name(rows: list[dict]) -> str | None:
    return next((r["buyer_name"] for r in rows if (r.get("buyer_name") or "").strip()), None)


def _block(rows: list[dict], recent: list[dict], target: dict | None) -> str | None:
    if no_contact(rows):
        return "do_not_contact"
    if target and opted_out(recent, target["thread_url"]):
        return "opted_out"
    return None


def compose(key: str) -> dict:
    """What the composer shows for one person. Read-only. LookupError for an unknown person."""
    rows = _rows(key)
    if not rows:
        raise LookupError("no_person")
    targets = _targets(rows)
    recent = _recent([r["thread_url"] for r in rows])
    sent = _sent()
    cap, gap = max_per_day(), min_gap_seconds()
    channels = [{"key": ch, "to": targets[ch]["to"], "can_send": can_send(ch),
                 "blocked": _block(rows, recent, targets[ch])} for ch in CHANNELS if ch in targets]
    return {
        "key": key,
        "name": _name(rows),
        "channels": channels,
        "from_number": from_number(),
        "from_email": from_email(),
        "recent": [{"ts": m["ts"], "from": "us" if m["sender"] == "seller" else "them",
                    "body": to_text(m["body"])[:400]} for m in reversed(recent[:RECENT])],
        "inserts": lot_inserts(_lots(_person_lot_ids(key))),
        "limits": {"per_day": cap, "left": max(0, cap - int(sent.get("day") or 0)),
                   "wait_s": wait_seconds(sent.get("last"), _now(), gap), "gap_s": gap,
                   "text_max": TEXT_MAX, "email_max": EMAIL_MAX},
        "suggested": draft_hook({"key": key, "name": _name(rows)}, recent),
    }


def send(*, key: str | None, channel: str | None, body: str | None, subject: str | None = None) -> dict:
    """Send ONE message to the person and store it. Raises SendError / SendOff / LookupError."""
    if channel not in CHANNELS:
        raise SendError("bad_channel")
    if not can_send(channel):
        raise SendOff(channel)
    rows = _rows(key or "")
    if not rows:
        raise LookupError("no_person")
    target = _targets(rows).get(channel)
    if not target:
        raise SendError("no_destination")
    text = clean_body(body, TEXT_MAX if channel == "text" else EMAIL_MAX)
    topic = ""
    if channel == "email":
        topic = " ".join((subject or "").split())[:SUBJECT_MAX]
        if not topic:
            raise SendError("no_subject")
        if has_secret(topic):
            raise SendError("secret")
    recent = _recent([r["thread_url"] for r in rows])
    block = _block(rows, recent, target)
    if block:
        raise SendError(block)
    sent, now = _sent(), _now()
    if int(sent.get("day") or 0) >= max_per_day():
        raise SendError("day_cap", per_day=max_per_day())
    wait = wait_seconds(sent.get("last"), now, min_gap_seconds())
    if wait:
        raise SendError("too_soon", wait_s=wait)

    if channel == "text":
        got = _send_text(target["to"], text)
        message_id, stored = f"quo:{got['id']}", text
    else:
        got = _send_email(target["to"], topic, text)
        message_id, stored = f"site-email:{got['id']}", f"Subject: {topic}\n\n{text}"
    ts = got.get("ts") or now
    # The message is out. A failed write must not read as a failed send: the Quo sync stores a text
    # under the same id on its next run, and the operator is told to check.
    try:
        if channel == "text" and not any(r["thread_url"] == target["thread_url"] for r in rows):
            _ensure_sms(target["thread_url"], _name(rows), target["to"], ts)
        _store(target["thread_url"], ts, stored, message_id, "sms" if channel == "text" else "email")
        saved = True
    except Exception:  # noqa: BLE001
        log.exception("sent, but the message row was not stored (%s)", message_id)
        saved = False
    return {"ok": True, "channel": channel, "to": target["to"], "message_id": message_id, "saved": saved}


def save_draft(*, key: str | None, body: str | None) -> dict:
    """Keep the text as a dated note on the person (`YYYY-MM-DD site draft: ...`). Nothing is sent."""
    rows = _rows(key or "")
    if not rows:
        raise LookupError("no_person")
    targets = _targets(rows)
    phone = targets["text"]["to"] if "text" in targets else None
    email = targets["email"]["to"] if "email" in targets else None
    if not (phone or email):
        raise SendError("no_destination")
    if has_secret(body):
        raise SendError("secret")
    return customer_notes.add_note(phone=phone, email=email, name=_name(rows), text=body, label="site draft")
