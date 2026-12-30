"""Stress tests for the keyword search (automation/search_terms.py and its callers).

A test marked `# BUG:` FAILS on purpose: it shows a defect. Every other test guards a
property that holds. All random tests are seeded. No database, no network.
"""
import random
import time
import unicodedata

import pytest

from automation import platform_alerts
from automation import search_terms as st
from automation.web import deals_query, deals_sources, last_call, public_deals, public_sold
from tests.platform.test_alert_matcher import like_to_re

HOSTILE = [
    "كراسي مطعم", "chaïrs café", "🪑🪑 chairs", "１２３ chairs", "x" * 10_000, "chair " * 5_000,
    "!!!...,,,", "%", "_", "%%", "__", "%_%", "\\", "\\\\%_", "'; DROP TABLE deal_lots;--",
    "\" OR 1=1 --", "İstanbul IŞIK ı", "as", "is", "ss", "s", "a b c", "a-b", "a_b", "5'", "é", "ß",
    "ǅ", "chairs " * 30, " ".join(f"w{i}" for i in range(30)), "ies", "sies", "xes", "boxes",
    "\u200b", "\ufeff", "\u0301", "ⅷ", "²", "𝟜𝟚", "chairs\n", "ﬁ", "K", "ſ", "ΑΣ", "a\x00b chairs",
]
BLANK = [None, "", " ", "   \t\n", "\u00a0", "\u2003\u2003"]


def _like(pattern: str, text: str) -> bool:
    """Postgres ILIKE in Python: fold both sides, then LIKE with backslash escape."""
    return bool(like_to_re(pattern.lower()).match(text.lower()))


# ── A1: fuzz terms / patterns / matches ─────────────────────────────────────

@pytest.mark.parametrize("q", HOSTILE)
def test_hostile_keyword_never_raises_and_never_widens_to_everything(q):
    terms, pats = st.terms(q), st.patterns(q)
    assert terms and all(terms), "a non-blank keyword must give at least one non-empty term"
    assert len(terms) <= st.MAX_TERMS and len(pats) == len(terms)
    for p in pats:
        assert p.startswith("%") and p.endswith("%") and len(p) > 2
        assert not _like(p, ""), f"{p!r} matches an empty title: it is a bare wildcard"
    assert st.matches("", q) is False
    assert isinstance(st.matches("Lot of 40 banquet chairs", q), bool)


@pytest.mark.parametrize("q", BLANK)
def test_blank_keyword_is_no_filter_everywhere(q):
    assert st.terms(q) == [] and st.patterns(q) == []
    where, args = deals_query.build_where(q=q, status="all", search_fields=("title",))
    assert "ILIKE" not in where and args == []
    items = [{"title": "anything"}]
    assert deals_sources.apply_filters(items, q=q) == items


def test_fuzz_no_empty_terms_no_bare_wildcard():
    rng = random.Random(20261230)
    pool = [chr(i) for i in range(0x20, 0x250)] + list("%_\\'\"\x00\t\n İıẞßΣςǅŉﬁſK\u0301\u0307\u200b🪑")
    for _ in range(20_000):
        q = "".join(rng.choice(pool) for _ in range(rng.randrange(1, 12)))
        terms = st.terms(q)
        if q.strip():
            assert terms and all(terms), repr(q)
        for p in st.patterns(q):
            assert len(p) > 2 and not _like(p, ""), (q, p)


def test_one_megabyte_keyword_is_cheap_and_capped():
    t = time.perf_counter()
    assert len(st.patterns("chair table " * 80_000)) == 2
    assert len(st.terms(" ".join(f"w{i}" for i in range(100_000)))) == st.MAX_TERMS
    assert time.perf_counter() - t < 2.0


@pytest.mark.parametrize("q,hit,miss", [
    ("100%", "100% cotton", "10 chairs"), ("a_b", "a_b", "axb"), ("\\", "a\\b", "ab"),
    ("%", "50% off", "chairs"), ("_", "snake_case", "snake case"),
])
def test_like_metacharacters_stay_literal(q, hit, miss):
    for p in st.patterns(q):
        assert _like(p, hit) and not _like(p, miss)
    assert st.matches(hit, q) and not st.matches(miss, q)


def test_non_str_keyword_does_not_crash_the_saved_search_sweep():
    # BUG: deals/saved_search_alerts.py hands saved_searches.params (free JSONB, so `q` can be a
    # number) to build_where; the old f"%{q}%" took it, search_terms raises AttributeError and
    # that alert is skipped on every sweep. apply_filters still str()s the value: two rules.
    where, args = deals_query.build_where(q=100, status="all", search_fields=("title",))
    assert args == ["%100%"]


def test_keyword_with_nul_is_dropped_not_sent_to_postgres():
    # BUG: (also on main) `?q=%00` builds the pattern '%\x00%'; Postgres refuses NUL in text, so
    # the public /deals/api/lots answers 503 with the driver error text. A NUL has no place in a term.
    assert all("\x00" not in p for p in st.patterns("\x00"))


# ── A2: "a search never loses a lot it found before" ────────────────────────

def test_substring_hit_is_always_a_match():
    """If the typed text is inside the title (old rule), the new rule matches too."""
    rng = random.Random(7)
    pool = [chr(i) for i in range(0x20, 0x250)] + list("İıŞşẞßΣσςǅǆŉﬁﬃſK\u0301\u0307\u200b%_\\'\" -.,/")
    pool += [c for c in (chr(rng.randrange(0x250, 0x2FFFF)) for _ in range(300))
             if unicodedata.category(c) != "Cs"]
    for _ in range(40_000):
        title = "".join(rng.choice(pool) for _ in range(rng.randrange(0, 25)))
        if title and rng.random() < 0.8:
            i = rng.randrange(len(title))
            kw = title[i:rng.randrange(i, len(title) + 1)]
            kw = rng.choice((kw, kw.upper(), kw.swapcase()))
        else:
            kw = "".join(rng.choice(pool) for _ in range(rng.randrange(0, 5)))
        if kw.lower() in title.lower():
            assert st.matches(title, kw), (title, kw, st.terms(kw))


