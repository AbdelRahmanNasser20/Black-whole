"""Buyer funnel: every buyer lead becomes a CRM contact and a subscriber.

Runs in the web process, before the first-reply email and text
(`app._lead_autoreply_loop`). Operator decisions, 2026-12-03:

- Site buy inquiries, storefront freight quotes and finished chats (a chat files
  an inquiry) -> one `contacts` row (same shape and tag as the Mac
  `inquiry_intake.py`, so the two never make two rows) + one `subscribers` row.
- eBay / Craigslist / UsedPews contacts with a phone or an email -> one
  `subscribers` row. They never get an automatic text.
- A person already on the list (same email or phone, unsubscribed included) is
  never added again.

`customers()` is the read for the admin Sales > Customers view: the current CRM
contacts (the old Facebook Marketplace threads are left out) merged with the
subscribers, one row per person, with a map point.
"""
from __future__ import annotations

import re

from . import db

CONSENT_TABLES = ("inquiries", "freight_quotes", "subscribers")
PLATFORM_ACCOUNTS = ("ebay_main", "craigslist_main", "usedpews")
LEAD_DAYS = 30
_ready = False


# ─────────────────────────── consent (migration 039) ───────────────────────────

def consent_ready() -> bool:
    """True once migration 039 is applied. Only a yes is cached."""
    global _ready
    if _ready:
        return True
    try:
        row = db.fetch_one(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'"
            " AND table_name = 'inquiries' AND column_name = 'sms_consent_at' LIMIT 1")
    except Exception:  # noqa: BLE001
        return False
    _ready = row is not None
    return _ready


def gave_consent(payload: dict) -> bool:
    return (payload or {}).get("sms_consent") in (True, 1, "1", "true", "on", "yes")


def record_consent(table: str, row_id) -> bool:
    """Stamp the lead's consent. Never raises: a lead must not fail on bookkeeping."""
    if table not in CONSENT_TABLES or row_id is None:
        return False
    try:
        if not consent_ready():
            return False
        return bool(db.execute(
            f"UPDATE {table} SET sms_consent_at = now() WHERE id = %s AND sms_consent_at IS NULL",
            (int(row_id),)))
    except Exception as e:  # noqa: BLE001
        print(f"[lead-funnel] consent not recorded for {table} {row_id}: {e!r}")
        return False


# ─────────────────────────── pure helpers ───────────────────────────

def digits10(phone: str | None) -> str:
    d = re.sub(r"\D", "", phone or "")
    return d[-10:] if len(d) >= 10 else ""


def e164(phone: str | None) -> str | None:
    """A US number as +1XXXXXXXXXX, or None. Strict on purpose (same rule as the Mac
    `inquiry_intake.py`): `+44 7911 123456` must never become a US number we text."""
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return f"+1{d}" if len(d) == 10 else None


# A quote the operator marked junk or lost is not a buyer. Shared with scripts/backfill_subscribers.py.
NOT_JUNK = " AND coalesce(f.status, 'new') NOT IN ('junk', 'lost')"


def is_test_address(email: str | None) -> bool:
    """`someone@example.com` and friends: reserved test domains, never a person."""
    return (email or "").strip().lower().rpartition("@")[2] in ("example.com", "example.org", "example.net")


def thread_key(lead: dict) -> str | None:
    p = e164(lead.get("phone"))
    if p:
        return f"sms:{p}"
    email = (lead.get("email") or "").strip().lower()
    return f"mailto:{email}" if email else None


def person_key(row: dict) -> str | None:
    d = digits10(row.get("phone"))
    if d:
        return f"p:{d}"
    email = (row.get("email") or "").strip().lower()
    return f"e:{email}" if email else None


# ─────────────────────────── store ───────────────────────────

