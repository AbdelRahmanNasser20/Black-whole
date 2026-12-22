"""Safety net for the reply webhook: read every connected inbox once (automation/reply_watcher.py).

  python scripts/reply_watch.py [--days 2] [--limit 50]

A longer `--days` is for the first run, or after an outage. Never sends an email.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from automation import config  # noqa: F401,E402  (loads .env)
from automation import reply_watcher  # noqa: E402

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=2)
    p.add_argument("--limit", type=int, default=50)
    args = p.parse_args()
    if not reply_watcher.inboxes():
        sys.exit("REPLY_INBOXES is empty: no inbox is connected")
    result = reply_watcher.sweep_all(args.days, args.limit)
    for inbox, counts in result.items():
        print(inbox, counts)
    sys.exit(1 if any(c.get("error") or c.get("errors") for c in result.values()) else 0)
