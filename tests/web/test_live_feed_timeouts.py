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
    monkeypatch.setattr(api, "COLD_WAIT", 0.2)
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
                             site="municibid", now=NOW) == []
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