@pytest.mark.parametrize("q,noise", [
    ("f-150", "Lot of 150 folding chairs"),
    ("x-ray", "Gray plastic tray"),
    ("a/c unit", "Storage unit shelving"),
    ("t-shirts", "Lot of sweatshirts"),
])
def test_one_letter_word_is_not_thrown_away(q, noise):
    # BUG: a 1-letter word is dropped when the keyword also has a longer word, so "f-150" searches
    # "150" and "x-ray" searches "ray". The old exact match gave only the real thing; the new one
    # buries it. (No lot is lost, so the PR claim holds, but the search is worse for these.)
    assert not st.matches(noise, q), f"{q!r} matched {noise!r} through terms {st.terms(q)}"


# ── A3: the SQL half, the alert SQL and the in-memory half must agree ────────

WORDS = ["chair", "chairs", "Chairs", "STACK", "stacking", "stackable", "banquet", "table", "tables",
         "benches", "bench", "batteries", "battery", "glass", "glasses", "bus", "buses", "lot", "of",
         "40", "100", "a", "x", "f-150", "50%", "a_b", "c\\d", "café", "CAFÉ", "كراسي", "wheelchair",
         "boxes", "box", "tv", "pc", "(20)", "#4142942", "—", "'s", "o'neil", "dies", "diesel"]


def test_feed_sql_alert_sql_and_memory_filter_agree():
    rng = random.Random(42)
    for _ in range(4_000):
        title = " ".join(rng.choice(WORDS) for _ in range(rng.randrange(0, 9)))
        q = rng.choice((" ", "", "  ")).join(rng.choice(WORDS) for _ in range(rng.randrange(1, 4)))
        q = rng.choice((q, q.upper(), " " + q + " "))
        memory = bool(deals_sources.apply_filters([{"title": title}], q=q))
        where, args = public_deals.deals_query.build_where(q=q, status="all", search_fields=("title",))
        assert where.count("ILIKE") == len(args)
        feed_sql = all(_like(p, title) for p in args)
        alert_sql = all(_like(p, title) for p in st.patterns(q.strip()))    # _do_alert strips first
        assert memory == feed_sql == alert_sql, (title, q, args)


def test_alert_sql_takes_one_array_of_patterns():
    assert "deal_lots.title ILIKE ALL(%s::text[])" in platform_alerts.MATCH_SQL


def test_sold_feed_uses_the_same_rule_as_the_live_feed():
    # BUG: /deals/sold still searches the exact phrase ('%stack chairs%'), so the operator's
    # complaint ("stack chairs" finds nothing) is still true one tab over.
    _where, args = public_sold.build_where(q="stack chairs")
    assert "%stack%" in args and "%chair%" in args, args


def test_last_call_uses_the_same_rule_as_the_live_feed():
    # BUG: Last Call (memo half and SQL half) still searches the exact phrase.
    f = last_call.clean_filters(q="stack chairs")
    rows = [{"title": "Lot of 50 Black stackable chairs"}]
    assert last_call.filter_rows(rows, f) == rows


# ── A4: callers and request limits ──────────────────────────────────────────

def test_ilike_clauses_are_capped_at_max_terms():
    q = " ".join(f"word{i}" for i in range(500))
    where, args = deals_query.build_where(q=q, status="all")              # admin: title + description
    assert where.count(" OR ") == st.MAX_TERMS and len(args) == 2 * st.MAX_TERMS
    where, args = public_deals.deals_query.build_where(q=q, status="all", search_fields=("title",))
    assert len(args) == st.MAX_TERMS


def test_an_already_wildcarded_keyword_is_literal_not_a_wildcard():
    _where, args = deals_query.build_where(q="%chair%", status="all", search_fields=("title",))
    assert args == ["%chair%"]                    # the word, not '%%chair%%' and not a raw '%'
    _where, args = deals_query.build_where(q="%", status="all", search_fields=("title",))
    assert args == ["%\\%%"]


def _query_max_length(path: str, name: str):
    import importlib
    webapp = importlib.import_module("automation.web.app")
    route = next(r for r in webapp.app.routes if getattr(r, "path", None) == path)
    field = next(p for p in route.dependant.query_params if p.name == name)
    return next((m.max_length for m in field.field_info.metadata if hasattr(m, "max_length")), None)


def test_control_near_param_is_length_capped():
    assert _query_max_length("/deals/api/lots", "near") == 80


@pytest.mark.parametrize("path", ["/deals/api/lots", "/deals/api/pins"])
def test_public_keyword_param_is_length_capped(path):
    # BUG: (also on main) `q` has no max_length on the public feed and pins routes (the sold and
    # Finds routes cap it at 80). MAX_TERMS bounds the clause count, not the pattern size, and
    # every distinct q is a new key in the pins memo (next test).
    assert _query_max_length(path, "q") is not None


def test_pins_memo_is_bounded():
    # BUG: (also on main) public_deals._CACHE never evicts: one entry per distinct pins query
    # string (up to PINS_CAP points each), and `q` is free text of any length.
    public_deals.clear_cache()
    try:
        for i in range(3_000):
            public_deals._cached(f"pins:{i}", lambda: {"points": []})
        assert len(public_deals._CACHE) < 3_000
    finally:
        public_deals.clear_cache()
