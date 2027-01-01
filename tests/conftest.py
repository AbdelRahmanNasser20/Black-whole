"""Suite-wide guard: no test may put a real person on the alert list.

`POST /contact` hands every buy inquiry to `inventory.subscribe_from_inquiry`,
which writes to `subscribers`. Tests that stub `create_inquiry` would otherwise
reach the real table. Tests of the function itself keep a reference to the real
one (see tests/test_inquiry_subscriber.py).
"""
import os

# No test run reads a real `.env`. `auction_extractors/top_chairs.py` calls a
# bare `load_dotenv()`, which walks UP the directory tree: from a git worktree
# (`.claude/worktrees/<name>/`) it found the parent checkout's `.env` and the
# suite then read the production database. This runs before any app module is
# imported. `TESTS_USE_REAL_ENV=1` opts back in (a live smoke run).
if os.environ.get("TESTS_USE_REAL_ENV") != "1":
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"   # python-dotenv >= 1.1.1
    os.environ["BLACKWHOLE_DB_URL"] = ""         # an exported URL, or an older dotenv

import pytest

from automation import inventory


@pytest.fixture(autouse=True)
def _no_real_alert_list_writes(monkeypatch):
    calls = []
    monkeypatch.setattr(inventory, "subscribe_from_inquiry",
                        lambda row, attribution=None: calls.append(row))
    return calls


@pytest.fixture(autouse=True)
def _fresh_read_memo():
    """Public pages (`/`, `/listings`, a lot page) are memoised 60 s in
    `readcache`; a memo from one test must never answer the next one."""
    from automation.web import readcache
    readcache.invalidate_all()
    yield
    readcache.invalidate_all()


@pytest.fixture(autouse=True)
def _no_flip_top_read(monkeypatch):
    """`/platform` asks `flip_top.top()`, which starts a background read of
    the real database. Off in tests; a test of it sets the flag back to 1."""
    monkeypatch.setenv("FLIP_TOP_ENABLED", "0")


@pytest.fixture(autouse=True)
def _no_market_pages_build(monkeypatch):
    """The landing, /deals and every lot page ask `market_pages.data()`, which
    starts a background read. Off in tests; a test of it sets the memo itself."""
    from automation.web import market_pages
    market_pages.clear_cache()
    monkeypatch.setattr(market_pages, "_spawn", lambda: None)
    yield
    market_pages.clear_cache()


@pytest.fixture(autouse=True)
def _no_seller_check(monkeypatch):
    """A sell inquiry starts a web search on a background thread. Off in tests;
    a test of it sets the flag back to 1."""
    monkeypatch.setenv("SELLER_CHECK_ENABLED", "0")
