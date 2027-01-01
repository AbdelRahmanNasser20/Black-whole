"""Run the seller price check by hand (automation/seller_check.py).

  .venv/bin/python scripts/seller_check.py 27 19            # these inquiries: save + print, no Telegram
  .venv/bin/python scripts/seller_check.py --text "200 gold banquet chairs, want $8 each" --qty 200 [--zip 85054]
                                                            # a lead from a text or Messenger: print only
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import competitors, config, inventory, seller_check as sc  # noqa: E402,F401
from automation.alerts import geo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*", type=int)
    ap.add_argument("--text")
    ap.add_argument("--qty", type=int)
    ap.add_argument("--zip")
    a = ap.parse_args()
    if not a.ids and not a.text:
        ap.error("give inquiry ids or --text")
    if a.text:
        row = {"id": 0, "message": a.text, "quantity_interested": a.qty}
        rows = ((competitors.latest() or {}).get("payload") or {}).get("rows") or []
        _show(row, sc.check(row, rows=rows, state=geo.zip_city_state(a.zip)[1]))
    for i in a.ids:
        row = inventory.get_inquiry(i)
        if row is None or row.get("kind") != "sell":
            print(f"#{i}: not a sell inquiry")
            continue
        _show(row, sc.run(row, notify=False))
        if not sc.column_ready():
            print("  NOT SAVED: apply scripts/sql/046_inquiry_price_check.sql first")
    return 0


def _show(row: dict, result: dict) -> None:
    print(sc.alert_text(row, result) if result["offer"] else f"#{row['id']}: not a chair offer")
    for c in result.get("listings") or []:
        print(f"  {c['condition']:6} ${c['price']:<7g} {c['title'][:60]}  {c['url']}")
    print()


if __name__ == "__main__":
    sys.exit(main())
