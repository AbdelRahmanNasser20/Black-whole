"""One automatic confirmation text to a new lead: who we are, what they asked for, "I will get back to you".

Operator, 2026-12-28: every customer who sends a request gets this text, and their contact is saved in Quo.
It covers every row in `inquiries` (buy and sell: site forms, the site chat, Meta lead forms) and every storefront
freight quote. A lead with only an email is covered when that email already has a phone in the CRM or on the
alert list; without one there is nothing to text.
It never says a price, an address or a viewing time. Every later text is still the operator's.

A Facebook form lead gets a longer text (operator, 2026-12-30): a summary of their request, the address of the chairs
and the question that books the visit. The address comes only from the `site_settings` row `fb_lead_viewing` (never
from code: this repo is public), a list of {"address", "zip", "after": "YYYY-MM-DD" or null}. The nearest one
within VIEWING_MILES of the lead's ZIP is used; none near = no address, so a lead is never sent to the wrong city.

Dark until `LEAD_CONFIRM_ENABLED=1` and `QUO_API_KEY` are both set. A daemon thread in the web process looks
once a minute at the leads of the last 24 hours:
  1. Quo contact: created at once, only when no Quo contact has that phone. An existing one is never changed.
  2. Text: 11:00 to 20:00 US Eastern (8 AM Pacific to 8 PM Eastern). A night lead gets it in the morning.
     Skipped when we wrote to them in the last 14 days, when they answered STOP, or when they are marked
     do-not-contact / unsubscribed. Caps are the shared ones: 30 texts a day, 90 s apart (`channel_sends`).

The lock row `lead-confirm:<inquiry id>` (`lead-confirm:f<quote id>` for a freight quote) in `messages` is written BEFORE the send, so two processes never
text twice. A failed send keeps the lock: it is not tried again, and Telegram tells the operator.

The words of the buyer are never copied into the text (anyone can type anything in a public form): only a
first name made of letters, the count, a chair type from our own list and our own lot title. The Facebook summary is
the one exception, and `_safe` lets through short plain answers only: no link, no phone number.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db

log = logging.getLogger(__name__)

TICK_SEC = 60
QUIET_DAYS = 14
EASTERN = ZoneInfo("America/New_York")
TEMPLATE = ("{hi}, this is Abdel with Black Whole. I got your {asked}. "
            "I saved your contact and will get back to you shortly.")
# No "Reply STOP" line (operator, 2026-12-28): this is one answer to a request, not a campaign. STOP still works.

VIEWING_MILES = 200
_ANSWERS = (("For", re.compile(r"^What are (?:they|the chairs) for\b[^\n]*?: ([^\n]+)$", re.M | re.I)),
            ("Needed in", re.compile(r"^When do you need\b[^\n]*?: ([^\n]+)$", re.M | re.I)),
            ("Delivery or pickup", re.compile(r"^(?:Delivery or pickup|Pickup or delivery)\b[^\n]*?: ([^\n]+)$", re.M | re.I)))
_RANGE = re.compile(r"^How many chairs\b[^\n]*?: (\d[\d,]*(?:\+| ?- ?\d[\d,]*))\s*$", re.M | re.I)
_FREE = re.compile(r"^When are you free\b[^\n]*?: ([^\n]+)$", re.M | re.I)
_DAY = re.compile(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_PART = re.compile(r"\b(morning|afternoon|evening)\b", re.I)

_TYPE_WORDS = {                       # automation/chair_types.py -> words for a text
    "Banquet (stackable)": "banquet chairs",
    "Church chairs": "church chairs",
    "Folding with pads": "padded folding chairs",
    "Metal folding": "metal folding chairs",
    "Chiavari": "Chiavari chairs",
}
_TYPE = re.compile(r"(?:^Chair type: |\| type: )([^|\n]+)", re.M)
_NAME = re.compile(r"[^\W\d_][^\W\d_'-]{0,19}")
_NOT_NAMES = {"chat", "facebook"}     # "Chat visitor" / "Facebook lead" = no name was given

# One phone per email, only when every row with that email agrees on it: a guess would text a stranger.
_KNOWN = """
SELECT min(p) FROM (
  SELECT right(regexp_replace(COALESCE(c.phone, ''), '\\D', '', 'g'), 10) AS p
  FROM contacts c WHERE lower(c.email) = lower({email})
  UNION SELECT right(regexp_replace(COALESCE(s.phone, ''), '\\D', '', 'g'), 10)
  FROM subscribers s WHERE lower(s.email) = lower({email})
) known WHERE length(p) = 10 HAVING count(DISTINCT p) = 1
"""
_LEADS_SQL = f"""
SELECT l.*, v.title AS lot_title FROM (
  SELECT i.id::text AS id, i.kind, i.name, COALESCE(NULLIF(i.phone, ''), ({_KNOWN.format(email="i.email")})) AS phone,
         i.email, i.zip_code, i.quantity_interested, i.message, i.lot_id, i.created_at
  FROM inquiries i
  WHERE i.created_at > now() - interval '24 hours'
    AND COALESCE(i.message, '') NOT LIKE '[PLATFORM PAGE]%%' AND COALESCE(i.message, '') NOT LIKE '[LIQUIDATORS PAGE]%%'
  UNION ALL
  SELECT 'f' || f.id, 'freight', NULL, COALESCE(NULLIF(f.buyer_phone, ''), ({_KNOWN.format(email="f.buyer_email")})),
         f.buyer_email, f.dest_zip, f.quantity, NULL, f.lot_id, f.quoted_at
  FROM freight_quotes f
  WHERE f.source = 'storefront' AND COALESCE(f.status, 'new') NOT IN ('junk', 'lost')
    AND f.quoted_at > now() - interval '24 hours'
) l LEFT JOIN inventory v ON v.lot_id = l.lot_id
WHERE l.phone IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.message_id = 'lead-confirm:' || l.id)
ORDER BY l.created_at
"""
_WROTE_SQL = """
SELECT 1 AS x FROM messages WHERE thread_url = %s AND sender = 'seller' AND ts > %s
  AND COALESCE(message_id, '') NOT LIKE 'inquiry-email:%%' LIMIT 1
