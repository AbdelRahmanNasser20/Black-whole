"""Cloud first reply to a site buyer (buy inquiry or storefront freight quote).

Runs in the web process (`_lead_autoreply_loop`). Operator, 2026-12-03: every
new buyer lead gets ONE email from abdel.nasser@black-whole.com with the
qualifying questions AND the nearest in-stock lot (city, stock, $/chair, link).

Rules kept from the Mac script (`facebook_scraper_Claude/scripts/inquiry_intake.py`):
- One automatic reply per customer (phone/email) per RECONTACT_DAYS, any channel.
- The lock row `messages.message_id = inquiry-email:<id>` is written BEFORE the
  send, the same id the Mac script uses, so the two can never both send.
- No street address, no freight number, no Zelle (site buyers pay on the site).
- A failed send keeps the lock (no retry loop, no double send) and pings Telegram once.

Dark-ship gate: no `SMTP_PASS` or no `LEAD_AUTOREPLY_SINCE` → nothing runs.
`LEAD_AUTOREPLY_ENABLED=0` turns it off. Only leads filed after SINCE are emailed.
"""
from __future__ import annotations

import datetime as dt
import os
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

FROM = "abdel.nasser@black-whole.com"
GV = "(619) 407-8945"
MAX_EMAILS_PER_PASS = 5
RECONTACT_DAYS = 14


# ─────────────────────────── config ───────────────────────────

