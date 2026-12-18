"""Make the subscriber list complete: every chair-buyer site lead, each with a location.

    .venv/bin/python scripts/backfill_subscribers.py            # dry run (default)
    .venv/bin/python scripts/backfill_subscribers.py --apply    # insert + fill

(a) Inserts the buy inquiries and storefront freight quotes that are not on the
    list yet (same email, else same 10-digit phone = already there).
(b) Fills an empty city / state on an existing row from its ZIP.

Inserts and fills only: no delete, no overwrite. Skipped: sell leads,
platform / liquidator request-access leads, freight quotes marked junk or lost,
test addresses. Idempotent. Creates NO Quo contact: it prints the phones that
have none (read-only list call, only when `QUO_API_KEY` is set).
"""
from __future__ import annotations

import argparse
import os

os.environ["QUO_CONTACTS_ENABLED"] = "0"   # before any import: this script never writes to Quo

from automation import config  # noqa: E402,F401  (loads .env)
from automation import db, inventory, lead_funnel, quo_contacts  # noqa: E402
from automation.alerts import geo  # noqa: E402

LEADS_SQL = (
    "SELECT 'inquiry' AS kind, i.id, i.name, i.email, i.phone, i.zip_code, i.quantity_interested AS qty,"
    " i.lot_id, i.created_at FROM inquiries i WHERE i.kind = 'buy'"
    " AND (i.email IS NOT NULL OR i.phone IS NOT NULL)"
    " AND coalesce(i.message, '') NOT LIKE '[PLATFORM PAGE]%%'"
    " AND coalesce(i.message, '') NOT LIKE '[LIQUIDATORS PAGE]%%'"
    " UNION ALL"
    " SELECT 'freight quote', f.id, NULL, f.buyer_email, f.buyer_phone, f.dest_zip, f.quantity, f.lot_id, f.quoted_at"
    " FROM freight_quotes f WHERE f.source = 'storefront'"
    " AND (f.buyer_email IS NOT NULL OR f.buyer_phone IS NOT NULL)" + lead_funnel.NOT_JUNK +
    " ORDER BY created_at"
)


def _keys(row: dict) -> set[str]:
    e, d = (row.get("email") or "").strip().lower(), lead_funnel.digits10(row.get("phone"))
    return ({f"e:{e}"} if e else set()) | ({f"p:{d}"} if d else set())


def plan(leads: list[dict], subscribers: list[dict], lookup=geo.zip_city_state) -> tuple[list[dict], list[dict]]:
    """(rows to insert, location fills for existing rows). Pure: no DB, no network but `lookup`."""
    seen = set().union(*(_keys(s) for s in subscribers)) if subscribers else set()
    inserts = []
    for lead in leads:
        keys = _keys(lead)
        if not keys or keys & seen or lead_funnel.is_test_address(lead.get("email")):
            continue
        seen |= keys
        inserts.append({
            "name": lead.get("name"), "email": (lead.get("email") or "").strip() or None,
            "phone": (lead.get("phone") or "").strip() or None,
            "zip_code": inventory.clean_zip(lead.get("zip_code")), "quantity_wanted": lead.get("qty"),
            "source": "site_inquiry" if lead["kind"] == "inquiry" else "freight_quote",
            "notes": f"From {lead['kind']} #{lead['id']}" + (f" (lot {lead['lot_id']})" if lead.get("lot_id") else ""),
        })
    fills = []
    for s in subscribers:
        if not s.get("zip_code") or (s.get("city") and s.get("state")):
            continue
        city, state = lookup(s["zip_code"])
        fill = {k: v for k, v in (("city", city), ("state", state)) if v and not s.get(k)}
        if fill:
            fills.append({"id": s["id"], **fill})
    return inserts, fills


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="insert and fill (default: dry run)")
    args = ap.parse_args()

    count = "SELECT count(*) AS n, count(city) AS city, count(state) AS state, count(zip_code) AS zip FROM subscribers"
    before = db.fetch_one(count)
    subs = inventory.list_subscribers()
    inserts, fills = plan(db.fetch_all(LEADS_SQL), subs)
    print(f"before: {before}")
    print(f"{'APPLY' if args.apply else 'DRY RUN'}: {len(inserts)} to insert, {len(fills)} location fills")
    for r in inserts:
        city, state = geo.zip_city_state(r["zip_code"])
        print(f"  + {r['email'] or '':<34} {r['phone'] or '':<14} {city or '?'}, {state or '?'} {r['zip_code'] or '?'}"
              f" · qty {r['quantity_wanted']} · {r['source']} · {r['notes']}")
        if args.apply:
            inventory.create_subscriber(**r)
    for f in fills:
        print(f"  ~ subscriber #{f['id']}: " + ", ".join(f"{k} = {v}" for k, v in f.items() if k != "id"))
        if args.apply:
            db.execute("UPDATE subscribers SET city = coalesce(nullif(city, ''), %s),"
                       " state = coalesce(nullif(state, ''), %s) WHERE id = %s",
                       (f.get("city"), f.get("state"), f["id"]))
    no_zip = [s["id"] for s in subs if not s.get("zip_code")]
    print(f"no ZIP on file (cannot be filled): subscribers {no_zip}")
    print(f"after: {db.fetch_one(count)}")

    phones = sorted({p for p in (lead_funnel.e164(r.get("phone")) for r in subs + inserts) if p})
    if os.getenv("QUO_API_KEY"):
        try:
            in_quo = quo_contacts.existing_phones()
            phones = [p for p in phones if p not in in_quo]
        except Exception as e:  # noqa: BLE001
            print(f"Quo list not readable ({type(e).__name__}); every phone is listed.")
    print(f"phones with no Quo contact ({len(phones)}; none is created here): {', '.join(phones) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
