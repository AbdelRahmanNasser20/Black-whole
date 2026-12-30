"""Keyword search: every word must be in the title, in any order, plural or singular.

Live bug, 2026-12-30: the keyword was one exact substring, so "stacking chairs"
found 11 lots, "stack chairs" found 0 and "chairs" missed every "chair".
"""
from datetime import datetime, timezone

from automation import search_terms as st
from automation.web import deals_query, deals_sources, public_deals


def test_terms_split_words_and_drop_the_plural():
    assert st.terms("chairs") == ["chair"]
    assert st.terms("  Stack   CHAIRS ") == ["stack", "chair"]
    assert st.terms("benches") == ["bench"]
    assert st.terms("boxes") == ["box"]
    assert st.terms("batteries") == ["batter"]          # battery + batteries
    assert st.terms("glasses") == ["glass"]


def test_terms_keep_words_that_only_look_plural():
    assert st.terms("glass") == ["glass"]
    assert st.terms("bus") == ["bus"]
    assert st.terms("chassis") == ["chassis"]


def test_terms_never_empty_never_repeated_and_capped():
    assert st.terms("chair chairs CHAIR") == ["chair"]
    assert st.terms("f-250") == ["250"]                 # a 1-letter word narrows nothing
    assert st.terms("a") == ["a"]                       # ... unless it is all there is
    assert st.terms("%_") == ["%_"]                     # no word at all: the text itself
    assert len(st.terms(" ".join(f"word{i}" for i in range(30)))) == st.MAX_TERMS


def test_every_term_is_part_of_the_typed_text():
    # So the new match can only ADD lots to what the exact-substring search found.
    for q in ("chairs", "Stack Chairs", "batteries", "f-250", "10' x 8' boxes"):
        assert all(t in q.lower() for t in st.terms(q)), q


def test_matches_any_order_plural_or_singular():
    assert st.matches("100 Stacking Chairs - Burgundy", "stack chairs")
    assert st.matches("Chair, stack, vinyl (lot of 40)", "chairs stack")
    assert st.matches("Banquet Chair", "chairs")
    assert not st.matches("Stack of folding tables", "stack chairs")
    assert not st.matches(None, "chairs")


def test_patterns_escape_like_wildcards():
    assert st.patterns("stack chairs") == ["%stack%", "%chair%"]
    assert st.patterns("%_") == ["%\\%\\_%"]


def test_build_where_ands_one_clause_per_word():
    where, args = deals_query.build_where(q="stack chairs", status="active", search_fields=("title",))
    assert where.count("title ILIKE %s") == 2 and "(title ILIKE %s) AND (title ILIKE %s)" in where
    assert args == ["%stack%", "%chair%"]


def test_build_where_searches_each_field_for_each_word():
    where, args = deals_query.build_where(q="stack chairs", status="all")
    assert where.count("(title ILIKE %s OR description ILIKE %s)") == 2
    assert args == ["%stack%", "%stack%", "%chair%", "%chair%"]


def test_public_where_finds_the_singular():
    where, args = public_deals.build_public_where(q="chairs", status="active")
    assert "title ILIKE %s" in where and "description" not in where
    assert "%chair%" in args and "%chairs%" not in args


def _item(title):
    return {"source": "gsa", "title": title, "canonical_category": None, "state": "GA",
            "bid_count": 0, "current_bid": 1.0, "currency_code": "USD", "lat": None, "lng": None,
            "end_utc": datetime(2099, 1, 1, tzinfo=timezone.utc)}


def test_snapshot_half_matches_like_the_sql_half():
    items = [_item("Stacking chairs, lot of 60"), _item("Banquet Chair"), _item("Stack of tables")]
    got = deals_sources.apply_filters(items, q="stack chairs")
    assert [i["title"] for i in got] == ["Stacking chairs, lot of 60"]
    assert len(deals_sources.apply_filters(items, q="chairs")) == 2
