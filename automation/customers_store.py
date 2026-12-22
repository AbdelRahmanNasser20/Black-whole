"""Sales › Customers: the read side over the CRM tables `contacts` + `messages`.

Read-only. `contacts` holds one row per THREAD, so this module groups the rows
into one PERSON: by 10-digit phone, else by lower-case email, else the thread
itself. The list is ONE query (every visible contact + its newest message);
grouping, search and sort run in Python over those ~2,700 rows. A person's
timeline is one more query.

Never writes. A person also carries their site rows (inquiries + freight quotes, archived ones
included) from `row_archive.site_rows`, and the lots they are after from `customer_lots`
(the only `inventory` read: six named columns, never the storage note).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone
from urllib.parse import quote

from . import db
from .web import readcache

log = logging.getLogger(__name__)

SNIPPET_CHARS = 160
BODY_CHARS = 2000
TIMELINE_MAX = 300
WAITING = ("us", "them")

# Where a person came from: one chip per source on Sales > Customers and Sales > Map.
# The account wins over the platform. `old_marketplace` = the operator's own retired
# Marketplace account: it is OFF unless asked for.
SOURCES = {"site": "Site", "text": "Text / Quo", "fb_page": "FB Page", "fb_lead": "FB Lead Form", "fb_mohamed": "FB Mohamed Marketplace",
           "ebay": "eBay", "craigslist": "Craigslist", "usedpews": "UsedPews", "email": "Email / Smartlead",
           "other": "Other", "old_marketplace": "Old Marketplace (Abdel)"}
DEFAULT_SOURCES = tuple(k for k in SOURCES if k != "old_marketplace")
_ACCOUNT_SOURCE = {"site_form": "site", "quo": "text", "gv_inbound": "text", "fb_page": "fb_page", "fb_lead": "fb_lead",
                   "fb_mohamed": "fb_mohamed", "ebay_main": "ebay", "craigslist_main": "craigslist",
                   "usedpews": "usedpews", "smartlead": "email", "fb_abdel": "old_marketplace"}
_PLATFORM_SOURCE = {"sms": "text", "ebay": "ebay", "craigslist": "craigslist", "email": "email",
                    "facebook": "old_marketplace"}

_ROWS_SQL = """
SELECT c.thread_url, c.platform, c.account_id, c.buyer_name, c.phone, c.email, c.city, c.state,
       c.zip, c.lat, c.lon, c.geo_source, c.geo_precision,
       c.quantity, c.summary, c.pipeline_stage, c.last_msg_at, c.listing_lot_id, c.fb_listing_title,
       m.ts AS msg_ts, m.sender AS msg_sender, left(m.body, 4000) AS msg_body
