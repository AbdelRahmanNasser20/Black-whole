"""lead_crm: one neutral record, swappable sinks. The Notion sink is driven through a fake HTTP call."""
from datetime import datetime, timezone

import pytest

from automation import lead_confirm as lc
from automation import lead_crm
from automation import lead_crm_notion as ln

NOW = datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc)          # 3 PM in Phoenix
MSG = ("[FB LEAD FORM] Columbus form\nWhat are the chairs for?: Church / congregation\nWhen do you need them?: 3 month\n"
       "Delivery or pickup?: I can pick up locally\nHow many chairs? (e.g. 200): 200\n"
       "When are you free to see the chairs? (any day and time works): Saturday\n"
       "Inbox URL: https://business.facebook.com/latest/123?nav_ref=thread_view_by_psid\nAd: Facebook\nleadgen:9")
LEAD = {"id": "41", "kind": "buy", "name": "Pat  Example", "phone": "+1 (380) 555-0100", "email": "P@Example.com",
        "zip_code": "43004", "quantity_interested": 200, "message": MSG}


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(lc, "_spots", lambda: [{"address": "1 Example Way", "zip": "43215", "interest": "Columbus oval-back"}])
    monkeypatch.setattr(lc, "_place", lambda z: "Blacklick OH")
    monkeypatch.delenv("LEAD_CRM_SINKS", raising=False)


def test_the_record_has_no_crm_words_in_it():
    rec = lead_crm.record(LEAD, "new", NOW)
    assert rec == {"key": "inquiry:41", "event": "new", "at": NOW, "name": "Pat Example", "phone": "3805550100",
                   "email": "p@example.com", "zip_code": "43004", "place": "Blacklick OH", "chairs": 200,
                   "side": "buyer", "source": "facebook_form", "use": "Church / congregation", "needed": "3 month",
                   "fulfilment": "I can pick up locally", "free_day": "Saturday", "interest": "Columbus oval-back",
                   "link": "https://business.facebook.com/latest/123?nav_ref=thread_view_by_psid"}
    assert lead_crm.describe(rec) == ("Facebook form: 200 chairs, for church / congregation, needed in 3 month, "
                                      "i can pick up locally, free Saturday")


def test_no_sink_is_named_so_nothing_runs(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "t")
    monkeypatch.setenv("NOTION_LEADS_DB_ID", "d")
    assert lead_crm.sinks() == [] and lead_crm.push(LEAD, "new", NOW) == 0


def test_a_named_sink_without_its_keys_is_off(monkeypatch):
    monkeypatch.setenv("LEAD_CRM_SINKS", "notion")
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    assert lead_crm.sinks() == []


def test_another_crm_is_one_registered_class_and_a_broken_one_stops_nothing(monkeypatch):
    got = []

    class Other:
        def upsert(self, rec):
            got.append(rec["key"])

    class Broken:
        def upsert(self, rec):
            raise RuntimeError("down")

    monkeypatch.setitem(lead_crm._FACTORIES, "other", Other)
    monkeypatch.setitem(lead_crm._FACTORIES, "broken", Broken)
    monkeypatch.setenv("LEAD_CRM_SINKS", "broken, other, unknown")
    assert lead_crm.push(LEAD, "texted", NOW) == 1 and got == ["inquiry:41"]
    assert lead_crm.push(LEAD, "not an event", NOW) == 0


class Http:
    def __init__(self, found=None):
        self.found, self.calls = found, []

    def __call__(self, method, path, body):
        self.calls.append((method, path, body))
        if path.endswith("/query"):
            return {"results": [self.found] if self.found else []}
        return {"id": "new-page"}


def page(status=None, prospect=None, summary=""):
    return {"id": "p1", "properties": {"Status": {"select": {"name": status} if status else None},
                                       "Prospect": {"select": {"name": prospect} if prospect else None},
                                       "Summary": {"rich_text": [{"plain_text": summary}] if summary else []}}}


