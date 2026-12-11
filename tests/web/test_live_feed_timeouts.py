"""Live feed timeouts (2026-12-11): /platform/api/auctions hit Cloudflare's 524
(125 s) and /deals/api/lots gave no answer in 40 s while the database was
IO-bound. The heavy snapshot reads take 30-120 s on a starved disk, and every
5-minute memo expiry made the NEXT visitor run that read inside the request.

What must hold now (DB-free):
  · an expired memo answers at once with the old set and reloads in the
    background (stale-while-revalidate) — for the platform auctions read, the
    deals_sources snapshot read, the /platform/api/sources grouped read and the
    /deals/api pins/facets memo;
  · a cold memo never holds a request longer than COLD_WAIT: the platform feed
    answers `ok: false` and the /deals feed serves its GovDeals half;
  · an admin write (readcache.invalidate_all) does not throw the platform memo
    away — that turned every admin save into a 2-minute public reload;
  · at most HEAVY_READ_SLOTS heavy reads hold pooled connections at once;
  · the landing script gives /platform/api/auctions its own deadline, falls
    back to /deals/api/lots when it is slow or says ok:false, and shows a plain
    retry message only when both fail.
"""
import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from automation.web import auth as auth_svc
from automation.web import deals_sources as ds
from automation.web import platform_api as api
from automation.web import public_deals as pd
from automation.web import readcache, swr
from automation.web.app import app

app_module = sys.modules["automation.web.app"]
NOW = datetime.now(timezone.utc)
NO_PICKS = pd.OperatorPicks()
ROOT = Path(__file__).resolve().parents[2]
AUCTIONS_JS = ROOT / "automation" / "web" / "static" / "site" / "platform" / "auctions.js"


def _row(lot="100/200/1", title="Lot of (30) Laptops"):
    return {"source": "govdeals", "source_lot_id": lot, "current_bid": 50, "bid_count": 2,
            "end_date": NOW + timedelta(hours=5), "first_seen": NOW - timedelta(days=2),
            "title": title, "category": "Computers", "category_code": "29", "city": "Houston",
            "state": "TX", "country": "USA", "currency": "USD", "ref_a": None, "ref_b": None}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("PLATFORM_PUBLIC_SOURCES", raising=False)
    monkeypatch.setattr(api.geo, "resolve_place", lambda c, s, z: (29.76, -95.37, "city"))
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: NO_PICKS)   # tests override
    auth_svc.reset_caches()
    api.clear_cache(); ds.clear_cache(); pd.clear_cache(); app_module._SOURCE_ROWS.clear()
    yield
    api.clear_cache(); ds.clear_cache(); pd.clear_cache(); app_module._SOURCE_ROWS.clear()
    auth_svc.reset_caches()


def _age(memo: swr.Memo, key, seconds: float) -> None:
    """Make a memo entry look `seconds` old."""
    at, value, ttl = memo._data[key]
    memo._data[key] = (at - seconds, value, ttl)


def _get(path="/platform/api/auctions", **params):
    return TestClient(app, base_url="https://testserver").get(path, params=params)


# ───────────────────── platform auctions memo ─────────────────────

def test_expired_platform_memo_answers_at_once_and_reloads_in_the_background(monkeypatch):
    monkeypatch.setattr(api, "_read", lambda status: ([_row()], NO_PICKS))
    assert _get().json()["total"] == 1                        # warm it
    _age(api._memo, "open", api.CACHE_TTL + 1)

    gate, calls = threading.Event(), []

    def slow(status):                                         # the 2-minute read on a starved disk
        calls.append(status)
        gate.wait(10)
        return [_row(), _row(lot="101/200/1", title="Dump Truck")], NO_PICKS

    monkeypatch.setattr(api, "_read", slow)
    t0 = time.monotonic()
    body = _get().json()
    assert time.monotonic() - t0 < 2, "an expired memo must not hold the request"
    assert body["ok"] is True and body["total"] == 1          # the old set, still served
    gate.set()
    for _ in range(100):
        if _get().json()["total"] == 2:
            break
        time.sleep(0.05)
    assert _get().json()["total"] == 2 and calls == ["open"]  # one background reload, not one per view