class Store:
    def new_leads(self) -> list[dict]:
        """Buy inquiries and storefront freight quotes that are not in the CRM yet."""
        ready = consent_ready()
        i_consent = "i.sms_consent_at" if ready else "NULL::timestamptz"
        f_consent = "f.sms_consent_at" if ready else "NULL::timestamptz"
        from . import freight_log
        f_live = NOT_JUNK if freight_log.schema_ready() else ""   # `status` is migration 021
        inq = db.fetch_all(
            "SELECT i.id::text AS id, 'form' AS source, i.name, i.email, i.phone, i.zip_code,"
            f" i.quantity_interested, i.lot_id, i.message, i.created_at, {i_consent} AS sms_consent_at"
            " FROM inquiries i WHERE i.kind = 'buy' AND i.created_at > now() - make_interval(days => %s)"
            " AND (i.email IS NOT NULL OR i.phone IS NOT NULL)"
            " AND coalesce(i.message, '') NOT LIKE '[PLATFORM PAGE]%%'"
            " AND coalesce(i.message, '') NOT LIKE '[LIQUIDATORS PAGE]%%'"
            " AND NOT EXISTS (SELECT 1 FROM contacts c WHERE ('inquiry:' || i.id::text) = ANY(c.tags))",
            (LEAD_DAYS,))
        fq = db.fetch_all(
            "SELECT 'f' || f.id::text AS id, 'freight' AS source, NULL AS name, f.buyer_email AS email,"
            " f.buyer_phone AS phone, f.dest_zip AS zip_code, f.quantity AS quantity_interested, f.lot_id,"
            " NULL AS message, f.quoted_at AS created_at,"
            f" {f_consent} AS sms_consent_at"
            " FROM freight_quotes f WHERE f.source = 'storefront'"
            " AND f.quoted_at > now() - make_interval(days => %s)"
            " AND (f.buyer_email IS NOT NULL OR f.buyer_phone IS NOT NULL)"
            f"{f_live}"
            " AND NOT EXISTS (SELECT 1 FROM contacts c WHERE ('inquiry:f' || f.id::text) = ANY(c.tags))",
            (LEAD_DAYS,))
        return sorted((r for r in inq + fq if not is_test_address(r.get("email"))), key=lambda r: r["created_at"])

    def upsert_contact(self, lead: dict, key: str) -> None:
        what = "freight quote" if lead["source"] == "freight" else "buy inquiry"
        raw = lead["id"].lstrip("f")
        note = f"black-whole.com {what} #{raw}: {(lead.get('message') or '')[:300]}".rstrip(": ")
        tag = f"inquiry:{lead['id']}"
        db.execute(
            "INSERT INTO contacts (thread_url, platform, buyer_name, phone, email, zip, quantity,"
            " account_id, notes, tags, pipeline_stage)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, 'site_form', %s, ARRAY[%s, 'buy'], 'new')"
            " ON CONFLICT (thread_url) DO UPDATE SET"
            "  buyer_name = COALESCE(contacts.buyer_name, EXCLUDED.buyer_name),"
            "  phone = COALESCE(contacts.phone, EXCLUDED.phone),"
            "  email = COALESCE(contacts.email, EXCLUDED.email),"
            "  zip = COALESCE(contacts.zip, EXCLUDED.zip),"
            "  quantity = COALESCE(contacts.quantity, EXCLUDED.quantity),"
            "  account_id = COALESCE(contacts.account_id, EXCLUDED.account_id),"
            "  notes = concat_ws(E'\\n', contacts.notes, EXCLUDED.notes),"
            "  tags = (SELECT array_agg(DISTINCT t) FROM unnest(coalesce(contacts.tags,'{}') || EXCLUDED.tags) t),"
            "  updated_at = now()",
            (key, "sms" if key.startswith("sms:") else "email", (lead.get("name") or "").strip() or None,
             e164(lead.get("phone")), (lead.get("email") or "").strip() or None, lead.get("zip_code"),
             lead.get("quantity_interested"), note, tag))

    def platform_contacts(self) -> list[dict]:
        """eBay / Craigslist / UsedPews contacts we can reach, not yet looked at."""
        return db.fetch_all(
            "SELECT thread_url, buyer_name AS name, email, phone, city, state, zip AS zip_code,"
            " quantity AS quantity_interested, account_id FROM contacts"
            " WHERE account_id = ANY(%s) AND (email IS NOT NULL OR phone IS NOT NULL)"
            " AND NOT ('funnel:sub' = ANY(coalesce(tags, '{}')))", (list(PLATFORM_ACCOUNTS),))

    def mark_platform_contact(self, thread_url: str) -> None:
        db.execute("UPDATE contacts SET tags = array_append(coalesce(tags, '{}'), 'funnel:sub')"
                   " WHERE thread_url = %s", (thread_url,))

    def on_list(self, email: str | None, digits: str) -> int | None:
        row = db.fetch_one(
            "SELECT id FROM subscribers WHERE (%s::text IS NOT NULL AND lower(email) = lower(%s::text))"
            " OR (%s::text <> '' AND right(regexp_replace(coalesce(phone, ''), '\\D', '', 'g'), 10) = %s::text)"
            " ORDER BY id LIMIT 1", (email, email, digits, digits))
        return row["id"] if row else None

    def link_subscriber(self, sub_id: int, key: str | None, consent_at) -> None:
        """An existing subscriber gets its CRM link and consent stamp (never overwrites one)."""
        if key:
            db.execute("UPDATE subscribers SET contact_thread_url = %s WHERE id = %s AND contact_thread_url IS NULL",
                       (key, sub_id))
        if consent_at and consent_ready():
            db.execute("UPDATE subscribers SET sms_consent_at = %s WHERE id = %s AND sms_consent_at IS NULL",
                       (consent_at, sub_id))

    def add_subscriber(self, row: dict, *, source: str, notes: str, key: str | None) -> None:
        from . import inventory
        sub = inventory.create_subscriber(
            name=row.get("name"), email=(row.get("email") or "").strip() or None,
            phone=(row.get("phone") or "").strip() or None, city=row.get("city"), state=row.get("state"),
            zip_code=inventory.clean_zip(row.get("zip_code")), quantity_wanted=row.get("quantity_interested"),
            notes=notes, source=source)
        if sub and sub.get("id"):
            self.link_subscriber(sub["id"], key, row.get("sms_consent_at"))