"""
# The automatic first email (`inquiry-email:<id>`) is not "we wrote": a night lead still gets its text in the morning.
_UNSUB_SQL = """
SELECT 1 AS x FROM subscribers WHERE status = 'unsubscribed'
  AND right(regexp_replace(COALESCE(phone, ''), '\\D', '', 'g'), 10) = %s LIMIT 1
"""
_CAPS_SQL = """
SELECT count(*) AS n, max(sent_at) AS last FROM channel_sends
WHERE channel = 'sms' AND status = 'sent' AND sent_at > now() - interval '24 hours'
"""
_LOCK_SQL = """
INSERT INTO messages (thread_url, ts, sender, body, message_id) VALUES (%s, %s, 'bot', %s, %s)
ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING
"""
_SENT_SQL = """
INSERT INTO channel_sends (channel, thread_url, body_sha256, sent_by, approved_by, draft_rule_id, status,
                           external_message_id, sent_at)
VALUES ('sms', %s, %s, 'bot', 'operator-rule-2026-12-28', 'lead-confirm', 'sent', %s, %s)
"""

_thread: threading.Thread | None = None
_saved: set[str] = set()              # leads whose Quo contact is done, in this process
_skipped: set[str] = set()            # leads that must not get the text


# ───────────────────────────── pure ─────────────────────────────

def enabled() -> bool:
    return os.getenv("LEAD_CONFIRM_ENABLED", "").strip() == "1" and bool(os.getenv("QUO_API_KEY", "").strip())


def in_hours(now: datetime) -> bool:
    return 11 <= now.astimezone(EASTERN).hour < 20


def first_name(name: str | None) -> str | None:
    m = _NAME.match((name or "").strip())
    if not m or m.group(0).lower() in _NOT_NAMES:
        return None
    word = m.group(0)
    return word.capitalize() if word.islower() or word.isupper() else word


def what(lead: dict) -> str:
    """'100 church chairs', '200 chairs (Brown Banquet Chairs)', 'chairs'."""
    typed = _TYPE.search(lead.get("message") or "")
    words = _TYPE_WORDS.get(typed.group(1).strip(), "chairs") if typed else "chairs"
    qty = lead.get("quantity_interested")
    out = f"{qty:,} {words}" if qty else words
    title = re.sub(r"\([^()]*\)", " ", str(lead.get("lot_title") or "").replace("_", " "))
    title = re.sub(r"^\s*[\d,]+\s+", "", title)         # "120 Burgundy Chairs (Nashville)": the lot's count is not theirs
    title = " ".join(title.split())[:80]
    return f"{out} ({title})" if title else out


def _safe(answer: str) -> str | None:
    """A short plain form answer, or None when it could carry a link, a phone number or a pitch."""
    text = " ".join(answer.split())
    if len(text) > 40 or not re.fullmatch(r"[A-Za-z0-9 /+,&'-]+", text) or re.search(r"\d{4}", text) \
            or sum(c.isdigit() for c in text) > 4:
        return None
    return text


def _day(message: str) -> str | None:
    """'Friday' / 'Tuesday afternoon' when the lead named exactly one weekday, from our own word list."""
    m = _FREE.search(message)
    days = {d.group(0).capitalize() for d in _DAY.finditer(m.group(1))} if m else set()
    if len(days) != 1:
        return None
    part = _PART.search(m.group(1))
    return days.pop() + (f" {part.group(1).lower()}" if part else "")


def viewing_spot(zip_code: str | None, spots: list[dict]) -> dict | None:
    """The nearest place to see chairs within VIEWING_MILES of the lead's ZIP. Unknown ZIP = None, never a guess."""
    from . import freight_estimate as fe
    here = fe.zip_to_latlon(zip_code) if re.fullmatch(r"\d{5}", zip_code or "") else None
    near = []
    for spot in spots if here else []:
        there = fe.zip_to_latlon(spot.get("zip"))
        if there and spot.get("address"):
            miles = fe.haversine_miles(here, there)
            if miles <= VIEWING_MILES:
                near.append((miles, spot))
    return min(near, key=lambda x: x[0])[1] if near else None