FROM contacts c
LEFT JOIN LATERAL (
    SELECT ts, sender, body FROM messages
    WHERE thread_url = c.thread_url ORDER BY ts DESC, id DESC LIMIT 1
) m ON true
WHERE NOT COALESCE(c.is_hidden, false)
"""

_MESSAGES_SQL = """
SELECT thread_url, ts, sender, body, jsonb_array_length(COALESCE(media, '[]'::jsonb)) AS media_count
FROM messages WHERE thread_url = ANY(%s)
ORDER BY ts DESC, id DESC LIMIT %s
"""

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TAG_BLOCK = re.compile(r"<(style|script|head)\b.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<!--.*?-->|<[a-zA-Z/!][^>]*>", re.S)
_LOOKS_HTML = re.compile(r"<[a-zA-Z/!][^>]*>")


# ───────────────────────────── pure helpers ─────────────────────────────

def phone10(value: str | None) -> str | None:
    """The 10 US digits of a phone, or None. '+1 (404) 555-0100' -> '4045550100'."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def to_text(body: str | None) -> str:
    """Message body as plain text. An HTML body (the eBay ones) loses its tags."""
    text = body or ""
    if _LOOKS_HTML.search(text):
        text = html.unescape(_TAG.sub(" ", _TAG_BLOCK.sub(" ", text)))
    return re.sub(r"[ \t\r\f\v\xa0]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()


def open_url(thread_url: str) -> str | None:
    """A link the operator can open for this thread, or None when there is no real URL."""
    if re.match(r"https://(www\.)?(facebook|messenger)\.com/", thread_url):
        return thread_url
    if thread_url.startswith("sms:"):
        digits = phone10(thread_url[4:])
        if digits:
            return "https://voice.google.com/u/0/messages?itemId=t." + quote("+1" + digits, safe="")
    return None


def _row_phone(row: dict) -> str | None:
    url = row["thread_url"]
    return phone10(row.get("phone")) or (phone10(url[4:]) if url.startswith("sms:") else None)


def _row_email(row: dict) -> str | None:
    url = row["thread_url"]
    email = (row.get("email") or "").strip().lower()
    if not email and url.startswith(("email:", "mailto:")):
        email = url.split(":", 1)[1].strip().lower()
    return email or None


def person_key(row: dict) -> str:
    return _row_phone(row) or _row_email(row) or row["thread_url"]


def source_of(row: dict) -> str:
    """The source chip of one thread row. A Facebook row with no account is the old Marketplace."""
    account = row.get("account_id")
    if account:
        return _ACCOUNT_SOURCE.get(account, "other")
    return _PLATFORM_SOURCE.get(row.get("platform") or "", "other")


def clean_sources(sources) -> set[str]:
    """None -> the default set (no old Marketplace). An unknown key raises ValueError."""
    if sources is None:
        return set(DEFAULT_SOURCES)
    chosen = set(sources)
    bad = chosen - set(SOURCES)
    if bad:
        raise ValueError(f"unknown source: {sorted(bad)[0]}")
    return chosen


def by_source(people: list[dict]) -> dict[str, int]:
    """People per source chip. A person with two sources is counted under each."""
    counts = {k: 0 for k in SOURCES}
    for p in people:
        for s in p["sources"]:
            counts[s] += 1
    return counts


def _first(rows: list[dict], field: str):
    return next((r[field] for r in rows if r.get(field)), None)


def group_people(rows: list[dict]) -> list[dict]:
    """Contact rows (one per thread) -> people, waiting on us first, then newest message first."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(person_key(row), []).append(row)
    people = []
    for key, threads in groups.items():
        threads.sort(key=lambda r: r.get("msg_ts") or r.get("last_msg_at") or _EPOCH, reverse=True)
        phone = next((p for p in map(_row_phone, threads) if p), None)
        email = next((e for e in map(_row_email, threads) if e), None)
        newest = next((r for r in threads if r.get("msg_ts")), None)
        if not (newest or phone or email):
            continue                                    # an empty shell: no message, no way to reach them
        people.append({
            "key": key,
            "name": _first(threads, "buyer_name"),
            "phone": phone,
            "email": email,
            "city": _first(threads, "city"),
            "state": _first(threads, "state"),
            "chairs": max((r["quantity"] for r in threads if r.get("quantity")), default=None),
            "channels": sorted({r["platform"] for r in threads if r.get("platform")}),
            "sources": sorted({source_of(r) for r in threads}),
            "threads": len(threads),
            "stage": _first(threads, "pipeline_stage"),
            "summary": _first(threads, "summary"),
            "last_at": (newest or threads[0]).get("msg_ts") or threads[0].get("last_msg_at"),
            "last_snippet": to_text(newest["msg_body"])[:SNIPPET_CHARS] if newest else None,
            "waiting_on": "us" if newest and newest["msg_sender"] != "seller" else "them",
            "thread_urls": [r["thread_url"] for r in threads],
        })
    people.sort(key=lambda p: (p["waiting_on"] == "us", p["last_at"] or _EPOCH), reverse=True)
    return people


def filter_people(people: list[dict], *, q: str = "", waiting: str = "", channel: str = "",
                  sources=None, lots=None) -> list[dict]:
    """`sources=None` = the default set. A person shows when ANY of their sources is on.
    `lots` = lot ids (and `customer_lots.NONE`); None or empty = no lot filter."""
    from . import customer_lots  # here: customer_lots imports phone10 from this module
    words = q.lower().split()
    digits = re.sub(r"\D", "", q)
    chosen = clean_sources(sources)
    lot_set = customer_lots.clean_lots(lots)

    def hit(p: dict) -> bool:
        if not chosen.intersection(p["sources"]):
            return False
        if not customer_lots.matches(p, lot_set):
            return False
        if waiting and p["waiting_on"] != waiting:
            return False
        if channel and channel not in p["channels"]:
            return False
        if not words:
            return True
        if len(digits) >= 3 and digits in (p["phone"] or ""):
            return True
        hay = " ".join(str(p[f] or "") for f in ("name", "phone", "email", "city", "state")).lower()
        return all(w in hay for w in words)

    return [p for p in people if hit(p)]


def _public(person: dict) -> dict:
    return {k: v for k, v in person.items() if k != "thread_urls"}


# ───────────────────────────── DB readers ─────────────────────────────

# The base reads are the slow part of every Sales request (each one is a round trip to the pooler), and they
# do not depend on the filters. Memoised in readcache (the one cache layer; any write through the API drops it),
# so a filter click or a person click re-uses the rows instead of reading the tables again.
BASE_TTL = 60.0


@readcache.cached(ttl=BASE_TTL)
def _rows() -> list[dict]:
    return db.fetch_all(_ROWS_SQL)


@readcache.cached(ttl=BASE_TTL)
def _lot_data() -> tuple[list[dict], list[dict]]:
    """(lot links, inventory lots). A failed read = no lot is known: the list still loads."""
    from . import customer_lots
    try:
        return customer_lots.load()
    except Exception:  # noqa: BLE001 - the lot chips are an extra on the list
        log.warning("lot links failed", exc_info=True)
        return [], []


def _people(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(people with their `lots`, inventory lots)."""
    from . import customer_lots
    links, lots = _lot_data()
    return customer_lots.attach(group_people(rows), rows, links, lots), lots


def _messages(thread_urls: list[str]) -> list[dict]:
    return db.fetch_all(_MESSAGES_SQL, (thread_urls, TIMELINE_MAX))


# ───────────────────────────── API ─────────────────────────────

def list_people(*, q: str = "", waiting: str = "", channel: str = "", sources=None, lots=None,
                limit: int = 200, offset: int = 0) -> dict:
    everyone, _ = _people(_rows())
    people = filter_people(everyone, q=q, waiting=waiting, channel=channel, sources=sources, lots=lots)
    return {"total": len(people), "items": [_public(p) for p in people[offset:offset + limit]]}


def stats(sources=None, lots=None) -> dict:
    """Totals for the chips. `people`, `waiting_us` and `by_channel` follow the active sources and lots;
    `sources` counts every person, so a chip that is off still shows its number. `lots` counts the
    people of the active sources."""
    from . import customer_lots
    everyone, inventory_lots = _people(_rows())
    in_sources = filter_people(everyone, sources=sources)
    people = filter_people(in_sources, sources=sources, lots=lots)
    chosen = clean_sources(sources)
    by_channel: dict[str, int] = {}
    for p in people:
        for ch in p["channels"]:
            by_channel[ch] = by_channel.get(ch, 0) + 1
    counts = by_source(everyone)
    return {"people": len(people),
            "waiting_us": sum(p["waiting_on"] == "us" for p in people),
            "by_channel": dict(sorted(by_channel.items(), key=lambda kv: -kv[1])),
            "sources": [{"key": k, "label": label, "count": counts[k], "on": k in chosen,
                         "default": k in DEFAULT_SOURCES} for k, label in SOURCES.items()],
            "lots": customer_lots.chips(in_sources, inventory_lots, customer_lots.clean_lots(lots))}


def person(key: str) -> dict | None:
    """One person, each of their threads, and their merged timeline (oldest first, newest 300)."""
    rows = _rows()
    found = next((p for p in _people(rows)[0] if p["key"] == key), None)
    if found is None:
        return None
    platform = {r["thread_url"]: r.get("platform") for r in rows}
    urls = found["thread_urls"]
    timeline = [{
        "ts": m["ts"],
        "from": "us" if m["sender"] == "seller" else "them",
        "platform": platform.get(m["thread_url"]),
        "body": to_text(m["body"])[:BODY_CHARS],
        "media": m.get("media_count") or 0,
    } for m in reversed(_messages(urls))]
    from . import row_archive  # here: row_archive imports phone10 from this module
    return {**_public(found),
            "site_rows": row_archive.site_rows(found.get("phone"), found.get("email")),
            "thread_list": [{"thread_url": u, "platform": platform.get(u), "open_url": open_url(u)} for u in urls],
            "timeline": timeline}
