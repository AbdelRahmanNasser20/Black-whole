"""ONE automatic Quo text to a site buyer who ticked the SMS consent box.

Runs in the web process after the first-reply email. Operator, 2026-12-03:
first text only; every later text is a draft he approves.

Sends only when ALL hold:
- `QUO_AUTOTEXT_ENABLED=1`, `QUO_API_KEY` and `QUO_AUTOTEXT_SINCE` are set
  (dark by default; Quo refuses US texts until the 10DLC registration is approved),
- the lead has `sms_consent_at` (migration 039) and was filed after SINCE,
- the person is not unsubscribed,
- we did not write to them in the last 14 days (the first-reply email of the
  same lead does not count: email + text are one first reply),
- it is 11:00 to 20:00 US Eastern (8 AM Pacific to 8 PM Eastern),
- `MAX_SENDS_PER_DAY` / `MIN_SECONDS_BETWEEN_SENDS` allow it (shared with
  Google Voice: both write `channel_sends` channel 'sms').

One text per pass. The lock row `inquiry-sms:<id>` is written BEFORE the send;
a failed send keeps it (no retry loop, no double text) and pings Telegram once.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import urllib.request
from zoneinfo import ZoneInfo

from . import lead_autoreply as la
from . import lead_funnel

API = "https://api.openphone.com/v1/messages"
FROM_ID = os.getenv("QUO_FROM_ID", "PNyljpTRoX")   # (240) 453-4716
MAX_PER_DAY = min(int(os.getenv("MAX_SENDS_PER_DAY") or 30), 30)
MIN_GAP = max(int(os.getenv("MIN_SECONDS_BETWEEN_SENDS") or 90), 90)
EASTERN = ZoneInfo("America/New_York")
DASHES = "—–"


def config() -> dt.datetime | None:
    if os.getenv("QUO_AUTOTEXT_ENABLED", "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    raw = os.getenv("QUO_AUTOTEXT_SINCE", "").strip()
    if not os.getenv("QUO_API_KEY") or not raw:
        return None
    since = dt.datetime.fromisoformat(raw)
    return since if since.tzinfo else since.replace(tzinfo=dt.timezone.utc)


def in_hours(now: dt.datetime) -> bool:
    return 11 <= now.astimezone(EASTERN).hour < 20


def text_body(q: dict, offer: dict, *, base_url: str) -> str:
    name = la.first_name(q.get("name"))
    hi = f"Hi {name}, Abdel with Black Whole." if name else "Hi, Abdel with Black Whole."
    qty = q.get("quantity_interested")
    what = f"{qty} chairs" if qty else "chairs"
    asked = (f"You asked on black-whole.com for a shipping quote on {what}." if q.get("source") == "freight"
             else f"You asked on black-whole.com about {what}.")
    cards = (offer or {}).get("cards") or []
    lot = ""
    if cards:
        c = cards[0]
        miles = f", about {c['distance_mi']:,} miles from you" if c.get("distance_mi") is not None else ""
        price = f", at {c['price']} a chair" if c.get("price") else ""
        lot = f" The closest I have: {c['quantity']:,} {c['title']} in {c['place']}{miles}{price}: {base_url}{c['url']}"
    body = f"{hi} {asked}{lot} What is your time frame? Reply STOP to opt out."
    for d in DASHES:
        body = body.replace(d, ",")
    return body


def send_quo(to: str, body: str) -> None:
    req = urllib.request.Request(
        API, data=json.dumps({"from": FROM_ID, "to": [to], "content": body}).encode(), method="POST",
        headers={"Authorization": os.environ["QUO_API_KEY"], "Content-Type": "application/json",
                 "User-Agent": "blackwhole-site/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


class Store:
    def candidates(self) -> list[dict]:
        from . import db
        if not lead_funnel.consent_ready():
            return []
        return db.fetch_all(
            "SELECT * FROM ("
            " SELECT i.id::text AS id, 'form' AS source, i.name, i.phone, i.zip_code, i.quantity_interested,"
            "  i.created_at FROM inquiries i WHERE i.kind = 'buy' AND i.sms_consent_at IS NOT NULL"
            "  AND i.phone IS NOT NULL AND i.created_at > now() - interval '3 days'"
            " UNION ALL"
            " SELECT 'f' || f.id::text, 'freight', NULL, f.buyer_phone, f.dest_zip, f.quantity, f.quoted_at"
            "  FROM freight_quotes f WHERE f.source = 'storefront' AND f.sms_consent_at IS NOT NULL"
            "  AND f.buyer_phone IS NOT NULL AND f.quoted_at > now() - interval '3 days'"
            ") l WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.message_id = 'inquiry-sms:' || l.id)"
            " ORDER BY l.created_at")

    def unsubscribed(self, digits: str) -> bool:
        from . import db
        return db.fetch_one(
            "SELECT 1 FROM subscribers WHERE status = 'unsubscribed'"
            " AND right(regexp_replace(coalesce(phone, ''), '\\D', '', 'g'), 10) = %s LIMIT 1", (digits,)) is not None

    def contacted_recently(self, key: str, lead_id: str) -> bool:
        from . import db
        return db.fetch_one(
            "SELECT 1 FROM messages WHERE thread_url = %s AND sender = 'seller'"
            " AND ts > now() - interval '14 days' AND coalesce(message_id, '') <> %s LIMIT 1",
            (key, f"inquiry-email:{lead_id}")) is not None

    def caps_ok(self, now: dt.datetime) -> bool:
        from . import db
        r = db.fetch_one("SELECT count(*) AS n, max(sent_at) AS last FROM channel_sends"
                         " WHERE channel = 'sms' AND status = 'sent' AND sent_at >= %s",
                         (now - dt.timedelta(days=1),))
        if r["n"] >= MAX_PER_DAY:
            return False
        return not r["last"] or (now - r["last"]).total_seconds() >= MIN_GAP

    def take_lock(self, lock: str, key: str, body: str, now: dt.datetime) -> bool:
        from . import db
        return bool(db.execute(
            "INSERT INTO messages (thread_url, ts, sender, body, message_id) VALUES (%s, %s, 'seller', %s, %s)"
            " ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING", (key, now, body, lock)))

    def fail_lock(self, lock: str, error: str) -> None:
        from . import db
        db.execute("UPDATE messages SET sender = 'bot', body = %s WHERE message_id = %s",
                   (f"[auto first text NOT sent: {error[:200]}]", lock))

    def record_send(self, key: str, body: str, now: dt.datetime) -> None:
        from . import db
        db.execute(
            "INSERT INTO channel_sends (channel, thread_url, body_sha256, sent_by, approved_by, draft_rule_id,"
            " status, sent_at) VALUES ('sms', %s, %s, 'bot', 'auto-first-reply', 'quo-first-text', 'sent', %s)",
            (key, hashlib.sha256(body.encode()).hexdigest(), now))
        db.execute("UPDATE contacts SET last_msg_at = %s, updated_at = now() WHERE thread_url = %s", (now, key))


def _one(store, q: dict, now: dt.datetime, since: dt.datetime, rep: dict) -> bool:
    """True when this pass must stop (a text went out, or the caps are reached)."""
    to = lead_funnel.e164(q.get("phone"))
    if not to or q["created_at"] < since:
        return False
    key = f"sms:{to}"
    if store.unsubscribed(to[2:]) or store.contacted_recently(key, q["id"]):
        rep["held"] += 1
        return False
    if not store.caps_ok(now):
        rep["held"] += 1
        return True
    body = text_body(q, la.offer_for(q.get("zip_code")), base_url=la.base_url())
    lock = f"inquiry-sms:{q['id']}"
    if not store.take_lock(lock, key, f"{body}\n[auto first text, Quo]", now):
        return False
    try:
        send_quo(to, body)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {str(e)[:160]}"
        store.fail_lock(lock, err)   # no retry: Quo may have accepted it, and a loop would spam
        rep["failed"] += 1
        la.notify(f"❌ lead auto-text #{q['id']} failed, not retried. Text by hand. {err}")
        return False
    rep["texted"] += 1
    try:
        store.record_send(key, body, now)
    except Exception as e:  # noqa: BLE001 — the text is out; say that the cap log missed it
        la.notify(f"⚠️ lead auto-text #{q['id']} was sent but not logged for the send caps: {e!r}")
    la.notify(f"💬 lead auto-text #{q['id']} → {to}")
    return True


def run_pass(store=None, *, now: dt.datetime | None = None, since: dt.datetime | None = None) -> dict:
    since = since or config()
    rep = {"texted": 0, "held": 0, "failed": 0}
    if since is None:
        return rep
    now = now or dt.datetime.now(dt.timezone.utc)
    if not in_hours(now):
        return rep
    store = store or Store()
    for q in store.candidates():
        try:
            if _one(store, q, now, since, rep):
                break   # one text per pass keeps MIN_SECONDS_BETWEEN_SENDS
        except Exception as e:  # noqa: BLE001 — one bad lead never stops the rest
            rep["failed"] += 1
            print(f"[quo-text] lead {q.get('id')} failed: {e!r}")
    return rep
