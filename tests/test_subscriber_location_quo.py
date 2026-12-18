"""Every site sign-up = one subscriber with a location + a Quo contact (no DB, no network)."""
import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import inventory, lead_funnel, quo_contacts
from automation.alerts import geo


class _Conn:
    """Answers the duplicate lookup with `existing` and records every statement."""
    def __init__(self, existing, log):
        self.existing, self.log = existing, log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.log.append((sql, params))
        conn = self

        class Cur:
            def fetchone(self):
                return conn.existing if sql.lstrip().startswith("SELECT") else {"id": 42}
        return Cur()

    def commit(self):
        pass


@pytest.fixture()
def store(monkeypatch):
    log, queued = [], []
    box = {"existing": None}
    monkeypatch.setattr(inventory, "connect", lambda: _Conn(box["existing"], log))
    monkeypatch.setattr(inventory, "_subscribers_has_unsub_token", lambda: False)
    monkeypatch.setattr(inventory, "get_subscriber", lambda i: {"id": i, "phone": "9512033185"})
    monkeypatch.setattr(geo, "zip_city_state", lambda z: ("Apple Valley", "CA") if z == "92307" else (None, None))
    monkeypatch.setattr(quo_contacts, "submit", queued.append)
    box["log"], box["queued"] = log, queued
    return box


def _insert(log):
    return [(s, p) for s, p in log if s.startswith("INSERT INTO subscribers")]


# ───────── ZIP → city + state ─────────

def test_zip_fills_city_and_state_on_a_new_row(store):
    inventory.create_subscriber(email="b@x.com", zip_code="92307", source="freight_quote")
    (sql, params), = _insert(store["log"])
    cols = sql[sql.index("(") + 1:sql.index(")")].split(", ")
    row = dict(zip(cols, params))
    assert (row["city"], row["state"], row["zip_code"]) == ("Apple Valley", "CA", "92307")
    assert store["queued"] == [{"id": 42, "phone": "9512033185"}]   # the Quo hook gets the new row


def test_a_typed_city_is_never_replaced(store):
    inventory.create_subscriber(email="b@x.com", city="Hesperia", zip_code="92307")
    row = dict(zip(*[(s[s.index("(") + 1:s.index(")")].split(", "), p) for s, p in _insert(store["log"])][0]))
    assert (row["city"], row["state"]) == ("Hesperia", "CA")


def test_unknown_zip_or_failed_lookup_still_saves(store, monkeypatch):
    inventory.create_subscriber(email="b@x.com", zip_code="00000")
    monkeypatch.setattr(geo, "zip_city_state", lambda z: 1 / 0)
    inventory.create_subscriber(email="c@x.com", zip_code="92307")
    assert len(_insert(store["log"])) == 2


def test_zip_city_state_without_pgeocode(monkeypatch):
    monkeypatch.setattr(geo, "_pgeocode_us", lambda: None)
    assert geo.zip_city_state("92307") == (None, None) and geo.zip_city_state("abc") == (None, None)


# ───────── junk, lost and test leads ─────────

def test_funnel_skips_junk_lost_and_test_addresses(monkeypatch):
    from automation import freight_log
    seen = []
    rows = [{"id": "f11", "email": "sales-tab-test@example.com", "created_at": 1},
            {"id": "f19", "email": "real@buyer.org", "created_at": 2}]
    monkeypatch.setattr(lead_funnel, "consent_ready", lambda: False)
    monkeypatch.setattr(freight_log, "schema_ready", lambda: True)
    monkeypatch.setattr(lead_funnel.db, "fetch_all",
                        lambda sql, params=None: seen.append(sql) or (rows if "freight_quotes" in sql else []))
    assert [r["id"] for r in lead_funnel.Store().new_leads()] == ["f19"]
    assert "NOT IN ('junk', 'lost')" in seen[1]
    monkeypatch.setattr(freight_log, "schema_ready", lambda: False)   # before migration 021: no status column
    lead_funnel.Store().new_leads()
    assert "junk" not in seen[3]


# ───────── backfill plan ─────────

