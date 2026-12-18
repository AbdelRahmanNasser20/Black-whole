"""Inventory ledger — the bridge between parsed listings and marketplace publications.

Why this exists: FB and eBay draft URLs were previously fire-and-forget console
output. Re-running the pipeline on a lot we'd already published would spend
marketplace API budget a second time. This module is the single source of truth
for "what we've parsed, what's up where, and how many are left to sell."

Three tables, all in the shared Supabase Postgres DB (`blackwhole`):
  - `inventory`   : one row per GovDeals lot, keyed by lot_id
  - `inquiries`   : customer contact-form submissions (buy/sell)
  - `subscribers` : new-inventory alert signups (BLACKWHOLE-10); DDL of record
                    in `scripts/sql/001_subscribers.sql`

Both are read/written from the FastAPI dashboard and from run.py. Storage goes
through `automation.db` (psycopg over Supabase) — no ORM. Schema lives in
Supabase (managed via migrations), not created at runtime.
"""
from __future__ import annotations


import re
import secrets
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from . import db
from . import attribution as attribution_mod
from .chair_types import CHAIR_TYPES
from .config import ATTACHMENTS_ROOT

# Re-export the connection opener so favorites.py (and any other caller) can do
# `inventory.connect()` exactly as before — it now hands back a psycopg
# connection with dict rows instead of a sqlite3.Connection.
connect = db.connect

# 'active_bid' = a lot we are bidding on / offering ahead of pickup. It is on
# Marketplace and in the CRM's ROUTABLE set already, so hiding it from the
# storefront and the FB catalog only made the three channels disagree
# (lot 27562 was live on FB and invisible on the site). lot_channels.py
# "remove" is the one way off: fake_sold_out + a sold status.
PUBLIC_STATUSES = ("listed", "draft", "owned", "won_pickup", "active_bid")
# 'lost_sold_out' = a lot we never actually owned (outbid, or the seller went
# elsewhere) that we still show as SOLD. It has been in the DB CHECK constraint
# and in real rows since the July ops pass; leaving it out of this tuple meant
# `set_fields` rejected it and the admin couldn't set it from the UI.
ALL_STATUSES = (
    "draft", "listed", "hidden", "sold_out",
    "owned", "won_pickup", "active_bid", "lost", "lost_sold_out",
)
# Lots the storefront shows in the SOLD ARCHIVE (BLACKWHOLE-29) — proof we move
# volume, and a hook for "when's the next one like this?" inquiries.
SOLD_STATUSES = ("sold_out", "lost_sold_out")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_dict(row: dict | None) -> dict | None:
    return dict(row) if row else None


# ─────────────────────────── locations (BLACKWHOLE-29) ──────────────────────
# A lot can sit in several places at once — the 3,000 blue banquet chairs lived
# in Maryland, Atlanta and Orlando. `city`/`state` stay the primary location
# (the catalog feed and the CRM geo-router read those); `locations` is the full
# list, rendered as chips on the storefront.

# Admin text form: "Baltimore, MD x1200; Atlanta, GA x399; Orlando, FL"
_LOCATION_SEP = ";"
# The quantity marker is a FREE-STANDING trailing `x…`, never a letter inside a
# name — otherwise "Lexington, KY" parses as city "Le", quantity "ington, KY".
_QUANTITY_RE = re.compile(r"\sx\s*(\S+)\s*$", re.IGNORECASE)


def _parse_location_text(chunk: str) -> dict | None:
    """One `City, ST x1200` chunk → a location dict. None if it's blank."""
    text = chunk.strip()
    if not text:
        return None
    quantity: int | None = None
    m = _QUANTITY_RE.search(text)
    if m:
        raw = m.group(1)
        try:
            quantity = int(raw.replace(",", ""))
        except ValueError:
            raise ValueError(
                f"bad quantity {raw!r} in location {text!r} "
                f"(expected e.g. 'Baltimore, MD x1200')"
            ) from None
        text = text[: m.start()].strip().rstrip(",").strip()
    city, _, state = text.partition(",")
    city = city.strip()
    if not city:
        return None
    out: dict = {"city": city}
    if state.strip():
        out["state"] = state.strip()
    if quantity is not None:
        out["quantity"] = quantity
    return out


