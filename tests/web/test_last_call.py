"""Last Call (/deals/last-call): every tracked lot that ended cheap.

Guards: the paid gate is on the server (anonymous and free = the fixed preview,
pro and the admin session = the history); the preview takes no filter and no
page; the public policy is in every read; "no bids" is zero bids only; a price
is shown only for a confirmed USD sale; a non-USD amount never gets a "$";
both answers are private, no-store. DB-free.
"""
import importlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import db
from automation.web import auth as auth_svc
from automation.web import (edge_cache, last_call, last_call_routes, lot_pages, platform_auth,
                            platform_finds, public_deals, scrape_guard)
from deals.auction_comps import CompResult

app_mod = importlib.import_module("automation.web.app")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
ME = "11111111-1111-1111-1111-111111111111"
ROW_KEYS = {"kind", "source", "source_name", "lot_key", "title", "canonical_category", "city", "state",
            "lat", "lng", "closed_at", "opening_bid", "final_price", "currency", "bid_count",
            "comp_value", "comp_count", "pct_of_comp", "viewer_url", "url", "photo_url"}


def comp(value=1000.0, comps=20, damaged=False, p25=None, p75=None):
    return CompResult(comp_count=comps, comp_value=value, unit_value=value, p25=p25 or value * 0.8,
                      p75=p75 or value * 1.2, quantity=1, damaged=damaged, score=90, cost=0.0)


def no_bid(n, *, days=0, state="TX", opening=50.0, currency="USD", title=None, cat="vehicles"):
    return last_call._row("no_bid", source="govdeals", key=f"{n}/2/3", title=title or f"Lot {n}",
                          category=cat, city="Austin", state=state, lat=30.2, lng=-97.7,
                          closed=NOW - timedelta(days=days), opening=opening, currency=currency,
                          photo="https://webassets.lqdt1.com/assets/photos/1/a.jpg")


def cheap(n, *, days=0, final=100.0, value=1000.0):
    return last_call._row("sold_cheap", source="govdeals", key=f"{n}/9/1", title=f"2018 Ford Transit {n}",
                          category="vehicles", city="Mesa", state="AZ", lat=33.4, lng=-111.8,
                          closed=NOW - timedelta(days=days), opening=25.0, final=final, comp=comp(value))


def memo(rows=None, sql_total=100):
    rows = rows if rows is not None else [cheap(900, days=1), no_bid(901, days=2)]
    preview = last_call._sorted([no_bid(i, days=i) for i in range(10)], "newest")
    return {"rows": rows, "preview": preview, "sql_total": sql_total,
            "counts": {"no_bid": sql_total + 1, "sold_cheap": 1, "total": sql_total + 2,
                       "confirmed_sales": 5, "compared": 3, "since": "2026-07-05"},
            "as_of": NOW.isoformat()}


class FakeConn:
    """Answers the two page statements: the rows and the bounded count."""
    def __init__(self, rows=(), count=0, log=None):
        self.rows, self.count, self.log = list(rows), count, log if log is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.log.append((sql, list(params)))
        conn = self

        class Cur:
            def fetchall(_):
                return conn.rows if sql.startswith("SELECT site") else []

            def fetchone(_):
                return {"n": conn.count, "since": None}
        return Cur()


def dl(n, *, days=0, currency="USD", opening=40.0):
    return {"site": "govdeals", "native_id": f"{n}/7/1", "title": f"Pallet of parts {n}",
            "canonical_category": "other", "city": "Waco", "state": "TX", "lat": 31.5, "lng": -97.1,
            "closed_at": NOW - timedelta(days=days), "opening_bid": opening, "currency_code": currency,
            "hero_image_url": None}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "hunter2-but-much-longer")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret")
    monkeypatch.delenv("PLATFORM_BILLING_ENABLED", raising=False)
    monkeypatch.delenv("PLATFORM_STRIPE_PRICE_ID", raising=False)
    auth_svc.reset_caches()
    scrape_guard.reset()
    last_call.clear_cache()
    monkeypatch.setattr(last_call, "snapshot", lambda: memo())
    monkeypatch.setattr(lot_pages, "show_photos", lambda signed_in: True)
    monkeypatch.setattr(platform_auth, "maybe_user", lambda request: None)

    def no_db(*a, **k):
        raise AssertionError("this request must not read the database")
    monkeypatch.setattr(db, "connect", no_db)
    yield
    auth_svc.reset_caches()
    last_call.clear_cache()


