"""Competitors tab: snapshot builder, GET /api/market/competitors, upload script, and the page's own rules (node). DB-free."""
import importlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation import competitors as K
from automation.web import auth as auth_svc
from automation.web import readcache
from automation.web.app import app

ADMIN = Path("automation/web/static/admin")
DAY = "2026-12-29"


@pytest.fixture(autouse=True)
def _no_auth(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    auth_svc.reset_caches()
    readcache.invalidate_all()
    yield
    auth_svc.reset_caches()


def rec(i, **kw):
    return {"listing_id": str(i), "title": f"Banquet chairs {i}", "source": "fb", "quantity": 100, "price_per_chair": 20.0,
            "chair_type": "banquet", "place": "Mesa, AZ", "city": "Mesa", "search_city": "Phoenix, AZ", "seller_hint": "Rival",
            "url": f"https://example.com/{i}", "photo": "https://img.example.com/a.jpg", "first_seen": "2026-12-01T00:00:00+00:00",
            "price_history": [{"d": "2026-12-01", "p": 20.0}], **kw}


def ids(snap):
    return [r["id"] for r in snap["rows"]]


def test_build_leaves_out_our_own_posts_even_with_a_hidden_seller():
    recs = [rec(1), rec(2, seller_hint="Our Name"), rec(3, seller_hint=""), rec(4, is_ours=True)]
    assert ids(K.build(recs, DAY, own_sellers=["our name"], own_ids={"3"})) == ["1"]


def test_build_drops_duplicates_unverified_retail_and_long_gone():
    recs = [rec(1, dup_of="9"), rec(2, unverified=True), rec(3, source="eb", quantity=4), rec(4, relevant=False),
            rec(5, gone_at="2026-12-10T00:00:00+00:00"), rec(6, gone_at="2026-12-27T00:00:00+00:00"), rec(7, place="Reno, NV", search_city="Reno, NV")]
    assert ids(K.build(recs, DAY)) == ["6"]


def test_a_changed_price_replaces_the_stale_per_chair_price():
    hist = [{"d": "2026-12-01", "p": 50.0}, {"d": "2026-12-20", "p": 25.0}]
    row = K.build([rec(1, price_per_chair=50.0, price_history=hist)], DAY)["rows"][0]
    assert (row["price"], row["was"], row["history"]) == (25.0, None, [50.0, 25.0])       # changed 9 days ago
    hist[1]["d"] = "2026-12-28"
    assert K.build([rec(1, price_per_chair=50.0, price_history=hist)], DAY)["rows"][0]["was"] == 50.0


def test_market_uses_the_state_then_the_best_sweep_position():
    florida = rec(1, place="Lakeland, Florida", search_city="Miami, FL")
    assert K.market_of(florida) == "MIA"
    raw = {"Miami, FL": [{"id": "x"}, {"id": "1"}], "Tampa, FL": [{"id": "1"}]}
    assert K.market_of(florida, K.ranks_from_raw(raw)) == "TPA"
    assert K.market_of(rec(2, place="Dayton, Ohio", search_city="Indianapolis, IN")) == "OH"
    assert K.market_of(rec(3, source="eb", place="Newark, New Jersey")) == "EB"


def test_rows_keep_only_https_links_and_no_private_field():
    row = K.build([rec(1, url="javascript:alert(1)", photo="http://x/a.jpg", storage_note="secret", ai={"why": "x"})], DAY)["rows"][0]
    assert row["url"] is None and row["photos"] == []
    assert "secret" not in json.dumps(row)


def test_our_lots_reads_explicit_columns(monkeypatch):
    seen = {}

    def fake(sql, params):
        seen["sql"] = sql
        return [{"title": "Brown Chairs — Phoenix, AZ", "city": "Tolleson", "state": "AZ", "quantity_remaining": 1550, "price_per_chair": 25}]
    monkeypatch.setattr(K.db, "fetch_all", fake)
    assert K.our_lots() == {"PHX": [{"name": "Brown Chairs", "qty": 1550, "price": 25.0}]}
    assert "*" not in seen["sql"] and "storage_note" not in seen["sql"]


def _serve(monkeypatch, pushed_at):
    snap = K.build([rec(1)], DAY)
    monkeypatch.setattr(K, "latest", lambda: {"day": DAY, "pushed_at": pushed_at, "payload": snap})
    monkeypatch.setattr(K, "our_lots", lambda: {"PHX": [{"name": "Brown", "qty": 1550, "price": 25.0}]})


def test_page_data_marks_stale_and_cities_the_sweep_does_not_cover(monkeypatch):
    now = datetime(2026, 12, 29, 18, tzinfo=timezone.utc)
    _serve(monkeypatch, now - timedelta(hours=4))
    d = K.page_data(now)
    assert d["ready"] and not d["stale"] and len(d["markets"]) == 15
    by = {m["id"]: m for m in d["markets"]}
    assert by["PHX"]["swept"] and by["PHX"]["mine"] and not by["DAL"]["swept"]
    assert K.page_data(now + timedelta(days=2))["stale"]


def test_page_data_without_the_table(monkeypatch):
    monkeypatch.setattr(K, "table_ready", lambda: False)
    assert K.page_data() == {"ready": False, "markets": [], "other": [], "rows": []}


def test_endpoint_is_admin_walled(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "test-only")
    auth_svc.reset_caches()
    assert TestClient(app).get("/api/market/competitors").status_code == 401


def test_endpoint_hides_the_database_error(monkeypatch):
    def boom():
        raise RuntimeError("host=secret")
    monkeypatch.setattr(K, "page_data", boom)
    r = TestClient(app).get("/api/market/competitors")
    assert r.status_code == 503 and "secret" not in r.text


def test_script_refuses_an_old_sweep_and_is_dry_by_default(tmp_path, monkeypatch, capsys):
    push = importlib.import_module("scripts.push_competitors")
    monkeypatch.setenv("MARKET_INTEL_HOME", str(tmp_path))
    monkeypatch.setattr(K, "save", lambda s: pytest.fail("a dry run must not write"))
    (tmp_path / "listings.json").write_text(json.dumps({"listings": {"1": rec(1)}}))
    (tmp_path / "runs.jsonl").write_text('{"day": "2020-01-01", "ok": true}\n')
    assert push.main([]) == 1
    today = datetime.now().strftime("%Y-%m-%d")
    (tmp_path / "runs.jsonl").write_text(json.dumps({"day": today, "ok": True}) + "\n")
    assert push.main([]) == 0
    assert "1 rows" in capsys.readouterr().out and not (tmp_path / "own.json").exists()


def test_migration_enables_rls():
    sql = Path("scripts/sql/044_market_snapshots.sql").read_text()
    assert "ENABLE ROW LEVEL SECURITY" in sql and "service_role_all" in sql


def test_pane_ships_skeleton_and_modules_are_served():
    c = TestClient(app)
    pane = re.search(r'<section class="panel" data-pane="competitors"[^>]*>(.*?)</section>', c.get("/admin").text, re.S).group(1)
    assert 'id="cmp-body" data-state="loading"' in pane and "sk-row" in pane and "storage_note" not in pane
    for f in (ADMIN / "competitors").glob("*.js"):
        assert c.get(f"/static/admin/competitors/{f.name}").status_code == 200
        assert "fetch(" not in f.read_text(), f"{f.name}: only competitors.js reads the API"
    css = re.sub(r"/\*.*?\*/", "", (ADMIN / "competitors.css").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_model_rules():
    js = (ADMIN / "competitors/model.js").read_text() + """
const mk = (id, o) => ({id, market: 'PHX', title: 't', place: '', seller: '', qty: 100, price: 20, type: 'banquet', first_seen: '2026-12-29', gone: null, ...o});
const data = {day: '2026-12-29', markets: [{id: 'PHX', mine: [{price: 25}]}, {id: 'MIA', mine: []}], other: [{id: 'EB'}],
  rows: [mk('a'), mk('b', {qty: 900}), mk('small', {qty: 10}), mk('unk', {qty: null}), mk('fold', {type: 'folding'}), mk('gone', {gone: '2026-12-28'}), mk('mia', {market: 'MIA', price: 5}), mk('eb', {market: 'EB'})]};
const ids = (f, scope, q) => select(data, {...DEFAULTS, ...f}, scope, q).map(r => r.id);
console.log(JSON.stringify({mine: ids({}, 'mine'), all: ids({}, 'all'), price: ids({sort: 'price'}, 'all')[0], unk: ids({unknown: true}, 'PHX'), eb: ids({}, 'EB'),
  gap: gap(data.rows[0], data.markets[0]), none: gap(data.rows[6], data.markets[1]), med: median([3, 1, null, 2, 10]), first: ordered(data.markets, ['MIA'])[0].id}));"""
    out = subprocess.run(["node", "--input-type=module"], input=js, capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == {"mine": ["b", "a"], "all": ["b", "a", "mia"], "price": "mia", "unk": ["b", "a", "unk"], "eb": ["eb"],
                               "gap": -5, "none": None, "med": 2.5, "first": "MIA"}