def _backfill():
    spec = importlib.util.spec_from_file_location("backfill_subscribers", Path("scripts/backfill_subscribers.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_backfill_plan_inserts_missing_people_once_and_fills_location(monkeypatch):
    monkeypatch.delenv("QUO_CONTACTS_ENABLED", raising=False)
    bf = _backfill()
    assert quo_contacts.enabled() is False          # the script switches the Quo hook off
    subs = [{"id": 1, "email": "On@List.com", "phone": None, "zip_code": "92307", "city": None, "state": None},
            {"id": 2, "email": None, "phone": "+1 480 781 7507", "zip_code": None, "city": None, "state": None},
            {"id": 3, "email": "c@x.com", "phone": None, "zip_code": "92307", "city": "Hesperia", "state": "CA"}]
    leads = [{"kind": "inquiry", "id": 5, "name": "A", "email": "on@list.com", "phone": None, "zip_code": None,
              "qty": 10, "lot_id": None},
             {"kind": "freight quote", "id": 20, "name": None, "email": "new@x.com", "phone": "7737428070",
              "zip_code": "60827", "qty": 150, "lot_id": "L1"},
             {"kind": "freight quote", "id": 21, "name": None, "email": "new@x.com", "phone": "7737428070",
              "zip_code": "60827", "qty": 200, "lot_id": "L2"},
             {"kind": "freight quote", "id": 22, "name": None, "email": "other@x.com", "phone": "(480) 781-7507",
              "zip_code": "85054", "qty": 9, "lot_id": None},
             {"kind": "freight quote", "id": 11, "name": None, "email": "t@example.com", "phone": None,
              "zip_code": "30033", "qty": 50, "lot_id": None}]
    inserts, fills = bf.plan(leads, subs, lookup=lambda z: ("Apple Valley", "CA"))
    assert [(r["email"], r["quantity_wanted"], r["source"], r["notes"]) for r in inserts] == [
        ("new@x.com", 150, "freight_quote", "From freight quote #20 (lot L1)")]
    assert fills == [{"id": 1, "city": "Apple Valley", "state": "CA"}]


# ───────── Quo contact hook ─────────

SUB = {"id": 9, "name": "James Schwartz", "email": "j@x.com", "phone": "(951) 203-3185", "city": "Apple Valley",
       "state": "CA", "zip_code": "92307", "quantity_wanted": 250, "source": "freight_quote"}


class FakeQuo:
    def __init__(self, phones=(), fail=None):
        self.calls, self.phones, self.fail = [], list(phones), fail

    def __call__(self, method, url, body=None):
        self.calls.append((method, url, body))
        if self.fail == method:
            raise OSError("quo is down")
        if method == "GET" and "pageToken" not in url:
            return {"data": [], "nextPageToken": "p2"}
        if method == "GET":
            return {"data": [{"defaultFields": {"phoneNumbers": [{"value": p}]}} for p in self.phones]}
        return {"data": {"id": "new"}}


def test_quo_hook_is_dark_without_a_key(monkeypatch):
    monkeypatch.delenv("QUO_API_KEY", raising=False)
    http = FakeQuo()
    assert quo_contacts.create_for(SUB, http) == "off" and quo_contacts.submit(SUB) is False and http.calls == []
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.setenv("QUO_CONTACTS_ENABLED", "0")
    assert quo_contacts.create_for(SUB, http) == "off" and http.calls == []


def test_quo_contact_is_created_with_name_phone_email_and_note(monkeypatch):
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.delenv("QUO_CONTACTS_ENABLED", raising=False)
    http = FakeQuo(phones=["+14045550100"])
    assert quo_contacts.create_for(SUB, http) == "created"
    method, url, body = http.calls[-1]
    assert [c[0] for c in http.calls] == ["GET", "GET", "POST"] and url.endswith("/v1/contacts")
    assert body == {"defaultFields": {
        "firstName": "James", "lastName": "Schwartz",
        "role": "Buyer · 250 chairs · Apple Valley CA 92307 · src site freight quote",
        "phoneNumbers": [{"name": "Phone", "value": "+19512033185"}],
        "emails": [{"name": "Email", "value": "j@x.com"}]}}
    nameless = quo_contacts.payload({"phone": "x"}, "+19512033185")["defaultFields"]
    assert (nameless["firstName"], nameless["lastName"], nameless["role"]) == ("Chair buyer", "(951)", "Buyer")


def test_quo_phone_already_there_or_no_phone_is_skipped(monkeypatch):
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.delenv("QUO_CONTACTS_ENABLED", raising=False)
    http = FakeQuo(phones=["+1 (951) 203-3185"])
    assert quo_contacts.create_for(SUB, http) == "exists"
    assert quo_contacts.create_for({**SUB, "phone": "+44 7911 123456"}, http) == "no_phone"
    assert quo_contacts.create_for({**SUB, "phone": None}, http) == "no_phone"
    assert all(c[0] == "GET" for c in http.calls)


@pytest.mark.parametrize("fail", ["GET", "POST"])
def test_quo_hook_never_raises_and_never_creates_blind(monkeypatch, fail):
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.delenv("QUO_CONTACTS_ENABLED", raising=False)
    http = FakeQuo(fail=fail)
    assert quo_contacts.create_for(SUB, http) == "failed"
    if fail == "GET":
        assert all(c[0] == "GET" for c in http.calls)     # list unreadable -> nothing is created
    assert quo_contacts.create_for(None, http) in ("failed", "no_phone")


def test_submit_runs_off_thread_and_swallows_errors(monkeypatch):
    monkeypatch.setenv("QUO_API_KEY", "k")
    monkeypatch.delenv("QUO_CONTACTS_ENABLED", raising=False)
    jobs = []

    class Pool:
        def submit(self, fn, *a):
            jobs.append((fn, a))
    monkeypatch.setattr(quo_contacts, "_pool", Pool())
    assert quo_contacts.submit(SUB) is True and jobs == [(quo_contacts.create_for, (SUB,))]
    assert quo_contacts.submit({"phone": None}) is False and quo_contacts.submit(None) is False

    class Broken:
        def submit(self, *a):
            raise RuntimeError("pool is closed")
    monkeypatch.setattr(quo_contacts, "_pool", Broken())
    assert quo_contacts.submit(SUB) is False


def test_quo_contacts_module_never_texts():
    src = Path("automation/quo_contacts.py").read_text()
    assert "/messages" not in src and "/calls" not in src


# ───────── admin: location on the list ─────────

def test_subscribers_api_returns_location(monkeypatch):
    import importlib
    web_app = importlib.import_module("automation.web.app")
    from automation.web import auth as auth_svc, readcache
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    monkeypatch.setattr(web_app.inventory, "list_subscribers", lambda status=None: [dict(SUB, status="new")])
    item = TestClient(web_app.app).get("/api/subscribers").json()["items"][0]
    assert (item["city"], item["state"], item["zip_code"]) == ("Apple Valley", "CA", "92307")
    readcache.invalidate_all()
    auth_svc.reset_caches()


def test_subscriber_card_shows_city_state_zip():
    js = Path("automation/web/static/admin/subscribers.js").read_text()
    assert "['City', q.city], ['State', q.state], ['ZIP', q.zip_code]" in js and "locationHtml(q)" in js