def parse_locations(value: Any) -> list[dict] | None:
    """Normalize whatever the caller has into the stored `locations` shape.

    Accepts the list-of-dicts shape, a JSON string of it, or the one-cell admin
    text form. Empty / all-blank input returns None, which clears the column —
    a lot with no extra locations should read as a single-location lot, not as
    an empty list the templates have to special-case.
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.startswith("["):
            import json as _json
            try:
                value = _json.loads(text)
            except ValueError as e:
                raise ValueError(f"locations is not valid JSON: {e}") from None
        else:
            parsed = [_parse_location_text(c) for c in text.split(_LOCATION_SEP)]
            out = [p for p in parsed if p]
            return out or None
    if not isinstance(value, (list, tuple)):
        raise ValueError("locations must be a list of {city, state?, quantity?}")

    out = []
    for entry in value:
        if isinstance(entry, str):
            parsed = _parse_location_text(entry)
            if parsed:
                out.append(parsed)
            continue
        if not isinstance(entry, dict):
            raise ValueError(f"bad location entry: {entry!r}")
        city = str(entry.get("city") or "").strip()
        if not city:
            continue                      # a location with no city is noise
        item: dict = {"city": city}
        state = str(entry.get("state") or "").strip()
        if state:
            item["state"] = state
        qty = entry.get("quantity")
        if qty not in (None, ""):
            try:
                item["quantity"] = int(qty)
            except (TypeError, ValueError):
                raise ValueError(f"bad quantity {qty!r} for {city}") from None
        out.append(item)
    return out or None


def location_labels(row: dict) -> list[str]:
    """Human labels for every place this lot sits, primary location first."""
    locations = (row or {}).get("locations")
    if isinstance(locations, str):          # tolerate an un-decoded jsonb text
        try:
            locations = parse_locations(locations)
        except ValueError:
            locations = None
    if isinstance(locations, list) and locations:
        labels = []
        for loc in locations:
            if not isinstance(loc, dict):
                continue
            city = str(loc.get("city") or "").strip()
            if not city:
                continue
            state = str(loc.get("state") or "").strip()
            labels.append(f"{city}, {state}" if state else city)
        if labels:
            return labels
    city = str((row or {}).get("city") or "").strip()
    state = str((row or {}).get("state") or "").strip()
    if not city:
        return [state] if state else []
    return [f"{city}, {state}" if state else city]


def is_sold(row: dict) -> bool:
    """True when the storefront should show this lot with a SOLD stamp."""
    return (row or {}).get("status") in SOLD_STATUSES


def get(lot_id: str) -> dict | None:
    if not lot_id:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM inventory WHERE lot_id = %s", (str(lot_id),)
        ).fetchone()
    return _row_to_dict(row)


_slug_column_ready: bool = False


def has_slug_column() -> bool:
    """True once migration 023 (`inventory.slug`) is applied. Only a positive
    answer is cached (like freight_log.schema_ready): a transient pooler
    error at startup must not pin "no slug column" for the process lifetime
    and send every lot page into an id → 301 → 404 loop. Absent/unknown
    reads as absent, so the storefront keeps serving `/listings/{lot_id}`."""
    global _slug_column_ready
    if _slug_column_ready:
        return True
    try:
        row = db.fetch_one(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'inventory' AND column_name = 'slug' LIMIT 1"
        )
    except Exception:
        return False
    if row is not None:
        _slug_column_ready = True
    return _slug_column_ready


def get_by_slug(slug: str) -> dict | None:
    """Lot by its public URL slug (None when the column or the row is absent)."""
    slug = (slug or "").strip()
    if not slug or not has_slug_column():
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM inventory WHERE slug = %s", (slug,)
        ).fetchone()
    return _row_to_dict(row)


def get_public(key: str) -> dict | None:
    """The lot behind a public URL key — its slug or its ledger id — in ONE
    round trip (the pooler handshake, not the query, is the cost). The
    `slug` key is only present on the returned row when the column exists;
    callers decide on a redirect from `row.get("slug")`."""
    key = (key or "").strip()
    if not key:
        return None
    if not has_slug_column():
        row = get(key)
        if row is not None:
            row.pop("slug", None)
        return row
    with connect() as conn:
        hit = conn.execute(
            "SELECT * FROM inventory WHERE slug = %s OR lot_id = %s "
            "ORDER BY (slug = %s) DESC LIMIT 1",
            (key, key, key),
        ).fetchone()
    return _row_to_dict(hit)


def set_slug(lot_id: str, slug: str) -> None:
    """Stamp a slug on a row that has none. Never overwrites — a published
    URL is a promise (scripts/backfill_slugs.py handles collisions)."""
    with connect() as conn:
        conn.execute(
            "UPDATE inventory SET slug = %s WHERE lot_id = %s AND slug IS NULL",
            (slug, str(lot_id)),
        )
        conn.commit()


def assign_slug(lot_id: str) -> str | None:
    """Give a freshly inserted row its public slug (no-op before migration 023
    or when the row already has one). A collision gets a short suffix from
    the lot id, then a counter — same scheme as scripts/backfill_slugs.py."""
    from automation import lot_urls  # local: lot_urls must stay import-light

    if not has_slug_column():
        return None
    row = get(lot_id)
    if not row or row.get("slug"):
        return (row or {}).get("slug")

    def taken(slug: str) -> bool:
        with connect() as conn:
            return conn.execute(
                "SELECT 1 FROM inventory WHERE slug = %s", (slug,)
            ).fetchone() is not None

    slug = lot_urls.next_free_slug(lot_urls.make_slug(row), str(lot_id), taken)
    if slug:
        set_slug(lot_id, slug)
    return slug


def _list_on(conn, status: str | None) -> list[dict]:
    if status:
        rows = conn.execute(
            "SELECT * FROM inventory WHERE status = %s ORDER BY updated_at DESC",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM inventory ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


def list_all(status: str | None = None) -> list[dict]:
    # db.fetch_all = one autocommit round-trip, not BEGIN + query + COMMIT.
    if status:
        return db.fetch_all(
            "SELECT * FROM inventory WHERE status = %s ORDER BY updated_at DESC", (status,)
        )
    return db.fetch_all("SELECT * FROM inventory ORDER BY updated_at DESC")


def list_public() -> list[dict]:
    """Rows customers should see on /listings — visible and actually have stock.

    Includes everything in PUBLIC_STATUSES: marketplace listings/drafts AND lots
    we own or won at auction (`owned` / `won_pickup`) — those are real available
    inventory, not just GovDeals drafts. `lost` / `hidden` / `sold_out` stay off.
    """
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM inventory
            WHERE status = ANY(%s)
              AND (quantity_remaining IS NULL OR quantity_remaining > 0)
            ORDER BY
              CASE status WHEN 'listed' THEN 0 ELSE 1 END,
              COALESCE(quantity_remaining, 0) DESC,
              updated_at DESC
            """,
            (list(PUBLIC_STATUSES),),
        ).fetchall()
    return [dict(r) for r in rows]


# A sold lot only earns a spot in the public archive if it can actually carry a
# card: a real headcount and a photo. Half-imported folder rows (qty 0, title =
# folder name, no image) would read as clutter, not credibility.
_SOLD_SHOWCASE_WHERE = """
    status = ANY(%s)
    AND COALESCE(quantity_original, 0) > 0
    AND (
        hero_image_url IS NOT NULL
        OR jsonb_array_length(COALESCE(image_urls, '[]'::jsonb)) > 0
        OR (folder_name IS NOT NULL AND hero_image IS NOT NULL)
    )
"""


