"""GET /platform/api/great-deals — the "Great deals" finder in the /platform window.

The list is flip_top's comps-scored live lots (public policy applied in flip_top).
Guards:
  · everyone gets the free preview — exactly the PUBLIC_TOP_N lots the landing's
    public "Top deals" section shows (operator 2026-12-11) — and the true count; only a
    Standard ('pro') account gets lot 11 onward;
  · the request path never reads the deal tables (memo only); an anonymous call
    reads nothing at all;
  · the answer is per-user, so it is `private, no-store`, never edge-cached, never readcache;
  · only allow-listed card keys leave; no verdict, no distance, no storage_note.
"""
import inspect
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from automation.web import edge_cache, flip_top, platform_auth, platform_finds, platform_routes
from automation.web.app import app

CARD_KEYS = {"title", "url", "place", "bid", "bid_count", "ends", "score", "comp_value",
             "comp_count", "pct_of_comp", "photo_url", "closes_in"}


def _cards(n):
    ends = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    return [{"title": f"2018 Ford Transit Cargo Van {i}", "url": f"/deals/lot/x-az-govdeals-{i}.2.3",
             "place": "Mesa, AZ", "bid": 1000.0 + i, "bid_count": 9, "ends": ends, "score": 98 - i,
             "comp_value": 9000.0, "comp_count": 20, "pct_of_comp": 12, "photo_url": None}
            for i in range(n)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("FLIP_TOP_ENABLED", "1")
    flip_top.clear_cache()
    yield
    flip_top.clear_cache()


@pytest.fixture
def memo(monkeypatch):
    """A filled flip_top memo; compute must never run on the request path."""
    monkeypatch.setattr(flip_top, "compute", lambda: pytest.fail("read on the request path"))
    import time
    flip_top._memo.update(data={"lots": _cards(12), "as_of": "x", "scanned": 40, "scored": 30},
                          at=time.monotonic())


def _get(user=None, monkeypatch=None, plan="free"):
    if monkeypatch is not None:
        monkeypatch.setattr(platform_auth, "maybe_user", lambda req: user)
        monkeypatch.setattr(platform_finds, "saved_plan", lambda uid: (plan, 3))
    return TestClient(app, base_url="https://testserver").get("/platform/api/great-deals")


def test_handler_is_plain_def_and_never_edge_cached():
    assert not inspect.iscoroutinefunction(platform_routes.great_deals)
    assert not any("/platform/api/great-deals".startswith(p) for p in edge_cache.PATHS)


def test_anonymous_gets_the_teaser_and_the_true_count(memo, monkeypatch):
    r = _get(None, monkeypatch)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "private, no-store"
    body = r.json()
    assert body["tier"] == "teaser" and body["signed_in"] is False
    assert len(body["lots"]) == flip_top.PUBLIC_TOP_N == 10
    assert body["total"] == 12 and body["locked"] == 2
    assert [c["title"] for c in body["lots"]] == [c["title"] for c in _cards(10)], "the best ones first"
    for c in body["lots"]:
        assert set(c) <= CARD_KEYS, set(c) - CARD_KEYS


def test_free_account_still_gets_the_teaser(memo, monkeypatch):
    body = _get({"user_id": "u1", "onboarded_at": "x"}, monkeypatch, plan="free").json()
    assert body["tier"] == "teaser" and body["signed_in"] is True and body["plan"] == "free"
    assert len(body["lots"]) == 10 and body["locked"] == 2


def test_standard_account_gets_the_full_list(memo, monkeypatch):
    body = _get({"user_id": "u1", "onboarded_at": "x"}, monkeypatch, plan="pro").json()
    assert body["tier"] == "full" and body["plan"] == "pro"
    assert len(body["lots"]) == body["total"] == 12 and body["locked"] == 0


def test_free_preview_is_exactly_the_landing_section(memo, monkeypatch):
    landing = [c["url"] for c in flip_top.top()["lots"]]
    paid_only = {c["url"] for c in _cards(12)[flip_top.PUBLIC_TOP_N:]}
    for user, plan in ((None, None), ({"user_id": "u1", "onboarded_at": "x"}, "free")):
        lots = _get(user, monkeypatch, plan=plan or "free").json()["lots"]
        assert [c["url"] for c in lots] == landing
        assert not {c["url"] for c in lots} & paid_only, "lot 11+ is Standard only"


def test_no_list_yet_answers_empty_not_an_error(monkeypatch):
    monkeypatch.setattr(flip_top, "ranked", lambda: None)
    monkeypatch.setattr(flip_top, "top", lambda: None)
    body = _get(None, monkeypatch).json()
    assert body["ok"] is True and body["ready"] is False
    assert body["lots"] == [] and body["total"] == 0 and body["locked"] == 0


def test_auth_lookup_failure_serves_the_teaser(memo, monkeypatch):
    def boom(req):
        raise RuntimeError("db down")
    monkeypatch.setattr(platform_auth, "maybe_user", boom)
    r = TestClient(app, base_url="https://testserver").get("/platform/api/great-deals")
    assert r.status_code == 200 and r.json()["tier"] == "teaser"


def test_payload_never_carries_private_fields(memo, monkeypatch):
    raw = _get({"user_id": "u1", "onboarded_at": "x"}, monkeypatch, plan="pro").text.lower()
    for banned in ("storage_note", "verdict", "distance", "seller", "bidder", "archived_hero", "gallery"):
        assert banned not in raw, banned


# ───────────────── flip_top: one memo, two cuts ─────────────────

def test_landing_section_keeps_its_ten_and_the_finder_gets_the_rest(memo):
    assert len(flip_top.top()["lots"]) == flip_top.PUBLIC_TOP_N == 10
    assert len(flip_top.ranked()["lots"]) == 12


def test_one_read_fills_both_cuts():
    assert flip_top.FULL_LIMIT > flip_top.PUBLIC_TOP_N
    assert inspect.signature(flip_top.compute).parameters["limit"].default == flip_top.FULL_LIMIT


def test_ranked_is_none_while_off(monkeypatch):
    monkeypatch.setenv("FLIP_TOP_ENABLED", "0")
    assert flip_top.ranked() is None