@pytest.fixture
def client():
    return TestClient(app_mod.app)


def as_user(monkeypatch, plan):
    monkeypatch.setattr(platform_auth, "maybe_user", lambda request: {"user_id": ME, "plan": "ignored"})
    monkeypatch.setattr(platform_finds, "saved_plan", lambda uid: (plan, 3))


def open_db(monkeypatch, rows=(), count=0):
    log = []
    monkeypatch.setattr(db, "connect", lambda *a, **k: FakeConn(rows, count, log))
    return log


# ── the gate ─────────────────────────────────────────────────────────────────

def test_anonymous_gets_the_fixed_preview_and_the_true_totals(client):
    r = client.get("/deals/api/last-call")
    body = r.json()
    assert r.status_code == 200 and body["access"] == "preview"
    assert len(body["rows"]) == last_call.PREVIEW == 10
    assert body["total"] == 102 and body["counts"]["sold_cheap"] == 1
    assert body["pages"] == 1 and body["upgrade"] == {"price": "$5/month", "billing_live": False, "signed_in": False}


def test_free_plan_gets_the_preview(client, monkeypatch):
    as_user(monkeypatch, "free")
    body = client.get("/deals/api/last-call?q=ford&page=3").json()
    assert body["access"] == "preview" and body["upgrade"]["signed_in"] is True


def test_pro_plan_gets_the_history(client, monkeypatch):
    as_user(monkeypatch, "pro")
    open_db(monkeypatch, [dl(1), dl(2, days=3)], count=2)
    body = client.get("/deals/api/last-call?state=tx&per_page=50").json()
    assert body["access"] == "full" and "upgrade" not in body
    assert body["per_page"] == 50 and body["total"] == 2 + 1          # 2 from SQL + the TX memo row
    assert [r["lot_key"] for r in body["rows"]] == ["1/7/1", "901/2/3", "2/7/1"]   # newest close first


def test_admin_session_gets_the_history(client, monkeypatch):
    open_db(monkeypatch, [dl(1)], count=1)
    client.cookies.set(auth_svc.SESSION_COOKIE, auth_svc.issue_session_token())
    assert client.get("/deals/api/last-call").json()["access"] == "full"


def test_a_forged_admin_cookie_and_a_client_flag_open_nothing(client):
    client.cookies.set(auth_svc.SESSION_COOKIE, "not-a-token")
    body = client.get("/deals/api/last-call?plan=pro&access=full", headers={"X-Plan": "pro"}).json()
    assert body["access"] == "preview"


def test_a_failed_plan_lookup_reads_as_the_preview(client, monkeypatch):
    def boom(request):
        raise RuntimeError("db down")
    monkeypatch.setattr(platform_auth, "maybe_user", boom)
    assert client.get("/deals/api/last-call").json()["access"] == "preview"


def test_the_preview_cannot_be_paged_or_filtered(client):
    # db.connect raises in this fixture: the preview never reaches the database.
    base = client.get("/deals/api/last-call").json()
    for qs in ("page=2", "page=40&per_page=100", "q=forklift", "state=TX&category=vehicles",
               "sort=cheapest", "kind=sold_cheap&sort=discount", "closed_from=2026-08-01&closed_to=2026-08-02",
               "near=85001&radius=50", "min_price=1&max_price=5"):
        body = client.get("/deals/api/last-call?" + qs).json()
        assert body == base, qs


def test_both_answers_are_private_and_never_edge_cached(client, monkeypatch):
    assert "/deals/api/last-call" not in edge_cache.PATHS
    assert client.get("/deals/api/last-call").headers["cache-control"] == "private, no-store"
    as_user(monkeypatch, "pro")
    open_db(monkeypatch)
    r = client.get("/deals/api/last-call")
    assert r.json()["access"] == "full" and r.headers["cache-control"] == "private, no-store"


def test_the_json_is_rate_limited_and_closed_to_crawlers(client):
    assert scrape_guard.is_json("/deals/api/last-call") and scrape_guard.is_guarded("/deals/api/last-call")
    assert client.get("/deals/api/last-call").headers["x-robots-tag"] == scrape_guard.ROBOTS_TAG
    for path in ("/robots.txt", "/platform/robots.txt"):
        assert "Disallow: /deals/api/" in client.get(path).text