def list_sold_showcase(limit: int | None = None) -> list[dict]:
    """Sold lots to display as proof of volume (BLACKWHOLE-29).

    Includes `lost_sold_out` — lots we never owned but present as sold. That is
    deliberate marketing copy the operator sets per lot, not an accident: see
    the `fake_sold_out` flag, which the CRM already honors by refusing to offer
    those lots to a buyer.
    """
    sql = f"""
        SELECT * FROM inventory
        WHERE {_SOLD_SHOWCASE_WHERE}
        -- Biggest lot first: the archive's job is to show scale. Ordering by
        -- sold_at would shuffle on every bulk re-flag (they all land in the
        -- same minute) and bury the 3,000-chair proof behind a 100-chair one.
        ORDER BY COALESCE(quantity_original, 0) DESC,
                 sold_at DESC NULLS LAST,
                 updated_at DESC
    """
    params: list[Any] = [list(SOLD_STATUSES)]
    if limit:
        sql += " LIMIT %s"
        params.append(int(limit))
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _stats_on(conn) -> dict:
    """Headline counts for the landing page (same visible set as list_public).

    ONE statement (FILTER aggregates), not four: on the pooler link every
    round trip costs ~0.3-1 s, and this runs on every landing-page hit and
    every Inventory-tab open (2026-09-11 diagnosis)."""
    statuses = list(PUBLIC_STATUSES)
    row = conn.execute(
        f"""
        SELECT
          COUNT(*) FILTER (
            WHERE status = ANY(%s)
              AND (quantity_remaining IS NULL OR quantity_remaining > 0)
          ) AS lots,
          COALESCE(SUM(quantity_remaining) FILTER (WHERE status = ANY(%s)), 0) AS chairs,
          COUNT(DISTINCT city) FILTER (
            WHERE city IS NOT NULL AND city != '' AND status = ANY(%s)
          ) AS cities,
          -- Chairs already moved — the landing page's credibility number.
          COALESCE(SUM(quantity_original) FILTER (WHERE {_SOLD_SHOWCASE_WHERE}), 0) AS moved
        FROM inventory
        """,
        (statuses, statuses, statuses, list(SOLD_STATUSES)),
    ).fetchone() or {}
    return {
        "lots": int(row.get("lots") or 0),
        "chairs": int(row.get("chairs") or 0),
        "cities": int(row.get("cities") or 0),
        "moved": int(row.get("moved") or 0),
    }


def stats() -> dict:
    with connect() as conn:
        return _stats_on(conn)


def list_with_stats(status: str | None = None) -> dict:
    """Admin Inventory tab: rows + headline counts on ONE pooler connection.

    Two separate endpoints cost two ~1.3 s handshakes per tab open (2026-09-04
    diagnosis). Keep them together.
    """
    with connect() as conn:
        return {"items": _list_on(conn, status), "stats": _stats_on(conn)}


# Statuses whose lots belong in the Facebook Business catalog feed
# (BLACKWHOLE-7). Deliberately narrower than PUBLIC_STATUSES: 'draft' lots are
# unconfirmed GovDeals scrapes, not real sellable stock, so they stay off the
# FB shop even though they show on our own /listings page.
CATALOG_FEED_STATUSES = ("listed", "owned", "won_pickup", "active_bid")


