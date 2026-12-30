"""Push today's rival-listing snapshot to Supabase for the admin Competitors tab.

  .venv/bin/python scripts/push_competitors.py            # dry run: build it, print the counts
  .venv/bin/python scripts/push_competitors.py --apply    # upsert the day's row
  ... --out FILE                                          # also write the snapshot to a file

Reads the sweep's local files only (`MARKET_INTEL_HOME`, default ~/.blackwhole/market_intel):
  listings.json, raw/<day>.json, runs.jsonl and own.json = {"sellers": [...], "ids": [...]}, our own accounts
  and posts. A post seen under one of our names is remembered in own.json by its id (with --apply).
Refuses to push when the last good sweep is not from today, so an old day never looks fresh.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from automation import config  # noqa: E402,F401  (loads .env)
from automation import competitors as K  # noqa: E402


def _json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def last_good_day(home: Path) -> str | None:
    days = []
    path = home / "runs.jsonl"
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            run = json.loads(line)
        except ValueError:
            continue
        if run.get("ok") and run.get("day"):
            days.append(run["day"])
    return max(days, default=None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    home = Path(os.environ.get("MARKET_INTEL_HOME", Path.home() / ".blackwhole" / "market_intel"))
    today = datetime.now().strftime("%Y-%m-%d")
    day = last_good_day(home)
    if day != today:
        print(f"no good sweep today (last: {day}); nothing pushed", file=sys.stderr)
        return 1
    records = list(_json(home / "listings.json", {"listings": {}})["listings"].values())
    own = {"sellers": [], "ids": [], **_json(home / "own.json", {})}
    own["ids"] = sorted(set(own["ids"]) | {r["listing_id"] for r in records if K.is_ours(r, own["sellers"])})
    snap = K.build(records, day, raw=_json(home / "raw" / f"{day}.json", {}),
                   own_sellers=own["sellers"], own_ids=set(own["ids"]))
    body = json.dumps(snap)
    print(f"{day}: {len(snap['rows'])} rows, {len(body) // 1024} KB, {len(own['ids'])} own posts left out")
    print(" ", dict(Counter(r["market"] for r in snap["rows"]).most_common()))
    if args.out:
        Path(args.out).write_text(body)
    if not args.apply:
        print("dry run: add --apply to push")
        return 0
    if not K.table_ready():
        print("market_snapshots is missing: apply scripts/sql/044_market_snapshots.sql first", file=sys.stderr)
        return 2
    (home / "own.json").write_text(json.dumps(own, indent=1))
    K.save(snap)
    print("pushed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
