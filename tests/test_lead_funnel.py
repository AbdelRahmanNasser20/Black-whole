"""Buyer funnel: every lead -> CRM contact + subscriber; the customers merge."""
from automation import lead_funnel as lf


class FakeStore:
    def __init__(self, leads=(), platform=(), on_list=()):
        self.leads, self.platform, self.listed = list(leads), list(platform), set(on_list)
        self.contacts, self.subs, self.marked = [], [], []

    def new_leads(self):
        return self.leads

    def upsert_contact(self, lead, key):
        self.contacts.append((lead["id"], key))

    def platform_contacts(self):
        return self.platform

    def mark_platform_contact(self, url):
        self.marked.append(url)

    def on_list(self, email, digits):
        return 7 if (email in self.listed or digits in self.listed) else None

    def link_subscriber(self, sub_id, key, consent_at):
        self.linked = getattr(self, "linked", []) + [(sub_id, key, consent_at)]

    def add_subscriber(self, row, *, source, notes, key):
        self.subs.append((row.get("email") or row.get("phone"), source, notes, key))


def freight(**kw):
    base = {"id": "f23", "source": "freight", "name": None, "email": "b@x.com", "phone": "(951) 203-3185",
            "zip_code": "92307", "quantity_interested": 250, "lot_id": "L9", "message": None}
    base.update(kw)
    return base


def test_freight_quote_becomes_contact_and_subscriber():
    s = FakeStore([freight()])
    assert lf.run_pass(s) == {"contacts": 1, "subscribers": 1, "errors": 0}
    assert s.contacts == [("f23", "sms:+19512033185")]
    assert s.subs == [("b@x.com", "freight_quote", "From freight quote #23 (lot L9)", "sms:+19512033185")]


def test_person_already_on_list_is_linked_not_added_again():
    s = FakeStore([freight(sms_consent_at="2026-12-03")], on_list={"9512033185"})
    assert lf.run_pass(s)["subscribers"] == 0 and len(s.contacts) == 1
    assert s.linked == [(7, "sms:+19512033185", "2026-12-03")]


def test_new_leads_sql_is_valid_before_migration_039(monkeypatch):
    seen = []
    monkeypatch.setattr(lf, "consent_ready", lambda: False)
    monkeypatch.setattr(lf.db, "fetch_all", lambda sql, params=None: seen.append(sql) or [])
    assert lf.Store().new_leads() == []
    for sql in seen:
        assert ".NULL" not in sql and "NULL::timestamptz AS sms_consent_at" in sql
    monkeypatch.setattr(lf, "consent_ready", lambda: True)
    lf.Store().new_leads()
    assert "i.sms_consent_at AS sms_consent_at" in seen[2] and "f.sms_consent_at AS sms_consent_at" in seen[3]


def test_freight_quote_is_a_subscriber_source():
    from automation import inventory
    assert "freight_quote" in inventory.SUBSCRIBER_SOURCES


def test_e164_is_strict():
    assert lf.e164("(951) 203-3185") == "+19512033185" and lf.e164("1 951 203 3185") == "+19512033185"
    assert lf.e164("+44 7911 123456") is None and lf.e164("480-555-1234 x12") is None


def test_platform_contact_is_subscribed_once_and_marked():
    c = {"thread_url": "sms:+16025550100", "name": "Tony", "email": None, "phone": "+16025550100",
         "account_id": "craigslist_main"}
    s = FakeStore(platform=[c])
    assert lf.run_pass(s)["subscribers"] == 1
    assert s.subs[0][1] == "operator" and s.marked == ["sms:+16025550100"]


def test_one_bad_lead_does_not_stop_the_pass():
    class Boom(FakeStore):
        def upsert_contact(self, lead, key):
            if lead["id"] == "1":
                raise RuntimeError("db")
            super().upsert_contact(lead, key)
    s = Boom([freight(id="1", source="form"), freight()])
    rep = lf.run_pass(s)
    assert rep["errors"] == 1 and rep["contacts"] == 1


def test_consent_values():
    assert lf.gave_consent({"sms_consent": True}) and lf.gave_consent({"sms_consent": "on"})
    assert not lf.gave_consent({}) and not lf.gave_consent({"sms_consent": False})
    assert lf.record_consent("contacts; drop", 1) is False


def test_merge_joins_subscriber_to_contact_by_phone(monkeypatch):
    monkeypatch.setattr(lf, "_point", lambda p: (1.0, 2.0))
    contacts = [{"thread_url": "sms:+19512033185", "platform": "sms", "account_id": "site_form", "name": None,
                 "phone": "+19512033185", "email": None, "zip_code": "92307", "quantity": 250,
                 "pipeline_stage": "new", "last_msg_at": "2026-12-03", "created_at": "2026-12-01"}]
    subs = [{"id": 21, "name": "James", "email": "b@x.com", "phone": "(951) 203-3185", "status": "new",
             "source": "freight_quote", "quantity_wanted": 250, "created_at": "2026-12-03"},
            {"id": 22, "name": "Ann", "email": "ann@x.com", "phone": None, "status": "active",
             "source": "site_updates", "created_at": "2026-11-01"}]
    rows = lf.merge_customers(contacts, subs)
    assert len(rows) == 2
    james = rows[0]
    assert james["name"] == "James" and james["email"] == "b@x.com" and james["in_crm"] and james["subscriber"] == "new"
    assert james["source"] == "site" and (james["lat"], james["lon"]) == (1.0, 2.0)
    assert rows[1]["name"] == "Ann" and rows[1]["in_crm"] is False


def test_merge_joins_an_email_only_subscriber_to_a_contact_with_phone_and_email(monkeypatch):
    monkeypatch.setattr(lf, "_point", lambda p: (None, None))
    contacts = [{"thread_url": "sms:+14805551234", "platform": "sms", "account_id": "site_form", "name": "Pat",
                 "phone": "+14805551234", "email": "pat@x.com", "created_at": "2026-12-01"}]
    subs = [{"id": 5, "name": "Pat", "email": "PAT@x.com", "phone": None, "status": "new", "source": "site_updates",
             "created_at": "2026-12-02"}]
    rows = lf.merge_customers(contacts, subs)
    assert len(rows) == 1 and rows[0]["in_crm"] and rows[0]["subscriber"] == "new"