def list_catalog_feed() -> list[dict]:
    """Sellable lots for the Facebook Business catalog feed (BLACKWHOLE-7).

    ``status IN CATALOG_FEED_STATUSES`` AND ``quantity_remaining > 0`` — sold-out
    (0/NULL), hidden, lost and draft lots are excluded. Price/image completeness
    (FB rejects rows missing either) is enforced downstream by
    ``automation.catalog_feed``, which drops incomplete rows. Read-only.
    """
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM inventory
            WHERE status = ANY(%s)
              AND quantity_remaining IS NOT NULL
              AND quantity_remaining > 0
            ORDER BY updated_at DESC
            """,
            (list(CATALOG_FEED_STATUSES),),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_from_run(
    *,
    lot_id: str,
    seller_id: str | None,
    govdeals_url: str | None,
    folder_name: str | None,
    folder_path: str | None,
    sku: str | None,
    title: str | None,
    description: str | None,
    city: str | None,
    state: str | None,
    zip_code: str | None,
    contact_name: str | None,
    contact_email: str | None,
    contact_phone: str | None,
    chair_type: str | None,
    dimensions: str | None,
    quantity: int | None,
    price_per_chair: float | None,
    hero_image: str | None,
    hero_image_url: str | None = None,
    image_urls: list[str] | None = None,
) -> dict:
    """Create/update an inventory row from a completed pipeline run.

    Preserves user-editable fields on update: `quantity_remaining`, `status`,
    `price_per_chair` (if already set), `hero_image` (if already set),
    `description` (if already set: operator copy beats stale auction text), and
    any stored FB/eBay URLs. A re-run should refresh metadata, not stomp edits.

    `hero_image_url` / `image_urls` are the durable Supabase Storage URLs
    (BLACKWHOLE-6). They REFRESH on each run (a re-upload may improve them) but
    a None — meaning "no upload this run" — never wipes an existing value.
    """
    if not lot_id:
        raise ValueError("lot_id required")
    now = _now()
    img_urls_param = Jsonb(image_urls) if image_urls is not None else None
    existing = get(lot_id)
    with connect() as conn:
        if existing is None:
            conn.execute(
                """
                INSERT INTO inventory (
                    lot_id, seller_id, govdeals_url, folder_name, folder_path,
                    sku, title, description, city, state, zip_code,
                    contact_name, contact_email, contact_phone, chair_type,
                    dimensions, quantity_original, quantity_remaining,
                    price_per_chair, hero_image, hero_image_url, image_urls,
                    status, parsed_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'draft', %s, %s)
                """,
                (
                    str(lot_id), seller_id, govdeals_url, folder_name, folder_path,
                    sku, title, description, city, state, zip_code,
                    contact_name, contact_email, contact_phone, chair_type,
                    dimensions, quantity, quantity, price_per_chair, hero_image,
                    hero_image_url, img_urls_param,
                    now, now,
                ),
            )
        else:
            # Keep user edits. Only refresh the "as-parsed" fields. Image URLs
            # refresh when a fresh upload supplied them, else keep what's there.
            conn.execute(
                """
                UPDATE inventory SET
                    seller_id         = COALESCE(%s, seller_id),
                    govdeals_url      = COALESCE(%s, govdeals_url),
                    folder_name       = COALESCE(%s, folder_name),
                    folder_path       = COALESCE(%s, folder_path),
                    sku               = COALESCE(%s, sku),
                    title             = COALESCE(%s, title),
                    description       = COALESCE(NULLIF(description, ''), %s),
                    city              = COALESCE(%s, city),
                    state             = COALESCE(%s, state),
                    zip_code          = COALESCE(%s, zip_code),
                    contact_name      = COALESCE(%s, contact_name),
                    contact_email     = COALESCE(%s, contact_email),
                    contact_phone     = COALESCE(%s, contact_phone),
                    chair_type        = COALESCE(%s, chair_type),
                    dimensions        = COALESCE(%s, dimensions),
                    quantity_original = COALESCE(%s, quantity_original),
                    price_per_chair   = COALESCE(price_per_chair, %s),
                    hero_image        = COALESCE(hero_image, %s),
                    hero_image_url    = COALESCE(%s, hero_image_url),
                    image_urls        = COALESCE(%s, image_urls),
                    updated_at        = %s
                WHERE lot_id = %s
                """,
                (
                    seller_id, govdeals_url, folder_name, folder_path, sku,
                    title, description, city, state, zip_code,
                    contact_name, contact_email, contact_phone, chair_type,
                    dimensions, quantity, price_per_chair, hero_image,
                    hero_image_url, img_urls_param, now,
                    str(lot_id),
                ),
            )
        conn.commit()
    if existing is None:
        # New lot → public URL slug (migration 023). Existing rows keep theirs.
        try:
            assign_slug(str(lot_id))
        except Exception:  # noqa: BLE001 — a slug must never fail a run
            logging.getLogger(__name__).exception("slug assignment failed for %s", lot_id)
    return get(lot_id)  # re-read


def set_images(
    lot_id: str, hero_image_url: str | None, image_urls: list[str] | None
) -> dict | None:
    """Stamp durable image URLs onto a row (backfill / out-of-band upload).

    None values are ignored (COALESCE), so this only ever adds/updates URLs —
    it never clears them.
    """
    now = _now()
    img_urls_param = Jsonb(image_urls) if image_urls is not None else None
    with connect() as conn:
        conn.execute(
            """
            UPDATE inventory SET
                hero_image_url = COALESCE(%s, hero_image_url),
                image_urls     = COALESCE(%s, image_urls),
                updated_at     = %s
            WHERE lot_id = %s
            """,
            (hero_image_url, img_urls_param, now, str(lot_id)),
        )
        conn.commit()
    return get(lot_id)


# Platform name → (url_column, timestamp_column). Adding a new surface =
# one migration + one entry here + the validator in the API layer.
_PLATFORM_COLUMNS: dict[str, tuple[str, str]] = {
    "facebook":    ("facebook_url",    "facebook_published_at"),
    "ebay":        ("ebay_url",        "ebay_published_at"),
    "fb_business": ("fb_business_url", "fb_business_published_at"),
    "ad":          ("ad_url",          "ad_published_at"),
}

# Only these platforms promote status draft→listed. A Facebook Business page
# post or an ad isn't a live marketplace listing; don't mark the lot "listed"
# just because we linked promotional content to it.
_MARKETPLACE_PLATFORMS: frozenset[str] = frozenset({"facebook", "ebay"})

# Marketplace platform → `listing_channels` channel (automation.channels). A URL
# recorded here IS the listing, so the store mirrors it as `live` (Phase 1.7).
_PLATFORM_CHANNEL: dict[str, str] = {"facebook": "fb_marketplace", "ebay": "ebay"}


def _mirror_channel(lot_id: str, platform: str, url: str | None) -> None:
    """Best-effort mirror into `listing_channels`; never breaks the ledger write."""
    channel = _PLATFORM_CHANNEL.get(platform)
    if not channel:
        return
    try:
        from .channels import store  # lazy: store imports this module
        if url:
            store.upsert(lot_id, channel, state="live", url=url)
        else:
            store.set_state(lot_id, channel, "off")
    except Exception as e:  # noqa: BLE001 — bookkeeping only
        print(f"[inventory] listing_channels not updated for {lot_id}/{channel}: {e}", file=sys.stderr)


def set_platform_url(
    lot_id: str, platform: str, url: str | None, clear_timestamp: bool = False
) -> dict | None:
    """Record a marketplace/promotional URL + publish timestamp.

    Platforms: 'facebook', 'ebay', 'fb_business', 'ad'. Used by run.py post-phase
    AND by the admin UI for listings posted manually.
    """
    if platform not in _PLATFORM_COLUMNS:
        raise ValueError(f"unknown platform: {platform}")
    col_url, col_ts = _PLATFORM_COLUMNS[platform]
    now = _now()
    ts = None if (url is None or clear_timestamp) else now
    with connect() as conn:
        conn.execute(
            f"UPDATE inventory SET {col_url} = %s, {col_ts} = %s, updated_at = %s "
            f"WHERE lot_id = %s",
            (url, ts, now, str(lot_id)),
        )
        # Promote to 'listed' on first successful publish — but only for
        # real marketplaces, not promotional posts/ads.
        if url and platform in _MARKETPLACE_PLATFORMS:
            conn.execute(
                "UPDATE inventory SET status = 'listed', updated_at = %s "
                "WHERE lot_id = %s AND status = 'draft'",
                (now, str(lot_id)),
            )
        conn.commit()
    _mirror_channel(str(lot_id), platform, url)
    return get(lot_id)


# field → (min, max, cast, unit). See `set_fields`.
_CHAIR_NUMERIC: dict[str, tuple[float, float, Any, str]] = {
    "chair_weight_lb": (1, 100, lambda v: round(v, 2), "lb"),
    "chairs_per_pallet": (1, 200, lambda v: int(round(v)), "chairs"),
    "pallet_height_in": (12, 110, lambda v: int(round(v)), "in"),
}
CHAIR_FRAME_MAX_LEN = 60
CHAIR_FIELDS = frozenset(_CHAIR_NUMERIC) | {"chair_frame"}


PICKUP_ADDRESS_MAX_LEN = 160
_PICKUP_SECRET_RE = re.compile(r"(?i)\b(gate|code|unit|pin|keypad|combo|lock|passcode|password)\b|#")


def set_fields(lot_id: str, **fields: Any) -> dict | None:
    """Admin inline-edit path. Whitelisted columns only.

    `quantity_remaining = 0` auto-flips status to 'sold_out' unless status is
    being set explicitly in the same call.
    """
    allowed = {
        "quantity_remaining", "quantity_original", "price_per_chair", "status", "hero_image",
        "title", "subtitle", "description", "chair_type", "dimensions", "city", "state",
        "zip_code", "contact_name", "contact_email", "contact_phone",
        "govdeals_username", "govdeals_password",
        "locations", "fake_sold_out", "sold_at", "deposit_pct_override",
        # Chair data per lot (migration 021). Operator-entered, and never
        # written by `upsert_from_run`, so a re-run cannot stomp them.
        "chair_weight_lb", "chair_frame", "chairs_per_pallet", "pallet_height_in",
        # A relisted lot points at a NEW auction under the same asset, so the
        # stored URL has to be re-stampable through the ledger rather than by
        # raw UPDATE (automation/auction_sync.py).
        "govdeals_url",
        # The street address the storefront chat may show a buyer (migration
        # 038). Operator-entered, and never written by `upsert_from_run`.
        "pickup_address",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return get(lot_id)
    # Per-lot deposit % (B4). Blank clears it back to the site-wide rule; the
    # DB CHECK is 0 < x <= 1, so reject out-of-range here rather than letting
    # psycopg surface a constraint violation as a 500. Percent-vs-fraction is
    # the easy mistake (15 instead of 0.15) — a 400 says so out loud instead of
    # the value being silently ignored at quote time.
    if "deposit_pct_override" in clean:
        raw = clean["deposit_pct_override"]
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            clean["deposit_pct_override"] = None
        else:
            try:
                pct = float(raw)
            except (TypeError, ValueError):
                raise ValueError("deposit_pct_override must be a number") from None
            if not 0 < pct <= 1:
                raise ValueError(
                    "deposit_pct_override must be a fraction in (0, 1] — "
                    "use 0.15 for 15%"
                )
            clean["deposit_pct_override"] = pct
    # Chair data. Blank clears a field back to the standard chair. The bounds
    # are sanity limits, not physics: they exist so a slipped decimal (130 for
    # 13.0 lb, 3500 for 35 per pallet) is a 400, not a freight quote.
    for key, (low, high, cast, unit) in _CHAIR_NUMERIC.items():
        if key not in clean:
            continue
        raw = clean[key]
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            clean[key] = None
            continue
        try:
            if isinstance(raw, bool):       # float(True) == 1.0 — a 1 lb chair
                raise TypeError
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number") from None
        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g} {unit}")
        clean[key] = cast(value)
    if "pickup_address" in clean:
        address = " ".join(str(clean["pickup_address"] or "").split())[:PICKUP_ADDRESS_MAX_LEN]
        # This text goes to buyers. A gate code, a unit number or anything
        # else from `storage_note` must never be pasted into it.
        if _PICKUP_SECRET_RE.search(address):
            raise ValueError("pickup_address is the street address only: no unit, gate, code or # number")
        clean["pickup_address"] = address or None
    if "chair_frame" in clean:
        frame = str(clean["chair_frame"] or "").strip()
        clean["chair_frame"] = frame[:CHAIR_FRAME_MAX_LEN] or None
    # Auto-sold-out rule
    if (
        "quantity_remaining" in clean
        and "status" not in clean
        and clean["quantity_remaining"] is not None
        and int(clean["quantity_remaining"]) <= 0
    ):
        clean["status"] = "sold_out"
    if "status" in clean and clean["status"] not in ALL_STATUSES:
        raise ValueError(f"invalid status: {clean['status']}")
    if "locations" in clean:
        parsed = parse_locations(clean["locations"])
        clean["locations"] = Jsonb(parsed) if parsed else None
    # Stamp the sale date the first time a lot goes sold, so the archive can
    # order by "most recently moved" without the operator filling a date field.
    if clean.get("status") in SOLD_STATUSES and "sold_at" not in clean:
        current = get(lot_id) or {}
        if not current.get("sold_at"):
            clean["sold_at"] = _now()
    clean["updated_at"] = _now()
    cols = ", ".join(f"{k} = %s" for k in clean)
    params = list(clean.values()) + [str(lot_id)]
    with connect() as conn:
        conn.execute(f"UPDATE inventory SET {cols} WHERE lot_id = %s", params)
        conn.commit()
    return get(lot_id)


def _sanitize_filename(name: str) -> str:
    """Strip directory components and unsafe chars from an uploaded filename."""
    base = Path(name or "").name
    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in base).strip(". ")
    return safe or "buyer_cert"


def _cert_dir(lot_id: str) -> Path:
    safe_lot = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(lot_id))
    return ATTACHMENTS_ROOT / safe_lot


def buyer_cert_abs_path(row: dict) -> Path | None:
    """Resolve the stored `buyer_cert_path` (relative to ATTACHMENTS_ROOT) to an
    absolute filesystem path. Returns None if the row has no cert."""
    rel = (row or {}).get("buyer_cert_path")
    if not rel:
        return None
    p = (ATTACHMENTS_ROOT / rel).resolve()
    # Path-traversal guard: confine to ATTACHMENTS_ROOT.
    if not str(p).startswith(str(ATTACHMENTS_ROOT.resolve())):
        return None
    return p


def attach_buyer_cert(lot_id: str, filename: str, data: bytes) -> dict | None:
    """Persist `data` under ATTACHMENTS_ROOT/<lot_id>/<filename>, replacing
    any prior cert for the lot. Updates the inventory row."""
    if not get(lot_id):
        return None
    safe_name = _sanitize_filename(filename)
    target_dir = _cert_dir(lot_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    # Remove any prior cert file so we don't accumulate orphans on rename.
    existing = get(lot_id) or {}
    prior = buyer_cert_abs_path(existing)
    if prior and prior.exists():
        try:
            prior.unlink()
        except OSError:
            pass
    target = target_dir / safe_name
    target.write_bytes(data)
    rel = str(target.relative_to(ATTACHMENTS_ROOT))
    now = _now()
    with connect() as conn:
        conn.execute(
            "UPDATE inventory SET buyer_cert_filename = %s, buyer_cert_path = %s, "
            "updated_at = %s WHERE lot_id = %s",
            (safe_name, rel, now, str(lot_id)),
        )
        conn.commit()
    return get(lot_id)


def delete_buyer_cert(lot_id: str) -> dict | None:
    row = get(lot_id)
    if not row:
        return None
    prior = buyer_cert_abs_path(row)
    if prior and prior.exists():
        try:
            prior.unlink()
        except OSError:
            pass
    now = _now()
    with connect() as conn:
        conn.execute(
            "UPDATE inventory SET buyer_cert_filename = NULL, buyer_cert_path = NULL, "
            "updated_at = %s WHERE lot_id = %s",
            (now, str(lot_id)),
        )
        conn.commit()
    return get(lot_id)


def delete(lot_id: str) -> bool:
    row = get(lot_id)
    prior = buyer_cert_abs_path(row) if row else None
    if prior and prior.exists():
        try:
            prior.unlink()
        except OSError:
            pass
    with connect() as conn:
        cur = conn.execute("DELETE FROM inventory WHERE lot_id = %s", (str(lot_id),))
        conn.commit()
        return cur.rowcount > 0


def insert_manual(
    *,
    lot_id: str,
    title: str,
    quantity: int,
    subtitle: str | None = None,
    price_per_chair: float | None = None,
    city: str | None = None,
    state: str | None = None,
    zip_code: str | None = None,
    chair_type: str | None = None,
    dimensions: str | None = None,
    description: str | None = None,
    folder_name: str | None = None,
    hero_image: str | None = None,
    locations: Any = None,
    status: str = "draft",
    govdeals_url: str | None = None,
) -> dict:
    """Admin-created row for a lot that was never run through the pipeline."""
    if get(lot_id):
        raise ValueError(f"lot_id {lot_id} already exists")
    if status not in ALL_STATUSES:
        raise ValueError(f"invalid status: {status}")
    parsed_locations = parse_locations(locations)
    now = _now()
    # A row created straight into a sold status is an archive entry (the
    # operator back-filling a lot we already moved) — stamp it as sold now so
    # it sorts correctly in the showcase.
    sold_at = now if status in SOLD_STATUSES else None
    remaining = 0 if status in SOLD_STATUSES else quantity
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO inventory (
                lot_id, title, subtitle, description, city, state, zip_code, chair_type,
                dimensions, quantity_original, quantity_remaining, price_per_chair,
                folder_name, hero_image, locations, status, sold_at, govdeals_url,
                parsed_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(lot_id), title, subtitle, description, city, state, zip_code, chair_type,
                dimensions, quantity, remaining, price_per_chair, folder_name,
                hero_image, Jsonb(parsed_locations) if parsed_locations else None,
                status, sold_at, govdeals_url, now, now,
            ),
        )
        conn.commit()
    # Admin-created lots get their public slug too (migration 023), same as
    # pipeline-created ones; a slug failure never fails the insert.
    try:
        assign_slug(str(lot_id))
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("slug assignment failed for %s", lot_id)
    return get(lot_id)


# ───────────────────────────── inquiries ─────────────────────────────

# Site-tagged leads (platform / liquidator request-access forms) are not chair
# inquiries: no ZIP is asked for there, so none is required.
_NO_ZIP_LEAD_TAGS = ("[PLATFORM PAGE]", "[LIQUIDATORS PAGE]")
_inquiries_zip_ready: bool = False


def clean_zip(raw: str | None) -> str | None:
    """'85054', '85054-1234', ' 85054 ' -> '85054'; anything else -> None."""
    digits = re.sub(r"\D", "", raw or "")
    return digits[:5] if len(digits) >= 5 else None


def inquiries_have_zip_column() -> bool:
    """True once migration 035 (`inquiries.zip_code`) is applied. Only a
    positive answer is cached (same reasoning as has_slug_column): a pooler
    blip must not pin "no column" for the process lifetime."""
    global _inquiries_zip_ready
    if _inquiries_zip_ready:
        return True
    try:
        row = db.fetch_one(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'inquiries' AND column_name = 'zip_code' LIMIT 1"
        )
    except Exception:
        return False
    if row is not None:
        _inquiries_zip_ready = True
        return True
    return False


def create_inquiry(
    *,
    kind: str,
    name: str,
    email: str | None = None,
    phone: str | None = None,
    message: str | None = None,
    lot_id: str | None = None,
    quantity_interested: int | None = None,
    zip_code: str | None = None,
    attribution: dict | None = None,
    chair_type: str | None = None,
) -> dict:
    if kind not in ("buy", "sell"):
        raise ValueError("kind must be 'buy' or 'sell'")
    if not name or not name.strip():
        raise ValueError("name required")
    if not email and not phone:
        raise ValueError("email or phone required")
    message = (message or "").strip() or None
    zip5 = clean_zip(zip_code)
    tagged = bool(message) and message.startswith(_NO_ZIP_LEAD_TAGS)
    chair_type = (chair_type or "").strip() or None
    if chair_type and chair_type not in CHAIR_TYPES:
        raise ValueError("unknown chair type")
    if zip5 is None and not tagged:
        # A chair lead without a location cannot be routed (no lane, no
        # nearest lot). The site forms require it; the API enforces it.
        raise ValueError("5-digit ZIP code required")
    now = _now()
    cols = [
        "kind", "lot_id", "name", "email", "phone", "quantity_interested",
        "message", "status", "created_at",
    ]
    if zip5 and not inquiries_have_zip_column():
        # Migration 035 not applied yet: keep the ZIP in the message rather
        # than drop it on the floor.
        message = f"ZIP {zip5}" + (f"\n\n{message}" if message else "")
        zip5 = None
    if chair_type:
        # No column: the line rides on top of the message, so the lead ping
        # and the admin card show it as they are.
        message = f"Chair type: {chair_type}" + (f"\n\n{message}" if message else "")
    vals: list[Any] = [
        kind, str(lot_id) if lot_id else None, name.strip(),
        (email or "").strip() or None, (phone or "").strip() or None,
        quantity_interested, message, "new", now,
    ]
    if zip5:
        cols.append("zip_code")
        vals.append(zip5)
    # First-touch attribution (migration 022). Empty until applied — the
    # helper omits the columns when they are not there yet.
    extra_cols, extra_vals = attribution_mod.insert_columns("inquiries", attribution)
    cols += extra_cols
    vals += extra_vals
    placeholders = ", ".join(["%s"] * len(vals))
    with connect() as conn:
        cur = conn.execute(
            f"INSERT INTO inquiries ({', '.join(cols)}) "
            f"VALUES ({placeholders}) RETURNING id",
            tuple(vals),
        )
        inquiry_id = cur.fetchone()["id"]
        conn.commit()
    return get_inquiry(inquiry_id)


_inquiries_photos_ready: bool = False
_PHOTOS_LINE = "PHOTOS: "


def inquiries_have_photos_column() -> bool:
    """True once migration 035's `inquiries.photo_keys` exists. Positive answer cached only."""
    global _inquiries_photos_ready
    if _inquiries_photos_ready:
        return True
    try:
        row = db.fetch_one(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'inquiries' AND column_name = 'photo_keys' LIMIT 1"
        )
    except Exception:
        return False
    if row is not None:
        _inquiries_photos_ready = True
        return True
    return False