def fb_body(lead: dict, spot: dict | None, today: date) -> str:
    """Summary of the request, the address, and the question that books the visit."""
    message, name, day = lead.get("message") or "", first_name(lead.get("name")), _day(lead.get("message") or "")
    qty, picked = lead.get("quantity_interested"), _RANGE.search(message)      # "200-499" is said back as a range
    lines = [f"{f'Hi {name}' if name else 'Hi'}, this is Abdel with Black Whole. "
             "I got your request on Facebook and saved your contact. Here is what I have:",
             f"- {picked.group(1)} chairs" if picked else f"- {qty:,} chairs" if qty else "- Chairs"]
    for label, pattern in _ANSWERS:
        m = pattern.search(message)
        answer = _safe(m.group(1)) if m else None
        if answer:
            lines.append(f"- {label}: {answer}")
    if day:
        lines.append(f"- Free to see them: {day}")
    if spot:
        where = f"The chairs are at {spot['address']}."
        after = date.fromisoformat(spot["after"]) if spot.get("after") else None
        if after and today <= after:
            where += f" You can see them after {after:%B} {after.day}."
        lines += ["", where]
    lines += ["", "Chairs are first come, first served, so the best ones are likely to go first."]
    lines += ["", f"You said {day} works. What date and time should I put you down for?" if day
              else "What day and time should I put you down for to come see them?"]
    return "\n".join(lines)


def body_for(lead: dict) -> str:
    name, kind = first_name(lead.get("name")), lead.get("kind")
    where = "on Facebook" if (lead.get("message") or "").startswith("[FB LEAD FORM]") else "on black-whole.com"
    if kind == "sell":
        asked = f"request {where} to sell your chairs"
    elif kind == "freight":
        asked = f"freight quote request {where} for {what(lead)}"
    else:
        asked = f"request {where} for {what(lead)}"
    text = TEMPLATE.format(hi=f"Hi {name}" if name else "Hi", asked=asked)
    return re.sub(r"\s*[—–]\s*", ", ", text)          # no long dashes in a buyer text