def config() -> dt.datetime | None:
    """The SINCE cut-off when the loop may send, else None."""
    if os.getenv("LEAD_AUTOREPLY_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    raw = os.getenv("LEAD_AUTOREPLY_SINCE", "").strip()
    if not os.getenv("SMTP_PASS") or not raw:
        return None
    since = dt.datetime.fromisoformat(raw)
    return since if since.tzinfo else since.replace(tzinfo=dt.timezone.utc)


def base_url() -> str:
    from .config import PUBLIC_BASE_URL
    return (os.getenv("SITE_BASE_URL") or PUBLIC_BASE_URL).rstrip("/")


# ─────────────────────────── pure helpers ───────────────────────────

from .lead_funnel import e164, thread_key  # noqa: E402,F401 — one phone rule and one CRM key for the whole funnel


def first_name(name: str | None) -> str:
    w = (name or "").strip().split()
    if not w or not w[0][:1].isalpha():
        return ""
    return w[0].capitalize() if w[0].isupper() or w[0].islower() else w[0]


def when_text(created: dt.datetime, now: dt.datetime) -> str:
    return "today" if created.date() == now.date() else f"on {created:%b} {created.day}"


def lot_paragraph(offer: dict, base: str) -> tuple[str, dict | None]:
    """One short paragraph about the nearest lot. Never the street address."""
    cards = (offer or {}).get("cards") or []
    if not cards:
        return "", None
    c = cards[0]
    where = c["place"] or "our warehouse"
    miles = f", about {c['distance_mi']:,} miles from you" if c.get("distance_mi") is not None else ""
    price = f" They are {c['price']} a chair." if c.get("price") else ""
    see = "" if c.get("ship_only") else " You can see them before you buy."
    lead = "The closest chairs I have" if offer.get("mode") == "near" else "The chairs I have in stock closest to you"
    text = (f"{lead}: {c['quantity']:,} {c['title']} in {where}{miles}.{price}{see}\n"
            f"Photos: {base}{c['url']}")
    return text, c


def buy_email(q: dict, offer: dict, now: dt.datetime, *, base_url: str) -> tuple[str, str]:
    hi = f"Hi {first_name(q.get('name'))}," if first_name(q.get("name")) else "Hi,"
    qty = q.get("quantity_interested")
    what = f"{qty} chairs" if qty else "chairs"
    title = (q.get("lot_title") or "").strip()
    about = f"{what} ({title})" if title else what
    when = when_text(q["created_at"], now)
    if q.get("source") == "freight":
        opener = (f"You asked on black-whole.com {when} for a shipping estimate on {about} "
                  f"to {q.get('zip_code') or 'your ZIP'}. I'll confirm the freight with a carrier.")
    else:
        opener = f"You asked on black-whole.com {when} about {about}."
    lot_text, card = lot_paragraph(offer, base_url)
    asks = [] if qty else ["How many chairs do you need?"]
    asks.append("What is your time frame?")
    if not (card and card.get("ship_only")):
        asks.append("Pickup or delivery?")
    asks.append("What are the chairs for (church, venue, events)?")
    body = (f"{hi}\n\nAbdel with Black Whole. {opener}\n\n"
            + (f"{lot_text}\n\n" if lot_text else "")
            + "A few quick questions so I can get you the right lot:\n"
            + "".join(f"- {a}\n" for a in asks)
            + "\nYou can buy right on black-whole.com: checkout takes card or bank transfer, "
              "with Affirm financing (0% for qualified buyers).\n\n"
              f"You can reply here or text me at {GV}.\n\nAbdel\nBlack Whole\nblack-whole.com\n")
    return f"Your {what} (black-whole.com request)", body


# ─────────────────────────── side effects ───────────────────────────

def send_email(to: str, subject: str, body: str) -> None:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = f"Abdel Nasser <{FROM}>", to, subject
    m["Date"], m["Message-ID"] = formatdate(localtime=True), make_msgid(domain="black-whole.com")
    m.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(FROM, os.environ["SMTP_PASS"])
        s.send_message(m)


def notify(text: str) -> None:
    try:
        from . import telegram_alerts
        if telegram_alerts.is_configured():
            telegram_alerts.send_message_sync(text, topic="leads")
    except Exception as e:  # noqa: BLE001 — a ping never breaks the pass
        print(f"[lead-autoreply] telegram failed: {e!r}")


def offer_for(zip_code: str | None) -> dict:
    from .web import site_chat_routes  # same lot pick as the site chat (one sellable-lots query)
    return site_chat_routes._offer(zip_code)


class Store:
    """The SQL. Tests swap in a fake."""

    def candidates(self) -> list[dict]:
        from . import db
        inq = db.fetch_all(
            "SELECT i.id::text AS id, 'form' AS source, i.name, i.email, i.phone, i.zip_code,"
            " i.quantity_interested, i.lot_id, i.status, i.created_at,"
            " (SELECT v.title FROM inventory v WHERE v.lot_id = i.lot_id) AS lot_title,"
            " EXISTS (SELECT 1 FROM messages m WHERE m.message_id = 'inquiry-email:' || i.id::text) AS emailed,"
            " i.id AS raw_id"
            " FROM inquiries i WHERE i.kind = 'buy' AND i.status = 'new' AND i.email IS NOT NULL"
            " AND i.created_at > now() - interval '7 days'"
            " AND coalesce(i.message, '') NOT LIKE '[PLATFORM PAGE]%%' AND coalesce(i.message, '') NOT LIKE '[LIQUIDATORS PAGE]%%'")
        fq = db.fetch_all(
            "SELECT 'f' || f.id::text AS id, 'freight' AS source, NULL AS name, f.buyer_email AS email,"
            " f.buyer_phone AS phone, f.dest_zip AS zip_code, f.quantity AS quantity_interested, f.lot_id,"
            " f.status, f.quoted_at AS created_at,"
            " (SELECT v.title FROM inventory v WHERE v.lot_id = f.lot_id) AS lot_title,"
            " EXISTS (SELECT 1 FROM messages m WHERE m.message_id = 'inquiry-email:f' || f.id::text) AS emailed,"
            " f.id AS raw_id"
            " FROM freight_quotes f WHERE f.source = 'storefront' AND f.status = 'new'"
            " AND f.buyer_email IS NOT NULL AND f.quoted_at > now() - interval '7 days'")
        # lock ids match the Mac script: inquiry-email:<inquiry id> / inquiry-email:f<quote id>
        return sorted(inq + fq, key=lambda r: r["created_at"])

    def last_seller_ts(self, key: str):
        from . import db
        row = db.fetch_one("SELECT max(ts) AS last FROM messages WHERE thread_url = %s AND sender = 'seller'",
                           (key,))
        return (row or {}).get("last")

    def take_lock(self, lock: str, key: str, body: str, now: dt.datetime) -> bool:
        from . import db
        return bool(db.execute(
            "INSERT INTO messages (thread_url, ts, sender, body, message_id) VALUES (%s, %s, 'seller', %s, %s)"
            " ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING",
            (key, now, body, lock)))

    def fail_lock(self, lock: str, error: str) -> None:
        """Keep the lock so a send that fails is never retried in a loop or sent twice.
        The row becomes a `bot` note: it does not count as "we wrote to this buyer"."""
        from . import db
        db.execute("UPDATE messages SET sender = 'bot', body = %s WHERE message_id = %s",
                   (f"[auto first reply NOT sent: {error[:200]}]", lock))

    def mark_contacted(self, q: dict, key: str, now: dt.datetime) -> None:
        from . import db
        db.execute("UPDATE contacts SET last_msg_at = %s, updated_at = now() WHERE thread_url = %s", (now, key))
        if q["source"] == "form":
            db.execute("UPDATE inquiries SET status = 'contacted' WHERE id = %s AND status = 'new'",
                       (q["raw_id"],))


# ─────────────────────────── the pass ───────────────────────────

def _one(store, q: dict, now: dt.datetime, since: dt.datetime, rep: dict) -> None:
    if q.get("emailed") or not q.get("email") or q["created_at"] < since:
        return
    key = thread_key(q)
    label = f"#{q['id']} {q.get('name') or q['email']}"
    last = store.last_seller_ts(key)
    if last is not None:
        last = last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)
        if now - last < dt.timedelta(days=RECONTACT_DAYS):
            rep["held"] += 1
            return
    offer = offer_for(q.get("zip_code"))
    subject, body = buy_email(q, offer, now, base_url=base_url())
    lock = f"inquiry-email:{q['id']}"
    if not store.take_lock(lock, key, f"[email from black-whole to {q['email']}] {body}\n[auto first reply]", now):
        return  # another host took it
    try:
        send_email(q["email"].strip(), subject, body)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {str(e)[:160]}"
        store.fail_lock(lock, err)   # no retry: the operator answers this one by hand
        rep["failed"] += 1
        notify(f"❌ lead auto-email {label} failed, not retried. Answer by hand. {err}")
        return
    store.mark_contacted(q, key, now)
    rep["emailed"] += 1
    card = (offer.get("cards") or [None])[0]
    lot = f" · offered {card['quantity']} {card['title']} ({card['place']})" if card else " · no lot in stock"
    notify(f"✉️ lead auto-email {label} → {q['email']}{lot}")


def run_pass(store=None, *, now: dt.datetime | None = None, since: dt.datetime | None = None) -> dict:
    since = since or config()
    rep = {"emailed": 0, "held": 0, "failed": 0}
    if since is None:
        return rep
    store = store or Store()
    now = now or dt.datetime.now(dt.timezone.utc)
    for q in store.candidates():
        if rep["emailed"] >= MAX_EMAILS_PER_PASS:
            break
        try:
            _one(store, q, now, since, rep)
        except Exception as e:  # noqa: BLE001 — one bad lead never stops the rest
            rep["failed"] += 1
            print(f"[lead-autoreply] lead {q.get('id')} failed: {e!r}")
    return rep
