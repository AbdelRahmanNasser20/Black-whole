"""Public fact sheet of our chairs: `GET /chairs.md`.

One plain-text page an agent (or a person) reads before it messages a buyer.
It is a live view of `inventory`, never a second store: fix a fact on the
admin Inventory tab and this page follows.

Pure module: no DB, no network. The text is an allow-list. It never holds
`storage_note`, `pickup_address`, the seller, contact fields, or a raw lot id
(a GovDeals id leads back to the auction).
"""
from __future__ import annotations

from .lot_urls import public_path
from .site_chat import HOURS, OWNED_STATUSES, _money, _short, clip

UNKNOWN = "not recorded"


def _lot(row: dict, base_url: str) -> str:
    place = ", ".join(p for p in (clip(row.get("city"), 60), clip(row.get("state"), 20)) if p)
    weight = row.get("chair_weight_lb")
    facts = (
        ("Location", place),
        ("Quantity left", f"{int(row['quantity_remaining']):,}"),
        ("Price per chair", _money(row.get("price_per_chair"))),
        ("Look", clip(row.get("subtitle"))),
        ("Frame", clip(row.get("chair_frame"))),
        ("Dimensions", clip(row.get("dimensions"))),
        ("Weight per chair", f"{float(weight):g} lb" if weight else None),
        ("Condition and details", clip(row.get("description"), 2000)),
        ("Photos and page", f"{base_url}{public_path(row)}"),
    )
    title = _short(clip(row.get("title"), 120)) or "Chairs"
    return "\n".join([f"## {title} ({place or UNKNOWN})", "",
                      *(f"- {k}: {v or UNKNOWN}" for k, v in facts)])


RULES = (
    f'If a fact says "{UNKNOWN}", do not guess. Say that we will check.',
    "Use the price shown. Do not offer a lower price; ask the owner first.",
    "Do not promise a pickup time, a delivery date or a freight price. Freight is extra and quoted to the ZIP code.",
    "In stock: a buyer may get the street address. It is not on this page; ask the owner. Never send a gate code.",
    "Not in stock yet: give the city only.",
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