def inquiry_photo_keys(row: dict) -> list[str]:
    """Photo keys on an inquiry: the column when set, else the PHOTOS: lines
    the pre-migration fallback appended to `message`."""
    keys = list(row.get("photo_keys") or [])
    for line in (row.get("message") or "").splitlines():
        if line.startswith(_PHOTOS_LINE):
            keys += [k for k in line[len(_PHOTOS_LINE):].split() if k not in keys]
    return keys


def add_inquiry_photos(inquiry_id: int, keys: list[str]) -> dict | None:
    """Record uploaded photo keys on the inquiry (column, or folded into message)."""
    if not keys:
        return get_inquiry(inquiry_id)
    with connect() as conn:
        if inquiries_have_photos_column():
            conn.execute(
                "UPDATE inquiries SET photo_keys = COALESCE(photo_keys, '{}') || %s::text[] "
                "WHERE id = %s",
                (list(keys), int(inquiry_id)),
            )
        else:
            conn.execute(
                "UPDATE inquiries SET message = COALESCE(message, '') || %s WHERE id = %s",
                ("\n" + _PHOTOS_LINE + " ".join(keys), int(inquiry_id)),
            )
        conn.commit()
    return get_inquiry(inquiry_id)


def get_inquiry(inquiry_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM inquiries WHERE id = %s", (int(inquiry_id),)
        ).fetchone()
    return _row_to_dict(row)