def test_notion_makes_one_row_for_a_new_lead():
    http = Http()
    assert ln.NotionSink("t", "db", http).upsert(lead_crm.record(LEAD, "new", NOW)) == "new-page"
    method, path, body = http.calls[-1]
    p = body["properties"]
    assert (method, path, body["parent"]) == ("POST", "/pages", {"database_id": "db"})
    assert http.calls[0][2]["filter"] == {"property": "Phone", "phone_number": {"contains": "3805550100"}}
    assert p["Name"]["title"][0]["text"]["content"] == "Pat Example" and p["Phone"] == {"phone_number": "3805550100"}
    assert p["Chairs"] == {"number": 200} and p["Source"]["select"]["name"] == "Facebook Page"
    assert p["Status"]["select"]["name"] == "Needs reply" and p["Tags"]["multi_select"] == [{"name": "Waiting on us"}]
    assert p["Last activity"] == {"date": {"start": "2026-12-31"}} and p["Follow up"] == {"date": {"start": "2026-12-31"}}
    assert p["Location"]["rich_text"][0]["text"]["content"] == "Blacklick OH 43004"
    assert p["Interested in"] == {"multi_select": [{"name": "Columbus oval-back"}]}
    assert p["Link"] == {"url": "https://business.facebook.com/latest/123?nav_ref=thread_view_by_psid"}


def test_notion_moves_its_own_row_after_the_text():
    http = Http(page("Needs reply", summary="12-31 Facebook form: 200 chairs"))
    ln.NotionSink("t", "db", http).upsert(lead_crm.record(LEAD, "texted", NOW))
    method, path, body = http.calls[-1]
    p = body["properties"]
    assert (method, path) == ("PATCH", "/pages/p1")
    assert p["Status"]["select"]["name"] == "Contacted" and p["Follow up"] == {"date": {"start": "2027-01-02"}}
    assert p["Last contact"]["rich_text"][0]["text"]["content"] == "12-31 · Quo message from us"
    assert p["Summary"]["rich_text"][0]["text"]["content"].endswith("-> 12-31 " + ln.TEXTED_NOTE)
    assert "They said Saturday." in p["Next step"]["rich_text"][0]["text"]["content"]


@pytest.mark.parametrize("status,prospect", [("Negotiation", None), ("Contacted", "A - Hot"), ("Talking", "B - Warm")])
def test_notion_never_restages_a_row_the_operator_works(status, prospect):
    http = Http(page(status, prospect))
    ln.NotionSink("t", "db", http).upsert(lead_crm.record(LEAD, "texted", NOW))
    p = http.calls[-1][2]["properties"]
    assert not {"Status", "Tags", "Next step", "Follow up"} & set(p) and "Last contact" in p and "Last activity" in p


def test_notion_falls_back_to_the_email_and_never_writes_an_address():
    http = Http()
    rec = lead_crm.record({**LEAD, "phone": None}, "new", NOW)
    ln.NotionSink("t", "db", http).upsert(rec)
    assert http.calls[0][2]["filter"] == {"property": "Email", "email": {"contains": "p@example.com"}}
    assert "Example Way" not in str(http.calls)


def test_a_stored_meta_lead_is_pushed_as_new(monkeypatch):
    from automation import meta_leads as ml
    seen = []
    monkeypatch.setattr(lead_crm, "push", lambda lead, event, now=None: seen.append((lead, event)))
    ml._to_crm({"id": 41}, {"leadgen_id": "9", "name": "Pat Example", "phone": "3805550100", "email": "p@example.com",
                            "zip_code": "43004", "quantity": 200, "form_name": "Columbus form", "answers": []})
    lead, event = seen[0]
    assert event == "new" and lead["id"] == "41" and lead["quantity_interested"] == 200
    assert lead["message"].startswith("[FB LEAD FORM] Columbus form") and lead["message"].endswith("leadgen:9")