def test_a_failed_read_is_a_503_never_a_500(client, monkeypatch):
    as_user(monkeypatch, "pro")

    def boom(*a, **k):
        raise RuntimeError("statement timeout")
    monkeypatch.setattr(last_call, "fetch_page", boom)
    r = client.get("/deals/api/last-call")
    assert r.status_code == 503 and r.json() == {"detail": "last_call_unavailable"}
    assert r.headers["cache-control"] == "private, no-store"


def test_photos_follow_the_site_setting(client, monkeypatch):
    assert client.get("/deals/api/last-call").json()["rows"][0]["photo_url"]
    monkeypatch.setattr(lot_pages, "show_photos", lambda signed_in: False)
    assert all("photo_url" not in r for r in client.get("/deals/api/last-call").json()["rows"])


# ── policy and honesty in the read model ─────────────────────────────────────

def test_the_deal_lots_half_is_no_bid_only_under_the_public_policy():
    where, args = last_call.build_where(last_call.clean_filters(q="ford", state="tx", site="GovDeals"))
    assert "outcome_complete IS TRUE AND outcome = 'no_bid'" in where
    assert "COALESCE(final_bid_count, bid_count) = 0" in where           # zero bids, never "few"
    assert "la.bid_count > 0" in where                                   # the site's close record wins
    for tbl in ("tracked_lots", "auction_favorites", "deal_list_items"):
        assert f"FROM {tbl}" in where                                    # operator picks stay hidden
    assert args == ["\\mford", "TX", "govdeals"]                          # bound, never formatted in


def test_the_archive_half_reads_through_the_sold_page_policy(monkeypatch):
    seen = []

    class Conn(FakeConn):
        def execute(self, sql, params=()):
            seen.append((sql, list(params)))
            return super().execute(sql, params)

        def cursor(self):
            raise AssertionError("no sale to score")
    monkeypatch.setattr(db, "connect", lambda *a, **k: Conn())
    monkeypatch.setattr(last_call.deals_sources, "lots", lambda status: [])
    out = last_call.compute()
    archive = [(s, p) for s, p in seen if "FROM lot_archive WHERE" in s]
    assert len(archive) == 2
    for sql, params in archive:
        assert "currency = %s" in sql and "USD" in params                # one currency
        assert "FROM tracked_lots" in sql and "FROM auction_favorites" in sql and "FROM deal_list_items" in sql
        assert "seller" not in sql
    assert "outcome = 'sold' AND final_price > 0" in archive[0][0]       # a confirmed sale, nothing else
    assert "bid_count = 0" in archive[1][0]
    assert out["rows"] == [] and out["counts"]["sold_cheap"] == 0


def test_a_snapshot_lot_is_no_bid_only_at_zero_bids():
    base = {"source": "gsa", "source_lot_id": "A1", "title": "Desk", "canonical_category": None,
            "city": "Reno", "state": "NV", "lat": 39.5, "lng": -119.8, "end_utc": NOW,
            "current_bid": 10.0, "url": "https://www.gsaauctions.gov/x", "viewer_url": "/deals/lot/x",
            "photo_url": None}
    assert last_call._from_snapshot({**base, "outcome": "no_bid", "bid_count": 0})["kind"] == "no_bid"
    for bids, outcome in ((1, "sold"), (None, None), (None, "no_bid"), (1, "no_bid")):
        assert last_call._from_snapshot({**base, "outcome": outcome, "bid_count": bids}) is None


def test_only_the_allow_listed_keys_leave_and_no_private_field():
    for row in (no_bid(1), cheap(2), last_call._from_deal_lot({**dl(3), "seller": "City of X", "high_bidder": 9,
                                                              "archived_hero_url": "https://r2.dev/x.jpg"})):
        assert set(row) == ROW_KEYS
    assert "r2.dev" not in str(last_call._from_deal_lot({**dl(3), "hero_image_url": "https://pub.r2.dev/x.jpg"}))