def list_inquiries(status: str | None = None) -> list[dict]:
    if status:
        return db.fetch_all(
            "SELECT * FROM inquiries WHERE status = %s ORDER BY created_at DESC", (status,)
        )
    return db.fetch_all("SELECT * FROM inquiries ORDER BY created_at DESC")


def set_inquiry_status(inquiry_id: int, status: str) -> dict | None:
    if status not in ("new", "contacted", "closed"):
        raise ValueError(f"invalid status: {status}")
    with connect() as conn:
        conn.execute(
            "UPDATE inquiries SET status = %s WHERE id = %s",
            (status, int(inquiry_id)),
        )
        conn.commit()
    return get_inquiry(inquiry_id)


def link_inquiry(inquiry_id: int, lot_id: str | None) -> dict | None:
    with connect() as conn:
        conn.execute(
            "UPDATE inquiries SET lot_id = %s WHERE id = %s",
            (str(lot_id) if lot_id else None, int(inquiry_id)),
        )
        conn.commit()
    return get_inquiry(inquiry_id)


def delete_inquiry(inquiry_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM inquiries WHERE id = %s", (int(inquiry_id),)
        )
        conn.commit()
        return cur.rowcount > 0


# ───────────────────────────── subscribers ─────────────────────────────
# New-inventory alert signups (BLACKWHOLE-10). Distinct from `inquiries`
# (one-off contact) — a subscriber is a standing "ping me when chairs land"
# registration and the join surface for the CRM (BWCRM-26, match on
# email/phone). `unsubscribed` is the do-not-blast terminal state the future
# blast job filters on.

