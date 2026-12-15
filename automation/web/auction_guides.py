"""The written guides at /auction-guides. One entry here + one template in
`templates/guides/{slug}.html`. Facts that can change (fees, pickup windows,
site rules) are stated as "check the lot's own terms"; every number on a guide
comes from our own sold records at render time."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Guide:
    slug: str
    title: str
    description: str
    published: str
    updated: str

    @property
    def path(self) -> str:
        return f"/auction-guides/{self.slug}"


GUIDES: tuple[Guide, ...] = (
    Guide("how-to-buy-at-government-auctions", "How to buy at a government surplus auction",
          "Find a lot, check it, set a maximum bid, pay and pick it up: each step, and the mistakes that cost money.",
          "2026-12-15", "2026-12-15"),
    Guide("how-to-set-a-maximum-bid", "How to set a maximum bid on a surplus lot",
          "Start from what similar lots sold for, subtract every cost, and stop there. With sold prices to start from and a worked example.",
          "2026-12-15", "2026-12-15"),
    Guide("buyers-premium-explained", "Buyer's premium, explained",
          "The fee on top of your winning bid: how it works, what it does to your real price, and where to find it.",
          "2026-12-15", "2026-12-15"),
    Guide("govdeals-alternatives", "GovDeals alternatives: other government auction sites",
          "Other sites where agencies sell surplus, how many live lots each one has in our feed today, and when to use each.",
          "2026-12-15", "2026-12-15"),
)
BY_SLUG = {g.slug: g for g in GUIDES}