def test_an_unconfirmed_final_price_is_never_shown():
    # A no-bid lot has no final price even when a caller hands one in (deal_lots.final_bid is not a sale).
    row = last_call._row("no_bid", source="govdeals", key="1/2/3", title="x", category=None, city=None,
                         state=None, lat=None, lng=None, closed=NOW, opening=10.0, final=10.0, comp=comp())
    assert row["final_price"] is None and row["comp_value"] is None and row["pct_of_comp"] is None
    assert "final_bid" not in last_call._COLS                            # the SQL half never reads it


def test_sold_cheap_needs_a_strong_agreeing_comp_at_or_under_the_share():
    assert last_call.SHARE == 0.5
    assert last_call.is_cheap(500.0, comp(1000.0))
    assert not last_call.is_cheap(501.0, comp(1000.0))                   # over the share
    assert not last_call.is_cheap(100.0, None)                           # no comp = not in this kind
    assert not last_call.is_cheap(100.0, comp(1000.0, comps=7))          # weak evidence
    assert not last_call.is_cheap(100.0, comp(1000.0, damaged=True))     # damage explains the price
    assert not last_call.is_cheap(100.0, comp(1000.0, p25=200.0, p75=2000.0))   # the comps disagree
    assert cheap(1, final=100.0, value=1000.0)["pct_of_comp"] == 10


def test_score_sold_compares_with_other_closed_sales_and_never_with_itself():
    sold = [{"source": "govdeals", "lot_key": "1/1/1", "title": "2018 Ford Transit Cargo Van",
             "canonical_category": "vehicles", "final_price": 500.0},
            {"source": "govdeals", "lot_key": "2/1/1", "title": "Dell Laptops",      # names no item
             "canonical_category": "computers_electronics", "final_price": 5.0}]
    sales = [{"site": "govdeals", "native_id": f"{n}/5/1", "title": "2018 Ford Transit Cargo Van",
              "canonical_category": "vehicles", "final_bid": 5000.0 + n, "age_days": 10.0} for n in range(10, 20)]
    own = {"site": "govdeals", "native_id": "1/1/1", "title": "2018 Ford Transit Cargo Van",
           "canonical_category": "vehicles", "final_bid": 1.0, "age_days": 1.0}

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, sql, params):
            assert "outcome IN ('sold', 'low_bid')" in sql and "currency_code = 'USD'" in sql
            return iter([own] + sales)

    class Conn:
        def cursor(self):
            return Cur()
    got = last_call.score_sold(Conn(), sold)
    assert set(got) == {0} and got[0].comp_count == 10                   # its own $1 row is not a comp
    assert got[0].comp_value > 5000 and last_call.is_cheap(500.0, got[0])


def test_a_non_usd_lot_keeps_its_code_and_never_joins_a_dollar_filter():
    cad = no_bid(5, currency="CAD", opening=5.0)
    unknown = no_bid(6, currency=None, opening=5.0)
    assert cad["currency"] == "CAD" and unknown["currency"] is None
    priced = last_call.clean_filters(max_price=100)
    assert last_call.filter_rows([cad, unknown, no_bid(7, opening=5.0)], priced) == [no_bid(7, opening=5.0)]
    assert last_call.filter_rows([cad], last_call.clean_filters(sort="cheapest")) == []
    where, args = last_call.build_where(priced)
    assert "currency_code = %s" in where and "USD" in args
    js = Path("automation/web/static/deals/last_call.js").read_text()
    assert "currency === 'USD' ? '$' + n : `${currency} ${n}`" in js     # "$" for US dollars only
    assert "if (v == null || !currency) return null" in js               # no currency on file, no price
    assert "fmt.money" not in js                                         # the shared formatter always writes "$"


# ── filters, sort, page ──────────────────────────────────────────────────────

def test_filters_in_memory_mirror_the_sql_ones():
    rows = [cheap(1, days=1), no_bid(2, days=2, state="TX"), no_bid(3, days=40, state="AZ", title="Forklift")]
    f = last_call.clean_filters
    assert [r["lot_key"] for r in last_call.filter_rows(rows, f(kind="sold_cheap"))] == ["1/9/1"]
    assert [r["lot_key"] for r in last_call.filter_rows(rows, f(q="FORK"))] == ["3/2/3"]
    assert [r["lot_key"] for r in last_call.filter_rows(rows, f(state="tx"))] == ["2/2/3"]
    recent = f(closed_from=date(2026, 12, 1), closed_to=date(2026, 12, 9))
    assert [r["lot_key"] for r in last_call.filter_rows(rows, recent)] == ["1/9/1", "2/2/3"]
    where, args = last_call.build_where(recent)
    assert "closed_at >= %s" in where and "closed_at < %s" in where and args[-1] == date(2026, 12, 10)
    assert last_call.filter_rows(rows, f(), origin=(33.4, -111.8, 50)) == [rows[0]]