SUBSCRIBER_STATUSES = ("new", "contacted", "matched", "unsubscribed")
SUBSCRIBER_SOURCES = ("site_listings", "site_landing", "site_detail", "site_inquiry", "operator",
                      "site_updates", "freight_quote")
# `site_updates` = the one-field "early access" strip in the public footer: an email and nothing
# else. One row per address — a repeat (or a person who unsubscribed) gets their old row back.


def create_subscriber(
    *,
    name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    city: str | None = None,
    state: str | None = None,
    zip_code: str | None = None,
    quantity_wanted: int | None = None,
    use_case: str | None = None,
    chair_type: str | None = None,
    timeline: str | None = None,
    budget_per_chair: str | None = None,
    delivery: str | None = None,
    notes: str | None = None,
    source: str = "site_listings",
    attribution: dict | None = None,
) -> dict:
    if not (email or "").strip() and not (phone or "").strip():
        raise ValueError("email or phone required")
    if source not in SUBSCRIBER_SOURCES:
        raise ValueError(f"invalid source: {source}")
    # A ZIP gives the city and the state (offline table). A typed value is never replaced.
    if (zip_code or "").strip() and not ((city or "").strip() and (state or "").strip()):
        try:
            from .alerts import geo
            zc, zs = geo.zip_city_state(zip_code)
            city, state = (city or "").strip() or zc, (state or "").strip() or zs
        except Exception:  # noqa: BLE001 — a signup never fails on the lookup
            pass
    if source == "site_updates" and (email or "").strip():
        with connect() as conn:
            dup = conn.execute(
                "SELECT * FROM subscribers WHERE lower(email) = lower(%s) ORDER BY id LIMIT 1",
                (email.strip(),),
            ).fetchone()
        if dup:
            return {**_row_to_dict(dup), "duplicate": True}
    now = _now()
    # Server-side unsubscribe capability token (PRD §6): >=32 urlsafe bytes,
    # generated at insert so every subscriber has a working one-click unsubscribe
    # the moment the blast job can email them. The column only exists after
    # migration 002 — insert it when present, degrade gracefully before that
    # (the blast composer already handles a null token).
    token = generate_unsubscribe_token()
    has_token_col = _subscribers_has_unsub_token()

    cols = [
        "name", "email", "phone", "city", "state", "zip_code", "quantity_wanted",
        "use_case", "chair_type", "timeline", "budget_per_chair", "delivery",
        "notes", "source", "status", "created_at",
    ]
    vals = [
        (name or "").strip() or None,
        (email or "").strip() or None, (phone or "").strip() or None,
        (city or "").strip() or None, (state or "").strip() or None,
        (zip_code or "").strip() or None, quantity_wanted,
        (use_case or "").strip() or None, (chair_type or "").strip() or None,
        (timeline or "").strip() or None, (budget_per_chair or "").strip() or None,
        (delivery or "").strip() or None, (notes or "").strip() or None,
        source, "new", now,
    ]
    if has_token_col:
        cols.append("unsubscribe_token")
        vals.append(token)
    # First-touch attribution (migration 022) — omitted until the columns exist.
    extra_cols, extra_vals = attribution_mod.insert_columns("subscribers", attribution)
    cols += extra_cols
    vals += extra_vals

    placeholders = ", ".join(["%s"] * len(vals))
    with connect() as conn:
        cur = conn.execute(
            f"INSERT INTO subscribers ({', '.join(cols)}) "
            f"VALUES ({placeholders}) RETURNING id",
            tuple(vals),
        )
        subscriber_id = cur.fetchone()["id"]
        conn.commit()
    row = get_subscriber(subscriber_id)
    from . import quo_contacts
    quo_contacts.submit(row)   # background thread, dark without QUO_API_KEY, never raises
    return row