def test_cold_platform_memo_never_holds_a_request_past_cold_wait(monkeypatch):
    monkeypatch.setattr(api._memo, "cold_wait", 0.2)
    gate = threading.Event()
    monkeypatch.setattr(api, "_read", lambda status: (gate.wait(10), ([_row()], NO_PICKS))[1])
    t0 = time.monotonic()
    body = _get().json()
    assert time.monotonic() - t0 < 2
    assert body["ok"] is False and body["items"] == []        # the page falls back; never a 524
    gate.set()
    for _ in range(100):
        if _get().json()["ok"]:
            break
        time.sleep(0.05)
    assert _get().json()["total"] == 1


def test_admin_write_does_not_drop_the_platform_memo(monkeypatch):
    calls = []
    monkeypatch.setattr(api, "_read", lambda status: (calls.append(status), ([_row()], NO_PICKS))[1])
    _get()
    readcache.invalidate_all()                                # what every admin POST/PATCH does
    _get()
    assert calls == ["open"]


# ───────────────────── /platform/api/sources memo ─────────────────────

def test_expired_sources_memo_answers_at_once(monkeypatch):
    rows = [{"source": "govdeals", "lots": 5, "last_seen": NOW}]
    monkeypatch.setattr(app_module, "_read_platform_source_rows", lambda: rows)
    assert _get("/platform/api/sources").json()["ok"] is True
    _age(app_module._SOURCE_ROWS, "all", app_module._PLATFORM_SOURCES_TTL + 1)
    gate = threading.Event()
    monkeypatch.setattr(app_module, "_read_platform_source_rows", lambda: (gate.wait(10), rows)[1])
    t0 = time.monotonic()
    body = _get("/platform/api/sources").json()
    assert time.monotonic() - t0 < 2 and body["ok"] is True
    gate.set()


# ───────────────────── deals_sources snapshot memo ─────────────────────

def _snap(lot="1", hours=1):
    return {"source": "municibid", "source_lot_id": lot, "end_utc": NOW + timedelta(hours=hours),
            "title": "Grandfather clock", "state": "PA", "canonical_category": None}


def test_expired_snapshot_memo_answers_at_once_and_reloads_in_the_background(monkeypatch):
    ds._store("open", {"public": [_snap()], "seating": []})
    at, built = ds._cache["open"]
    ds._cache["open"] = (at - ds.CACHE_TTL - 1, built)
    gate, calls = threading.Event(), []
    monkeypatch.setattr(ds, "_read", lambda status: (calls.append(status), gate.wait(10), ([], NO_PICKS))[2])
    t0 = time.monotonic()
    rows = ds.lots("active", now=NOW)
    assert time.monotonic() - t0 < 2, "an expired snapshot memo must not hold the request"
    assert [r["source_lot_id"] for r in rows] == ["1"]
    for _ in range(100):
        if calls:
            break
        time.sleep(0.02)
    assert calls == ["open"]
    gate.set()