def contact_for(lead: dict, phone: str, place: str) -> dict:
    """The Quo contact, in the operator's own naming: `🪑 Toni — 100ch Memphis TN (site)`."""
    qty = lead.get("quantity_interested")
    role = "Seller" if lead.get("kind") == "sell" else "Buyer"
    src = "freight quote" if lead.get("kind") == "freight" else "FB form" if (lead.get("message") or "").startswith("[FB LEAD FORM]") else "site"
    about = " ".join(x for x in (f"{qty}ch" if qty else "", place) if x)
    name = " ".join((lead.get("name") or role).split())[:60]
    fields = {
        "firstName": f"🪑 {name}" + (f" — {about}" if about else "") + f" ({src})",
        "role": " · ".join(x for x in (role, f"{qty}ch" if qty else "", place, lead.get("zip_code") or "",
                                       f"src {src}", f"lead #{lead['id']}") if x),
        "phoneNumbers": [{"name": "Phone", "value": phone}],
    }
    if lead.get("email"):
        fields["emails"] = [{"name": "Email", "value": lead["email"]}]
    return {"defaultFields": fields}


# ───────────────────────────── Quo ─────────────────────────────

def _quo(method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> dict:
    import requests

    from . import sales_send as ss
    r = requests.request(method, f"{ss.QUO_API}{path}", params=params, json=body, timeout=20,
                         headers={"Authorization": ss._quo_key()})
    r.raise_for_status()
    return r.json() if r.content else {}


def quo_has_contact(phone: str) -> bool:
    """Quo's v1 list has no phone filter: read it all. Raises when the list cannot be read to its end."""
    token = None
    for _ in range(100):
        page = _quo("GET", "/contacts", params={"maxResults": 50, **({"pageToken": token} if token else {})})
        for c in page.get("data") or []:
            if any(p.get("value") == phone for p in (c.get("defaultFields") or {}).get("phoneNumbers") or []):
                return True
        token = page.get("nextPageToken")
        if not token:
            return False
    raise RuntimeError("Quo contact list too long")


def quo_thread(phone: str) -> list[dict]:
    """The newest texts with this phone, live: a text typed in the Quo app reaches the CRM only later."""
    number = _quo("GET", "/phone-numbers").get("data") or []
    from . import sales_send as ss
    own = next(n["id"] for n in number if n.get("number") == ss.from_number())
    return _quo("GET", "/messages", params={"phoneNumberId": own, "participants[]": phone,
                                            "maxResults": 20}).get("data") or []


def _place(zip_code: str | None) -> str:
    """'85054' -> 'Phoenix AZ' from the offline ZIP table; '' when unknown."""
    try:
        from .alerts import geo
        rec = geo._pgeocode_us().query_postal_code(zip_code)
        return f"{rec['place_name']} {rec['state_code']}" if isinstance(rec["place_name"], str) else ""
    except Exception:  # noqa: BLE001 - the place is an extra
        return ""


def save_contact(lead: dict, phone: str) -> None:
    if lead["id"] in _saved:
        return
    if not quo_has_contact(phone):
        _quo("POST", "/contacts", body=contact_for(lead, phone, _place(lead.get("zip_code"))))
    _saved.add(lead["id"])


# ───────────────────────────── the pass ─────────────────────────────

def _blocked(lead: dict, phone: str, now: datetime) -> str | None:
    """Why this person gets no text, or None."""
    from . import sales_send as ss
    thread, since = f"sms:{phone}", now - timedelta(days=QUIET_DAYS)
    rows = ss._rows(phone[2:])
    if ss.no_contact(rows):
        return "do_not_contact"
    if ss.opted_out(ss._recent([thread]), thread) or db.fetch_one(_UNSUB_SQL, (phone[2:],)):
        return "opted_out"
    if db.fetch_one(_WROTE_SQL, (thread, since)):
        return "already_wrote"
    live = quo_thread(phone)
    if any(m.get("direction") == "incoming" and ss._STOP.match(m.get("text") or "") for m in live):
        return "opted_out"
    if any(m.get("direction") == "outgoing" and datetime.fromisoformat(m["createdAt"].replace("Z", "+00:00")) > since
           for m in live):
        return "already_wrote"
    return None


def _caps_ok(now: datetime) -> bool:
    cap = min(int(os.getenv("MAX_SENDS_PER_DAY") or 30), 30)
    gap = max(int(os.getenv("MIN_SECONDS_BETWEEN_SENDS") or 90), 90)
    r = db.fetch_one(_CAPS_SQL) or {"n": 0, "last": None}
    return r["n"] < cap and (not r["last"] or (now - r["last"]).total_seconds() >= gap)


def _ping(text: str) -> None:
    from . import telegram_alerts
    telegram_alerts.send_message_sync(text, topic="leads")


def _spots() -> list[dict]:
    """The operator's viewing places. A read that fails raises: the text waits rather than go out with no address."""
    row = db.fetch_one("SELECT value FROM site_settings WHERE key = 'fb_lead_viewing'")
    value = row["value"] if row else []
    return value if isinstance(value, list) else []


def text_for(lead: dict, now: datetime) -> str:
    if lead.get("kind") == "buy" and (lead.get("message") or "").startswith("[FB LEAD FORM]"):
        return fb_body(lead, viewing_spot(lead.get("zip_code"), _spots()), now.astimezone(EASTERN).date())
    return body_for(lead)


def _text(lead: dict, phone: str, now: datetime) -> bool:
    """Lock, send, store. True when the text went out."""
    from . import customer_notes
    from . import sales_send as ss
    thread, lock, body = f"sms:{phone}", f"lead-confirm:{lead['id']}", text_for(lead, now)
    customer_notes._create(thread, "sms", lead.get("name"), phone, lead.get("email"))   # no-op when it exists
    if not db.execute(_LOCK_SQL, (thread, now, "[confirmation text: sending]", lock)):
        return False                                   # another process has this lead
    try:
        got = ss._send_text(phone, body)
    except Exception as e:  # noqa: BLE001 - Quo may have taken it: never try again
        why = getattr(e, "extra", {}).get("detail") or type(e).__name__
        db.execute("UPDATE messages SET body = %s WHERE message_id = %s", (f"[confirmation text NOT sent: {why}]", lock))
        _ping(f"❌ Confirmation text to lead #{lead['id']} failed ({why}). Text them by hand.")
        return False
    ts = got.get("ts") or now
    db.execute(_SENT_SQL, (thread, hashlib.sha256(body.encode()).hexdigest(), got["id"], ts))
    ss._store(thread, ts, body, f"quo:{got['id']}", "sms")     # the id the Quo sync uses: never stored twice
    db.execute("DELETE FROM messages WHERE message_id = %s", (lock,))   # the stored text is the record now
    _ping(f"💬 Confirmation text sent to lead #{lead['id']} ({lead.get('name') or phone}):\n{body}")
    if (lead.get("message") or "").startswith("[FB LEAD FORM]"):
        from . import lead_crm
        lead_crm.push({**lead, "phone": phone}, "texted", ts)      # never raises; off until LEAD_CRM_SINKS is set
    return True


def run_once(now: datetime | None = None) -> dict:
    from .customers_store import phone10
    now = now or datetime.now(timezone.utc)
    rep = {"leads": 0, "texted": 0}
    for lead in db.fetch_all(_LEADS_SQL):
        digits = phone10(lead.get("phone"))
        if not digits or digits[0] in "01":
            continue
        rep["leads"] += 1
        phone = f"+1{digits}"
        try:
            save_contact(lead, phone)
        except Exception:  # noqa: BLE001 - tried again on the next pass; never stops the text
            log.warning("lead %s: Quo contact not saved", lead["id"], exc_info=True)
        if rep["texted"] or lead["id"] in _skipped or not in_hours(now):
            continue                                   # one text a pass keeps the gap
        try:
            if not _caps_ok(now):
                continue
            why = _blocked(lead, phone, now)
            if why:
                _skipped.add(lead["id"])
                log.info("lead %s: no confirmation text (%s)", lead["id"], why)
            elif _text(lead, phone, now):
                rep["texted"] += 1
        except Exception:  # noqa: BLE001 - one bad lead never stops the rest
            log.exception("lead %s: confirmation text failed", lead["id"])
    return rep


def _loop() -> None:
    while True:
        try:
            run_once()
        except Exception:  # noqa: BLE001
            log.exception("lead confirm: pass crashed")
        time.sleep(TICK_SEC)


def start() -> bool:
    """Start the thread once. False when the gate is closed."""
    global _thread
    if not enabled():
        return False
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name="lead-confirm", daemon=True)
        _thread.start()
    return True