def test_sorts_and_the_discount_order_lists_sold_lots_only(monkeypatch):
    rows = [cheap(1, days=5, final=400.0), cheap(2, days=1, final=100.0), no_bid(3, days=0, opening=5.0)]
    assert [r["lot_key"][0] for r in last_call._sorted(rows, "newest")] == ["3", "2", "1"]
    assert [r["lot_key"][0] for r in last_call._sorted(rows, "cheapest")] == ["3", "2", "1"]
    assert last_call.clean_filters(sort="discount")["kind"] == "sold_cheap"
    assert last_call.clean_filters(sort="drop table", kind="x") == last_call.clean_filters()
    monkeypatch.setattr(last_call, "snapshot", lambda: memo(rows))
    out = last_call.fetch_page(last_call.clean_filters(sort="discount"))        # db.connect raises: no SQL
    assert [r["pct_of_comp"] for r in out["rows"]] == [10, 40]


def test_page_depth_is_capped_and_a_long_count_stops_at_the_cap(monkeypatch):
    assert last_call.clamp_page(999, 100) == (100, 100) and last_call.clamp_page("x", 7) == (1, 25)
    log = open_db(monkeypatch, [dl(1)], count=last_call.MAX_ROWS + 1)
    out = last_call.fetch_page(last_call.clean_filters(q="lot"), page=2, per_page=25)
    assert out["total"] == last_call.MAX_ROWS and out["total_capped"] is True
    rows_sql, rows_args = log[1]
    assert rows_args[-1] == 50                                           # top page x per_page, merged with the memo
    assert "LIMIT %s) s" in log[2][0] and log[2][1][-1] == last_call.MAX_ROWS + 1
    assert "statement_timeout" in log[0][0]


def test_an_unfiltered_total_comes_from_the_memo_and_a_row_is_never_listed_twice(monkeypatch):
    same = last_call._from_deal_lot(dl(1))
    monkeypatch.setattr(last_call, "snapshot", lambda: memo([same], sql_total=500))
    log = open_db(monkeypatch, [dl(1)], count=0)
    out = last_call.fetch_page(last_call.clean_filters())
    assert out["total"] == 501 and len(log) == 2                         # no count statement
    assert [r["lot_key"] for r in out["rows"]] == ["1/7/1"]


def test_a_place_that_does_not_resolve_answers_nothing(monkeypatch):
    origin = {"label": "nowhere", "radius": 100.0, "lat": None, "lng": None, "resolved": False}
    out = last_call.fetch_page(last_call.clean_filters(), origin=origin)        # db.connect raises: no SQL
    assert out["rows"] == [] and out["total"] == 0 and out["near"]["resolved"] is False


def test_a_cold_memo_answers_at_once(monkeypatch):
    monkeypatch.setattr(last_call, "snapshot", lambda: None)
    assert last_call.preview() == {"access": "preview", "rows": [], "total": None, "counts": None,
                                   "as_of": None, "page": 1, "pages": 1, "per_page": 10, "warming": True}
    open_db(monkeypatch, [dl(1)], count=1)
    out = last_call.fetch_page(last_call.clean_filters())
    assert out["sold_cheap_ready"] is False and len(out["rows"]) == 1


def test_snapshot_never_blocks_and_a_failed_read_backs_off(monkeypatch):
    monkeypatch.undo()                                                   # the real snapshot()
    last_call.clear_cache()
    calls = []

    def compute():
        calls.append(1)
        raise RuntimeError("db down")
    monkeypatch.setattr(last_call, "compute", compute)
    assert last_call.snapshot() is None
    for t in [t for t in __import__("threading").enumerate() if t.name == "last-call"]:
        t.join(5)
    assert last_call.snapshot() is None and len(calls) == 1              # inside the back-off: no second read
    monkeypatch.setenv("LAST_CALL_ENABLED", "0")
    last_call.clear_cache()
    assert last_call.snapshot() is None and len(calls) == 1
    last_call.clear_cache()


