#!/usr/bin/env python3
"""Read-only check of the Meta lead-form setup. Prints no token and no lead data.

  .venv/bin/python scripts/meta_leads_check.py

Reads META_PAGE_TOKEN (else FB_PAGE_TOKEN) from the environment or `.env`. GET calls only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

NEED = ("leads_retrieval", "pages_manage_ads", "pages_show_list", "pages_read_engagement", "pages_manage_metadata")


def _load_env() -> None:
    env = Path(__file__).resolve().parent.parent / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in ("META_PAGE_TOKEN", "FB_PAGE_TOKEN", "META_APP_SECRET", "META_LEADS_VERIFY_TOKEN"):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main() -> int:
    _load_env()
    if not os.getenv("META_PAGE_TOKEN") and os.getenv("FB_PAGE_TOKEN"):
        os.environ["META_PAGE_TOKEN"] = os.environ["FB_PAGE_TOKEN"]
        print("note: META_PAGE_TOKEN is not set; checking FB_PAGE_TOKEN in its place")
    from automation import meta_leads as ml
    if not ml.enabled():
        print("NEXT STEP: set META_PAGE_TOKEN (runbook step 2). Nothing to check yet.")
        return 1
    print(f"META_APP_SECRET set: {'yes' if ml.app_secret() else 'NO'}   "
          f"META_LEADS_VERIFY_TOKEN set: {'yes' if ml.verify_token() else 'NO'}")
    nxt = None
    try:
        info = ml._get("debug_token", input_token=ml.page_token()).get("data") or {}
    except ml.GraphError as e:
        print(f"token: Meta refused it ({e})")
        print("NEXT STEP: make a new Page token (runbook step 2).")
        return 1
    scopes = set(info.get("scopes") or [])
    missing = [s for s in NEED if s not in scopes]
    print(f"token: type {info.get('type')}, app \"{info.get('application')}\", valid {info.get('is_valid')}, "
          f"expires {'never' if not info.get('expires_at') else info.get('expires_at')}")
    print(f"scopes present: {', '.join(sorted(scopes)) or 'none'}")
    print(f"scopes MISSING: {', '.join(missing) or 'none'}")
    if info.get("type") != "PAGE" or not info.get("is_valid"):
        nxt = "make a new long-lived PAGE token (runbook step 2)."
    elif missing:
        nxt = f"add {', '.join(missing)} to the app and make a new Page token (runbook steps 1-2)."
    try:
        forms = ml._get("me/leadgen_forms", fields="name,status,leads_count", limit=50).get("data") or []
        print(f"lead forms visible: {len(forms)}")
        for f in forms:
            print(f"  - {f.get('name')} [{f.get('status')}] leads: {f.get('leads_count', '?')}")
    except ml.GraphError as e:
        print(f"lead forms: Meta refused ({e.message})")
        nxt = nxt or "add leads_retrieval + pages_manage_ads and make a new Page token (runbook steps 1-2)."
    try:
        apps = ml._get("me/subscribed_apps").get("data") or []
        fields = sorted({f for a in apps for f in (a.get("subscribed_fields") or [])})
        print(f"apps subscribed to the Page: {', '.join(str(a.get('name')) for a in apps) or 'none'}")
        print(f"subscribed fields: {', '.join(fields) or 'none'}")
        if "leadgen" not in fields:
            nxt = nxt or "subscribe the Page to the app for the field leadgen (runbook step 4)."
    except ml.GraphError as e:
        print(f"subscribed apps: Meta refused ({e.message})")
    if not nxt and not (ml.app_secret() and ml.verify_token()):
        nxt = "set META_APP_SECRET and META_LEADS_VERIFY_TOKEN in Render (runbook step 5)."
    print(f"NEXT STEP: {nxt or 'none. Send a test lead with the Lead Ads Testing Tool (runbook step 7).'}")
    return 0 if not nxt else 1


if __name__ == "__main__":
    raise SystemExit(main())