def subscribe_from_inquiry(inquiry: dict | None, attribution: dict | None = None) -> dict | None:
    """Put the buyer behind a BUY inquiry on the alert list.

    Carries name, email, phone, ZIP and chair count. Returns the new subscriber,
    or None when there is nothing to do: a sell lead, a platform-page lead, or a
    person already on the list (same email or same phone — this also keeps an
    unsubscribed person off it). Never raises: an inquiry must not fail because
    of the alert list.
    """
    try:
        if not inquiry or inquiry.get("kind") != "buy":
            return None
        if (inquiry.get("message") or "").startswith(_NO_ZIP_LEAD_TAGS):
            return None
        email = (inquiry.get("email") or "").strip() or None
        phone = (inquiry.get("phone") or "").strip() or None
        digits = re.sub(r"\D", "", phone or "")[-10:]
        if not email and not phone:
            return None
        with connect() as conn:
            dup = conn.execute(
                "SELECT id FROM subscribers WHERE (%s::text IS NOT NULL AND lower(email) = lower(%s::text)) "
                "OR (%s::text <> '' AND right(regexp_replace(coalesce(phone, ''), '\\D', '', 'g'), 10) = %s::text) "
                "LIMIT 1",
                (email, email, digits, digits),
            ).fetchone()
        if dup:
            return None
        lot = inquiry.get("lot_id")
        return create_subscriber(
            name=inquiry.get("name"), email=email, phone=phone,
            zip_code=clean_zip(inquiry.get("zip_code")),
            quantity_wanted=inquiry.get("quantity_interested"),
            notes=f"From inquiry #{inquiry.get('id')}" + (f" (lot {lot})" if lot else ""),
            source="site_inquiry", attribution=attribution,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[inventory] subscribe_from_inquiry failed for inquiry "
              f"{(inquiry or {}).get('id')}: {type(e).__name__}: {e}")
        return None


def generate_unsubscribe_token() -> str:
    """A urlsafe capability token for the unsubscribe link (>=32 bytes entropy)."""
    return secrets.token_urlsafe(32)


@lru_cache(maxsize=1)
def _subscribers_has_unsub_token() -> bool:
    """True if `subscribers.unsubscribe_token` exists (i.e. migration 002 applied).

    Cached: schema doesn't change under a running process (a migration + deploy
    restarts it). Any failure (no DB configured, table absent) => treat as absent
    so signup never breaks pre-migration.
    """
    try:
        row = db.fetch_one(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'subscribers' "
            "AND column_name = 'unsubscribe_token' LIMIT 1"
        )
        return row is not None
    except Exception:
        return False


def unsubscribe_by_token(token: str) -> bool:
    """Flip a subscriber to 'unsubscribed' by their capability token.

    Returns True if a row was updated. Idempotent-safe: re-unsubscribing an
    already-unsubscribed row still matches the token and returns True. Empty /
    unknown tokens match nothing and return False — the caller renders the same
    page either way (no oracle, PRD §6). Degrades to False if the token column
    doesn't exist yet (pre-migration 002).
    """
    token = (token or "").strip()
    if not token or not _subscribers_has_unsub_token():
        return False
    try:
        affected = db.execute(
            "UPDATE subscribers "
            "SET status = 'unsubscribed', unsubscribed_at = %s "
            "WHERE unsubscribe_token = %s",
            (_now(), token),
        )
    except Exception:
        return False
    return affected > 0


def get_subscriber(subscriber_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM subscribers WHERE id = %s", (int(subscriber_id),)
        ).fetchone()
    return _row_to_dict(row)


def list_subscribers(status: str | None = None) -> list[dict]:
    if status:
        return db.fetch_all(
            "SELECT * FROM subscribers WHERE status = %s ORDER BY created_at DESC", (status,)
        )
    return db.fetch_all("SELECT * FROM subscribers ORDER BY created_at DESC")


def set_subscriber_status(subscriber_id: int, status: str) -> dict | None:
    if status not in SUBSCRIBER_STATUSES:
        raise ValueError(f"invalid status: {status}")
    with connect() as conn:
        conn.execute(
            "UPDATE subscribers SET status = %s WHERE id = %s",
            (status, int(subscriber_id)),
        )
        conn.commit()
    return get_subscriber(subscriber_id)


def delete_subscriber(subscriber_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM subscribers WHERE id = %s", (int(subscriber_id),)
        )
        conn.commit()
        return cur.rowcount > 0
