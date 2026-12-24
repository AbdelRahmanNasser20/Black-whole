"""Public fact sheet of our chairs: `GET /chairs.md`.

One plain-text page an agent (or a person) reads before it messages a buyer.
It is a live view of `inventory`, never a second store: fix a fact on the
admin Inventory tab and this page follows.

Pure module: no DB, no network. The text is an allow-list. It never holds
`storage_note`, `pickup_address`, the seller, contact fields, or a raw lot id
(a GovDeals id leads back to the auction).
"""
from __future__ import annotations

from . import templates
from .lot_urls import public_path
from .site_chat import HOURS, OWNED_STATUSES, _money, _short, clip

UNKNOWN = "not recorded"
NOTE = "Please note:"       # a description line that starts so is the lot's special handling


def _listing_text(row: dict) -> str:
    """The operator's usual listing template, filled with the live facts."""
    return templates.fb_description(
        location="", chair_type="", quantity=f"{int(row['quantity_remaining']):,}",
        dimensions=clip(row.get("dimensions")), description_text=str(row.get("description") or ""),
        city=clip(row.get("city"), 60), state=clip(row.get("state"), 20)).strip()


def _lot(row: dict, base_url: str) -> str:
    place = ", ".join(p for p in (clip(row.get("city"), 60), clip(row.get("state"), 20)) if p)
    weight = row.get("chair_weight_lb")
    notes = [ln.strip()[len(NOTE):].strip() for ln in str(row.get("description") or "").splitlines()
             if ln.strip().startswith(NOTE)]
    facts = (
        ("Location", place),
        ("Quantity left", f"{int(row['quantity_remaining']):,}"),
        ("Price per chair", _money(row.get("price_per_chair"))),
        ("Special handling", " ".join(notes) or "none"),
        ("Look", clip(row.get("subtitle"))),
        ("Frame", clip(row.get("chair_frame"))),
        ("Dimensions", clip(row.get("dimensions"))),
        ("Weight per chair", f"{float(weight):g} lb" if weight else None),
        ("Photos and page", f"{base_url}{public_path(row)}"),
    )
    title = _short(clip(row.get("title"), 120)) or "Chairs"
    return "\n".join([f"## {title} ({place or UNKNOWN})", "",
                      *(f"- {k}: {v or UNKNOWN}" for k, v in facts),
                      "", "Listing text:", "", "```", _listing_text(row), "```"])


RULES = (
    f'If a fact says "{UNKNOWN}", do not guess. Say that we will check.',
    "Prices are firm. Use the price shown, never ask for a best offer, and do not offer a lower price.",
    "Minimum order is 100 chairs. 50 can be considered: ask the owner. A lot's own minimum wins.",
    "Follow the lot's special handling line.",
    "Do not promise a pickup time, a delivery date or a freight price. Freight is extra: ask for the ZIP code and get a quote.",
    "Address, lot in stock: give the exact street address, no approval needed. A unit number is OK. "
    "It is not on this page: read `pickup_address` on the admin Inventory tab. If it is blank, ask the owner.",
    "Address, lot not in stock yet: give the city or area only, never the full address.",
    "Never send a gate, entry or dock-door code.",
    f"Viewing hours: {HOURS}.",
)


def render(rows: list[dict], base_url: str) -> str:
    """`rows` are `inventory.list_catalog_feed()` rows. Lots we hold come first;
    a lot we have not won yet (`active_bid`) is listed apart, never as stock."""
    live = sorted((r for r in rows if not r.get("fake_sold_out")),
                  key=lambda r: -int(r["quantity_remaining"]))
    owned = [r for r in live if r.get("status") in OWNED_STATUSES]
    coming = [r for r in live if r.get("status") == "active_bid"]
    total = sum(int(r["quantity_remaining"]) for r in owned)
    parts = ["# Black Whole: our chairs",
             "Live from our inventory.",
             "## Rules for messages\n\n" + "\n".join(f"- {r}" for r in RULES),
             f"# In stock: {total:,} chairs, lots: {len(owned)}",
             *(_lot(r, base_url) for r in owned)]
    if coming:
        parts += ["# Not in stock yet", *(_lot(r, base_url) for r in coming)]
    return "\n\n".join(parts) + "\n"