# ─────────────────────────── the pass ───────────────────────────

def _subscribe(store, row: dict, *, source: str, notes: str, key: str | None) -> bool:
    email = (row.get("email") or "").strip() or None
    digits = digits10(row.get("phone"))
    if not email and not digits:
        return False
    existing = store.on_list(email, digits)
    if existing:
        store.link_subscriber(existing, key, row.get("sms_consent_at"))
        return False
    store.add_subscriber(row, source=source, notes=notes, key=key)
    return True


def run_pass(store=None) -> dict:
    store = store or Store()
    rep = {"contacts": 0, "subscribers": 0, "errors": 0}
    for lead in store.new_leads():
        try:
            key = thread_key(lead)
            if not key:
                continue
            store.upsert_contact(lead, key)
            rep["contacts"] += 1
            freight = lead["source"] == "freight"
            raw = lead["id"].lstrip("f")
            notes = (f"From freight quote #{raw}" if freight else f"From inquiry #{raw}") + (
                f" (lot {lead['lot_id']})" if lead.get("lot_id") else "")
            if _subscribe(store, lead, source="freight_quote" if freight else "site_inquiry", notes=notes, key=key):
                rep["subscribers"] += 1
        except Exception as e:  # noqa: BLE001 — one bad lead never stops the rest
            rep["errors"] += 1
            print(f"[lead-funnel] lead {lead.get('id')} failed: {e!r}")
    for c in store.platform_contacts():
        try:
            if _subscribe(store, c, source="operator", notes=f"From CRM contact ({c.get('account_id')})",
                          key=c["thread_url"]):
                rep["subscribers"] += 1
            store.mark_platform_contact(c["thread_url"])
        except Exception as e:  # noqa: BLE001
            rep["errors"] += 1
            print(f"[lead-funnel] contact {c.get('thread_url')} failed: {e!r}")
    return rep


# ─────────────────────────── admin read: customers ───────────────────────────

_SOURCE_LABELS = {"site_form": "site", "ebay_main": "eBay", "craigslist_main": "Craigslist", "usedpews": "UsedPews",
                  "fb_page": "Facebook Page", "smartlead": "email outreach", "site_inquiry": "site",
                  "freight_quote": "site freight quote", "site_listings": "site", "site_landing": "site",
                  "site_detail": "site", "site_updates": "site updates", "operator": "added by hand"}