def test_cold_snapshot_memo_does_not_block_the_public_feed(monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(ds, "_read", lambda status: (gate.wait(10), ([], NO_PICKS))[1])
    t0 = time.monotonic()
    with pytest.raises(ds.Warming):
        ds.lots("active", now=NOW, wait=False)
    # /deals/api/lots + pins + facets: the GovDeals half answers, the snapshot half joins once warm
    assert pd._snapshot_rows(status="active", q=None, category=None, state=None, max_bids=None,
                             ending_within=None, min_price=None, max_price=None, bbox=None,
                             site=None, now=NOW) == ([], sorted(ds.SOURCES))
    assert time.monotonic() - t0 < 2
    gate.set()


# ───────────────────── /deals/api pins + facets memo ─────────────────────

def test_expired_pins_facets_memo_answers_at_once(monkeypatch):
    assert pd._cached("facets", lambda: {"n": 1}) == {"n": 1}
    _age(pd._MEMO, "facets", pd.CACHE_TTL + 1)
    gate = threading.Event()
    t0 = time.monotonic()
    assert pd._cached("facets", lambda: (gate.wait(10), {"n": 2})[1]) == {"n": 1}
    assert time.monotonic() - t0 < 2
    gate.set()
    for _ in range(100):
        if pd._cached("facets", lambda: {"n": 3}) == {"n": 2}:
            break
        time.sleep(0.05)
    assert pd._cached("facets", lambda: {"n": 3}) == {"n": 2}


def test_a_partial_answer_is_memoised_briefly():
    pd._cached("facets", lambda: swr.Short({"n": 1}))
    _, _, ttl = pd._MEMO._data["facets"]
    assert ttl == swr.SHORT_TTL < pd.CACHE_TTL


# ───────────────────── heavy reads share two slots ─────────────────────

def test_heavy_reads_are_capped_below_the_db_pool():
    from automation import db
    assert 1 <= swr.HEAVY_SLOTS < int(__import__("os").getenv("BLACKWHOLE_DB_POOL_MAX", "4"))
    assert api._memo.heavy and app_module._SOURCE_ROWS.heavy and not pd._MEMO.heavy
    assert db is not None


# ───────────────────── the landing script ─────────────────────

_HARNESS = r"""
import { fetchFeed } from './auctions.mjs';
const sleep = (ms, signal) => new Promise((res, rej) => {
  const t = setTimeout(res, ms);
  signal?.addEventListener('abort', () => { clearTimeout(t); const e = new Error('aborted'); e.name = 'AbortError'; rej(e); });
});
const hang = (signal) => sleep(60000, signal).then(() => ({}));
const okRes = (tag) => async () => ({ items: [tag], total: 1, page: 1, pages: 1 });
const out = {};
const outer = () => new AbortController().signal;
// 1. primary slow -> fallback under its own deadline
let calls = [];
let r = await fetchFeed(1, { primary: (s) => { calls.push('p'); return hang(s); }, fallback: (s) => { calls.push('f'); return okRes('fb')(s); },
  signal: outer(), primaryMs: 40, fallbackMs: 200 });
out.slow = { mode: r.mode, items: r.res.items, calls };
// 2. primary says ok:false (throws) -> fallback
calls = [];
r = await fetchFeed(1, { primary: async () => { calls.push('p'); throw new Error('unexpected answer'); }, fallback: (s) => { calls.push('f'); return okRes('fb')(s); },
  signal: outer(), primaryMs: 200, fallbackMs: 200 });
out.notok = { mode: r.mode, calls };
// 3. primary fine -> no fallback
calls = [];
r = await fetchFeed(1, { primary: (s) => { calls.push('p'); return okRes('pr')(s); }, fallback: (s) => { calls.push('f'); return okRes('fb')(s); },
  signal: outer(), primaryMs: 200, fallbackMs: 200 });
out.fine = { mode: r.mode, calls };
// 4. both slow -> one error that says it timed out
try {
  await fetchFeed(1, { primary: hang, fallback: hang, signal: outer(), primaryMs: 30, fallbackMs: 30 });
  out.both = 'resolved';
} catch (e) { out.both = { timedOut: !!e.timedOut }; }
// 5. a caller abort (a newer filter) stops both, no fallback
calls = [];
const ac = new AbortController();
setTimeout(() => ac.abort(), 20);
try {
  await fetchFeed(1, { primary: (s) => { calls.push('p'); return hang(s); }, fallback: (s) => { calls.push('f'); return hang(s); },
    signal: ac.signal, primaryMs: 1000, fallbackMs: 1000 });
  out.aborted = 'resolved';
} catch (e) { out.aborted = { calls, timedOut: !!e.timedOut }; }
// 6. primary skipped (route missing earlier) -> fallback only
calls = [];
r = await fetchFeed(1, { usePrimary: false, primary: (s) => { calls.push('p'); return okRes('pr')(s); }, fallback: (s) => { calls.push('f'); return okRes('fb')(s); },
  signal: outer(), primaryMs: 200, fallbackMs: 200 });
out.skip = { mode: r.mode, calls };
// 7. "load more" never switches feeds: a primary list does not get fallback rows appended
calls = [];
try {
  await fetchFeed(2, { allowFallback: false, primary: async () => { calls.push('p'); throw new Error('unexpected answer'); },
    fallback: (s) => { calls.push('f'); return okRes('fb')(s); }, signal: outer(), primaryMs: 200, fallbackMs: 200 });
  out.noswitch = 'resolved';
} catch (e) { out.noswitch = { calls }; }
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_landing_script_falls_back_when_the_primary_is_slow(tmp_path):
    src = AUCTIONS_JS.read_text()
    # The module's two imports are browser paths; stub them so node can load the module.
    src = src.replace("from '/static/ui/state.js'", "from './state.mjs'")
    src = src.replace("from '/static/ui/plan.js'", "from './plan.mjs'")
    (tmp_path / "auctions.mjs").write_text(src)
    (tmp_path / "state.mjs").write_text(
        "export const api = async () => ({}); export const esc = (s) => s;"
        " export const fmt = { int: (n) => String(n) };")
    (tmp_path / "plan.mjs").write_text(
        "export const starLimit = () => 3; export const UPGRADE_TEXT = ''; export const UPGRADE_URL = '';")
    (tmp_path / "run.mjs").write_text(_HARNESS)
    p = subprocess.run(["node", str(tmp_path / "run.mjs")], capture_output=True, text=True, timeout=30,
                       cwd=tmp_path)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["slow"] == {"mode": "fallback", "items": ["fb"], "calls": ["p", "f"]}
    assert out["notok"] == {"mode": "fallback", "calls": ["p", "f"]}
    assert out["fine"] == {"mode": "primary", "calls": ["p"]}
    assert out["both"] == {"timedOut": True}
    assert out["aborted"] == {"calls": ["p"], "timedOut": False}
    assert out["skip"] == {"mode": "fallback", "calls": ["f"]}
    assert out["noswitch"] == {"calls": ["p"]}


def test_landing_script_retry_message_is_plain():
    src = AUCTIONS_JS.read_text()
    load = src.split("async function load(", 1)[1].split("\n}\n", 1)[0]
    assert "fetchFeed(" in load
    assert "data-au-retry" in load and "Try again" in load


# ───────────────────── migration 040 covers every `latest` read ─────────────────────

def test_migration_040_covers_the_latest_snapshot_reads():
    import re
    from recorder import store
    sql = (ROOT / "scripts" / "sql" / "040_listing_snapshots_latest_cover.sql").read_text()
    m = re.search(r"ON listing_snapshots \(([^)]*)\)\s*INCLUDE \(([^)]*)\)", sql)
    assert m and "CONCURRENTLY" in sql
    cols = {c.split()[0] for c in (m.group(1) + "," + m.group(2)).split(",")}
    reads = {
        "platform_api": api._SQL.split("), picked AS", 1)[0],
        "deals_sources": ds._SQL.split("), picked AS", 1)[0],
        "platform stats": api._STATS_SQL.split("FROM (", 1)[1],
        "recorder tracked_active": store._TRACKED_ACTIVE_SQL,
    }
    for name, q in reads.items():
        select = q.split("DISTINCT ON", 1)[1].split("FROM listing_snapshots", 1)[0]
        select = select.split(")", 1)[1]               # drop the DISTINCT ON (...) key list
        used = {c.strip() for c in select.split(",") if c.strip()}
        assert used <= cols, (name, used - cols)


# ═════════════════════ fix round 1 (review of PR #204) ═════════════════════

# I1 ─ apply_sql splits on every ';', comments included
def test_every_migration_splits_into_real_statements():
    import re
    from scripts import apply_sql
    for path in sorted((ROOT / "scripts" / "sql").glob("0*.sql")):
        for body in apply_sql.split_statements(path.read_text()):
            assert re.match(r"(?i)(CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|SELECT|COMMENT|GRANT|REVOKE|"
                            r"WITH|DO|BEGIN|COMMIT|SET|TRUNCATE|REFRESH|ANALYZE|VACUUM|REINDEX)\b", body), \
                (path.name, body[:60])
    bodies = apply_sql.split_statements(
        (ROOT / "scripts" / "sql" / "040_listing_snapshots_latest_cover.sql").read_text())
    assert len(bodies) == 1 and bodies[0].startswith("CREATE INDEX CONCURRENTLY")


# I2 ─ a hard max age, and operator picks never older than their own short TTL
def test_platform_memo_past_max_stale_is_not_served(monkeypatch):
    monkeypatch.setattr(api, "_read", lambda status: ([_row()], NO_PICKS))
    assert _get().json()["total"] == 1
    _age(api._memo, "open", api.MAX_STALE + 1)
    monkeypatch.setattr(api, "_read", lambda status: (_ for _ in ()).throw(RuntimeError("db down")))
    body = _get().json()
    assert body["ok"] is False and body["items"] == []


def test_snapshot_memo_past_max_stale_is_not_served(monkeypatch):
    ds._store("open", {"public": [_snap()], "seating": []})
    at, built = ds._cache["open"]
    ds._cache["open"] = (at - ds.MAX_STALE - 1, built)
    gate = threading.Event()
    monkeypatch.setattr(ds, "_read", lambda status: (gate.wait(10), ([], NO_PICKS))[1])
    with pytest.raises(ds.Warming):
        ds.lots("active", now=NOW, wait=False)
    gate.set()


def _picks_with(lot_id):
    return pd.OperatorPicks(ids=[lot_id])


def test_a_star_hides_the_lot_from_a_stale_platform_memo(monkeypatch):
    monkeypatch.setattr(api, "_read", lambda status: ([_row(), _row(lot="101/200/1", title="Dump Truck")], NO_PICKS))
    assert _get().json()["total"] == 2
    _age(api._memo, "open", pd.PICKS_TTL + 1)                  # stale: the memo's own picks are too old
    monkeypatch.setattr(api, "_read", lambda status: (threading.Event().wait(10), ([], NO_PICKS))[1])
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: _picks_with("100/200/1"))
    body = _get().json()
    assert body["ok"] is True and [i["id"] for i in body["items"]] == ["govdeals:101/200/1"]


def test_unreadable_picks_publish_nothing_from_a_stale_memo(monkeypatch):
    monkeypatch.setattr(api, "_read", lambda status: ([_row()], NO_PICKS))
    _get()
    _age(api._memo, "open", pd.PICKS_TTL + 1)
    monkeypatch.setattr(api, "_read", lambda status: (threading.Event().wait(10), ([], NO_PICKS))[1])
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert _get().json()["ok"] is False


def test_a_star_hides_the_lot_from_a_stale_snapshot_memo(monkeypatch):
    ds._store("open", {"public": [_snap("1"), _snap("2")], "seating": []})
    at, built = ds._cache["open"]
    ds._cache["open"] = (at - pd.PICKS_TTL - 1, built)
    monkeypatch.setattr(ds, "_read", lambda status: (threading.Event().wait(10), ([], NO_PICKS))[1])
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: _picks_with("2"))
    assert [r["source_lot_id"] for r in ds.lots("active", now=NOW)] == ["1"]


def test_a_fresh_memo_needs_no_extra_picks_read(monkeypatch):
    monkeypatch.setattr(api, "_read", lambda status: ([_row()], NO_PICKS))
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: pytest.fail("fresh memo: its own picks are fresh"))
    assert _get().json()["total"] == 1


# I3 ─ a partial answer says so; a warming source is never "0 lots"
def _no_govdeals(monkeypatch):
    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, params=None):
            class _R:
                def fetchall(self): return []
                def fetchone(self): return {"c": 0, "tracked": 0, "active": 0, "closed": 0,
                                            "no_bid": 0, "states": 0, "since": None}
            return _R()
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(pd.db, "fetch_all", lambda *a, **k: [])


def test_cold_snapshot_memo_marks_the_feed_partial(monkeypatch):
    _no_govdeals(monkeypatch)
    monkeypatch.setattr(ds, "_spawn_refresh", lambda status: None)
    out = pd.fetch_page()
    assert out["partial"] is True and set(out["missing_sites"]) == set(ds.SOURCES)
    assert pd.fetch_pins()["partial"] is True
    assert pd.fetch_facets()["partial"] is True


def test_warm_snapshot_memo_is_not_partial(monkeypatch):
    _no_govdeals(monkeypatch)
    ds._store("open", {"public": [], "seating": []})
    ds._store("closed", {"public": [], "seating": []})
    out = pd.fetch_page()
    assert "partial" not in out and "missing_sites" not in out
    assert "partial" not in pd.fetch_facets()


def test_a_snapshot_site_on_a_cold_memo_is_warming_not_zero(monkeypatch):
    _no_govdeals(monkeypatch)
    monkeypatch.setattr(ds, "_spawn_refresh", lambda status: None)
    with pytest.raises(ds.Warming):
        pd.fetch_page(site="municibid")
    with pytest.raises(ds.Warming):
        pd.fetch_pins(site="municibid")
    r = _get("/deals/api/lots", site="municibid")
    assert r.status_code == 503 and r.json()["warming"] is True and r.headers.get("retry-after")
    r = _get("/deals/api/pins", site="municibid")
    assert r.status_code == 503 and r.json()["warming"] is True


def test_finds_reader_passes_the_partial_flag():
    src = (ROOT / "automation" / "web" / "platform_finds.py").read_text()
    block = src.split("def find_lots(", 1)[1].split("\n\n\n", 1)[0]
    assert '"partial"' in block and "Warming" in block


# I4 ─ heavy reads carry a statement timeout
class _RecConn:
    def __init__(self):
        self.sql = []

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

        class _R:
            def fetchall(self): return []
            def fetchone(self): return None
        return _R()


@pytest.mark.parametrize("which", ["platform", "deals_sources", "sources"])
def test_heavy_reads_set_a_local_statement_timeout(monkeypatch, which):
    conn = _RecConn()
    monkeypatch.setattr(pd, "load_operator_picks", lambda c: NO_PICKS)
    if which == "platform":
        monkeypatch.setattr(api.db, "connect", lambda *a, **k: conn)
        api._read("open")
    elif which == "deals_sources":
        monkeypatch.setattr(ds.db, "connect", lambda *a, **k: conn)
        ds._read("open")
    else:
        monkeypatch.setattr(app_module.db, "connect", lambda *a, **k: conn)
        app_module._read_platform_source_rows()
    first_sql, first_params = conn.sql[0]
    assert first_sql == "SELECT set_config('statement_timeout', %s, true)"     # true = SET LOCAL
    assert first_params == (f"{swr.HEAVY_STATEMENT_TIMEOUT_MS}ms",)


def test_a_busy_heavy_slot_times_out_instead_of_waiting_forever(monkeypatch):
    monkeypatch.setattr(swr, "HEAVY_ACQUIRE_TIMEOUT", 0.1)
    held = [swr.HEAVY.acquire() for _ in range(swr.HEAVY_SLOTS)]
    try:
        t0 = time.monotonic()
        with pytest.raises(RuntimeError):
            with swr.heavy_slot():
                pass
        assert time.monotonic() - t0 < 2
    finally:
        for _ in held:
            swr.HEAVY.release()


def test_landing_script_says_when_the_fallback_list_is_partial():
    src = AUCTIONS_JS.read_text()
    assert "partial: !!b.partial" in src.split("async function fetchFallback(", 1)[1].split("\n}\n", 1)[0]
    load = src.split("async function load(", 1)[1].split("\n}\n", 1)[0]
    assert "res.partial" in load and "Some sites are still loading" in load
    assert "allowFallback: !(append && view.feed === 'primary')" in load


# ═════════════════════ fix round 2: pins/facets memo ═════════════════════

def _age_all(memo: swr.Memo, seconds: float) -> None:
    for key in list(memo._data):
        _age(memo, key, seconds)


def _pins_db(monkeypatch, rows):
    monkeypatch.setattr(ds, "_spawn_refresh", lambda status: None)
    monkeypatch.setattr(pd.db, "fetch_all", lambda *a, **k: [dict(r) for r in rows])


_PIN = {"asset_id": 100, "account_id": 200, "auction_id": 1, "title": "Lot of (30) Laptops",
        "current_bid": 50, "bid_count": 2, "end_utc": NOW + timedelta(hours=5), "city": "Houston",
        "state": "TX", "lat": 29.76, "lng": -95.37, "site": "govdeals", "native_id": "100/200/1",
        "hero_image_url": None}
_PIN2 = {**_PIN, "asset_id": 101, "native_id": "101/200/1", "title": "Dump Truck"}


def test_a_star_leaves_the_pins_memo_within_picks_ttl_while_the_reload_fails(monkeypatch):
    _pins_db(monkeypatch, [_PIN, _PIN2])
    assert len(pd.fetch_pins(site="govdeals")["points"]) == 2
    _age_all(pd._MEMO, pd.PICKS_TTL + 1)
    monkeypatch.setattr(pd.db, "fetch_all", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: pd.OperatorPicks(pairs=[(100, 200)]))
    pts = pd.fetch_pins(site="govdeals")["points"]
    assert [p["asset_id"] for p in pts] == [101]


def test_unreadable_picks_publish_no_stale_pins(monkeypatch):
    _pins_db(monkeypatch, [_PIN])
    pd.fetch_pins(site="govdeals")
    _age_all(pd._MEMO, pd.PICKS_TTL + 1)
    monkeypatch.setattr(pd, "_read_operator_picks", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        pd.fetch_pins(site="govdeals")


def test_pins_past_max_stale_answer_503_no_store(monkeypatch):
    _pins_db(monkeypatch, [_PIN])
    assert _get("/deals/api/pins", site="govdeals").status_code == 200
    _age_all(pd._MEMO, pd.MAX_STALE + 1)
    monkeypatch.setattr(pd.db, "fetch_all", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    r = _get("/deals/api/pins", site="govdeals")
    assert r.status_code == 503 and r.headers.get("cache-control") == "no-store"
    assert pd._MEMO.max_stale == pd.MAX_STALE


def test_deals_page_and_finds_say_when_some_sites_are_still_loading():
    feed = (ROOT / "automation" / "web" / "static" / "deals" / "feed.js").read_text()
    finds = (ROOT / "automation" / "web" / "static" / "site" / "platform" / "finds.js").read_text()
    for src in (feed, finds):
        assert "Some sites are still loading" in src and "partial" in src
