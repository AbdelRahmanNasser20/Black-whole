"""The Notion sink for `lead_crm`: one row per person in the operator's "Recent leads" list.

Every Notion name (property, option) is in this file and nowhere else. Another CRM = another file like this one.

Keys: NOTION_TOKEN (an internal integration the list is shared with) + NOTION_LEADS_DB_ID. Either unset = no sink.

Rules (the operator's, from the lead-sync skill):
  - One row per person: match on the last 10 digits of the phone, then on the email.
  - A row the operator works is his: `A - Hot` is never restaged, and a row whose Status he moved past
    "Needs reply" / "Contacted" keeps its Status, Tags and Next step. Dates and "Last contact" still move.
  - Never write an address or a code.
"""
from __future__ import annotations

import os
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import lead_crm

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
LOCAL = ZoneInfo("America/Phoenix")          # the list's dates are the operator's day
FOLLOW_UP_DAYS = 2
OURS = {None, "", "Needs reply", "Contacted"}   # Status values this sink set itself
HANDS_OFF = {"A - Hot"}
TEXTED_NOTE = "Quo: we texted a summary, the address and asked for a viewing date and time."


def _text(value: str | None) -> dict:
    return {"rich_text": [{"text": {"content": (value or "")[:1900]}}]}


def _plain(prop: dict | None) -> str:
    return "".join(x.get("plain_text") or "" for x in (prop or {}).get("rich_text") or [])


def _select(prop: dict | None) -> str | None:
    return ((prop or {}).get("select") or {}).get("name")


class NotionSink:
    def __init__(self, token: str, database_id: str, http=None):
        self.token, self.database_id = token, database_id
        self._http = http

    def _call(self, method: str, path: str, body: dict) -> dict:
        if self._http:
            return self._http(method, path, body)
        import requests
        r = requests.request(method, f"{API}{path}", json=body, timeout=15,
                             headers={"Authorization": f"Bearer {self.token}", "Notion-Version": VERSION})
        r.raise_for_status()
        return r.json()

    def _find(self, rec: dict) -> dict | None:
        for prop, kind, value in (("Phone", "phone_number", rec.get("phone")), ("Email", "email", rec.get("email"))):
            if not value:
                continue
            found = self._call("POST", f"/databases/{self.database_id}/query",
                               {"page_size": 1, "filter": {"property": prop, kind: {"contains": value}}})
            if found.get("results"):
                return found["results"][0]
        return None

    def _stage(self, rec: dict, day) -> dict:
        """Status, Tags, Next step, Follow up for this event."""
        if rec["event"] == "texted":
            free = f" They said {rec['free_day']}." if rec.get("free_day") else ""
            return {"Status": {"select": {"name": "Contacted"}},
                    "Tags": {"multi_select": [{"name": "Schedule viewing"}, {"name": "Waiting on them"}]},
                    "Next step": _text(f"Get the viewing date and time.{free}"),
                    "Follow up": {"date": {"start": (day + timedelta(days=FOLLOW_UP_DAYS)).isoformat()}}}
        return {"Status": {"select": {"name": "Needs reply"}},
                "Tags": {"multi_select": [{"name": "Waiting on us"}]},
                "Next step": _text("New lead. The confirmation text goes out by itself, 11 AM to 8 PM Eastern."),
                "Follow up": {"date": {"start": day.isoformat()}}}

    def upsert(self, rec: dict) -> str:
        day = rec["at"].astimezone(LOCAL).date()
        stamp = f"{day:%m-%d}"
        line = f"{stamp} {lead_crm.describe(rec)}"
        page = self._find(rec)
        moving = {"Last activity": {"date": {"start": day.isoformat()}}}
        if rec["event"] == "texted":
            moving["Last contact"] = _text(f"{stamp} · Quo message from us")
        if page:
            props = page.get("properties") or {}
            old = _plain(props.get("Summary"))
            add = f"{stamp} {TEXTED_NOTE}" if rec["event"] == "texted" else line
            if add not in old:
                moving["Summary"] = _text(f"{old} -> {add}" if old else add)
            if _select(props.get("Prospect")) not in HANDS_OFF and _select(props.get("Status")) in OURS:
                moving.update(self._stage(rec, day))
            self._call("PATCH", f"/pages/{page['id']}", {"properties": moving})
            return page["id"]
        new = {
            "Name": {"title": [{"text": {"content": rec.get("name") or "Facebook lead"}}]},
            "Side": {"select": {"name": "Seller" if rec.get("side") == "seller" else "Buyer"}},
            "Source": {"select": {"name": "Facebook Page" if rec.get("source") == "facebook_form" else "Site inquiry"}},
            "Last message": _text(line),
            "Summary": _text(line + (f" -> {stamp} {TEXTED_NOTE}" if rec["event"] == "texted" else "")),
            **moving, **self._stage(rec, day),
        }
        if rec.get("phone"):
            new["Phone"] = {"phone_number": rec["phone"]}
        if rec.get("email"):
            new["Email"] = {"email": rec["email"]}
        if rec.get("chairs"):
            new["Chairs"] = {"number": rec["chairs"]}
        if rec.get("place") or rec.get("zip_code"):
            new["Location"] = _text(" ".join(x for x in (rec.get("place"), rec.get("zip_code")) if x))
        if rec.get("link"):
            new["Link"] = {"url": rec["link"]}
        if rec.get("interest"):
            new["Interested in"] = {"multi_select": [{"name": rec["interest"]}]}
        made = self._call("POST", "/pages", {"parent": {"database_id": self.database_id}, "properties": new})
        return made.get("id") or ""


def from_env() -> NotionSink | None:
    token, database_id = (os.getenv("NOTION_TOKEN") or "").strip(), (os.getenv("NOTION_LEADS_DB_ID") or "").strip()
    return NotionSink(token, database_id) if token and database_id else None