def _point(row: dict) -> tuple[float | None, float | None]:
    if row.get("lat") is not None and row.get("lon") is not None:
        return float(row["lat"]), float(row["lon"])
    from .alerts import geo
    lat, lon, _ = geo.resolve_latlon(row.get("zip_code"), row.get("state"))
    if lat is None and row.get("city"):
        hit = geo.city_latlon(row.get("city"), row.get("state"))
        if hit:
            lat, lon = hit
    return lat, lon


def merge_customers(contacts: list[dict], subscribers: list[dict]) -> list[dict]:
    """One row per person. A subscriber with the phone or email of a contact joins that contact."""
    people: dict[str, dict] = {}
    alias: dict[str, str] = {}          # every phone / email of a person -> that person's key
    order: list[str] = []

    def keys_of(row: dict) -> list[str]:
        d, e = digits10(row.get("phone")), (row.get("email") or "").strip().lower()
        return ([f"p:{d}"] if d else []) + ([f"e:{e}"] if e else [])

    for c in contacts:
        k = next((alias[a] for a in keys_of(c) if a in alias), None)
        if k:
            continue
        k = person_key(c) or f"t:{c['thread_url']}"
        for a in keys_of(c):
            alias[a] = k
        people[k] = {
            "id": k, "name": c.get("name"), "phone": c.get("phone"), "email": c.get("email"),
            "city": c.get("city"), "state": c.get("state"), "zip_code": c.get("zip_code"),
            "quantity": c.get("quantity"), "source": _SOURCE_LABELS.get(c.get("account_id") or "", c.get("platform") or ""),
            "stage": c.get("pipeline_stage"), "summary": c.get("summary"), "in_crm": True, "subscriber": None,
            "last_at": c.get("last_msg_at") or c.get("created_at"), "lat": c.get("lat"), "lon": c.get("lon"),
        }
        order.append(k)
    for s in subscribers:
        k = next((alias[a] for a in keys_of(s) if a in alias), None) or person_key(s) or f"s:{s['id']}"
        for a in keys_of(s):
            alias.setdefault(a, k)
        p = people.get(k)
        if p is None:
            p = people[k] = {
                "id": k, "name": s.get("name"), "phone": s.get("phone"), "email": s.get("email"),
                "city": s.get("city"), "state": s.get("state"), "zip_code": s.get("zip_code"),
                "quantity": s.get("quantity_wanted"), "source": _SOURCE_LABELS.get(s.get("source") or "", s.get("source")),
                "stage": None, "summary": None, "in_crm": False, "subscriber": None,
                "last_at": s.get("created_at"), "lat": None, "lon": None,
            }
            order.append(k)
        p["subscriber"] = s.get("status") or "new"
        for mine, theirs in (("name", "name"), ("email", "email"), ("phone", "phone"), ("city", "city"),
                             ("state", "state"), ("zip_code", "zip_code"), ("quantity", "quantity_wanted")):
            if not p.get(mine) and s.get(theirs):
                p[mine] = s[theirs]
        p["wants"] = " · ".join(str(x) for x in (s.get("chair_type"), s.get("use_case"), s.get("timeline")) if x) or None
    out = [people[k] for k in order]
    for p in out:
        p["lat"], p["lon"] = _point(p)
    out.sort(key=lambda p: str(p.get("last_at") or ""), reverse=True)
    return out


def customers() -> list[dict]:
    contacts = db.fetch_all(
        "SELECT thread_url, platform, account_id, buyer_name AS name, phone, email, city, state, zip AS zip_code,"
        " quantity, pipeline_stage, summary, last_msg_at, created_at, lat, lon FROM contacts"
        " WHERE NOT (platform = 'facebook' AND coalesce(account_id, '') <> 'fb_page')"
        " AND coalesce(is_hidden, false) = false ORDER BY coalesce(last_msg_at, created_at) DESC NULLS LAST")
    subs = db.fetch_all(
        "SELECT id, name, email, phone, city, state, zip_code, quantity_wanted, chair_type, use_case, timeline,"
        " source, status, created_at FROM subscribers ORDER BY created_at DESC")
    return merge_customers(contacts, subs)