def test_the_index_migration_matches_the_no_bid_predicate():
    sql = Path("scripts/sql/041_deal_lots_no_bid_closed_index.sql").read_text()
    assert "WHERE outcome_complete IS TRUE AND outcome = 'no_bid'" in sql
    assert last_call.NO_BID_SQL.startswith("outcome_complete IS TRUE AND outcome = 'no_bid' ")
    assert "(closed_at DESC NULLS LAST, native_id)" in sql
    assert last_call._order("newest") == "ORDER BY closed_at DESC NULLS LAST, native_id"


# ── the page ─────────────────────────────────────────────────────────────────

def test_the_page_shows_the_upgrade_panel_to_a_visitor(client):
    r = client.get("/deals/last-call")
    html = r.text
    assert r.status_code == 200 and 'data-access="preview"' in html
    assert "$5/month" in html and 'href="/platform/signup"' in html
    assert 'id="lc-subscribe"' not in html                               # billing is dark: no Subscribe button
    assert '<fieldset class="lc-controls-set" id="lc-controls-set" disabled' in html
    assert 'content="index,follow"' in html and "/deals/last-call</" not in html
    assert '<link rel="canonical" href="' in html and "/static/deals/last_call.js" in html
    assert "102</strong> lots" in html                                   # the true total, from the memo
    assert "cache-control" not in r.headers
    assert 'content="noindex,follow"' in client.get("/deals/last-call?view=table").text


def test_the_subscribe_button_shows_only_when_billing_is_live(client, monkeypatch):
    monkeypatch.setenv("PLATFORM_BILLING_ENABLED", "1")
    monkeypatch.setenv("PLATFORM_STRIPE_PRICE_ID", "price_test")
    html = client.get("/deals/last-call").text
    assert 'id="lc-subscribe"' in html and "Subscribe — $5/month" in html
    assert "/platform/api/subscribe" in html


def test_the_page_opens_the_controls_for_a_pro_user(client, monkeypatch):
    as_user(monkeypatch, "pro")
    r = client.get("/deals/last-call")
    assert 'data-access="full"' in r.text and 'id="lc-upgrade"' not in r.text
    assert '<fieldset class="lc-controls-set" id="lc-controls-set">' in r.text
    assert r.headers["cache-control"] == "private, no-store"


def test_a_free_user_is_sent_to_the_plan_not_to_sign_in(client, monkeypatch):
    as_user(monkeypatch, "free")
    html = client.get("/deals/last-call").text
    assert 'data-access="preview"' in html and 'href="/platform#pricing"' in html


def test_last_call_is_linked_from_the_feed_and_the_landing(client, monkeypatch):
    from automation.web import host_split
    assert host_split.is_platform_path("/deals/last-call") and host_split.is_platform_path("/deals/api/last-call")
    assert '<a href="/deals/last-call">Last Call</a>' in client.get("/deals").text
    landing = client.get("/platform").text
    assert 'href="/deals/last-call"' in landing and "Last Call" in landing
    from automation.web import deal_sitemap
    assert "/deals/last-call" in deal_sitemap.STATIC_PATHS


def test_the_page_script_reuses_the_feed_renderers_and_holds_no_gate():
    js = Path("automation/web/static/deals/last_call.js").read_text()
    assert "import {renderPager, mountMap} from './views.js'" in js
    assert "if (!FULL) return '/deals/api/last-call';" in js             # a preview page sends no filter
    assert "stars.js" not in js                                          # one module instance rule: not imported here


def test_last_call_keyword_is_the_live_feed_rule():
    f = last_call.clean_filters(q="stack chairs -cover")
    where, args = last_call.build_where(f)
    assert where.count("title ~* %s") == 2 and "COALESCE(title, '') !~* %s" in where and "ILIKE" not in where
    assert ["\\mstack", "\\mchair", "\\mcover"] == [a for a in args if isinstance(a, str) and a.startswith("\\m")]
    rows = [{"title": "Lot of 50 Black stackable chairs"}, {"title": "Stack chair covers"}, {"title": "Wheelchair stack"}]
    assert last_call.filter_rows(rows, f) == rows[:1]
    assert last_call.filter_rows(rows, last_call.clean_filters(q="-cover")) == rows
