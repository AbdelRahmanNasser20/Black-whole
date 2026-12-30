"""Keyword search: every term must START a word of the title, any order, plural or singular.

Live bugs: 2026-12-30 the keyword was one exact substring ("stack chairs" found 0 lots);
the first fix matched a term anywhere, so "chairs" found "Wheelchair Ramp" and "armchair".
"""
import re
from datetime import datetime, timezone

import pytest

from automation import search_terms as st
from automation.web import deals_query, deals_sources, public_deals


def pg_re(pattern: str):
    """A `search_terms` Postgres pattern as a Python regex (`\\m` = start of a word)."""
    head = r"(?<!\w)(?=\w)" if pattern.startswith("\\m") else ""
    return re.compile(head + pattern.removeprefix("\\m"), re.I)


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


def test_terms_never_repeated_and_capped():
    assert st.terms("chair chairs CHAIR") == ["chair"]
    assert st.terms("a") == ["a"]
    assert st.terms("%_") == ["%_"]                     # no word at all: the text itself
    assert len(st.terms(" ".join(f"word{i}" for i in range(30)))) == st.MAX_TERMS


@pytest.mark.parametrize("q,terms", [
    ("f-150", ["f-150"]), ("x-ray", ["x-ray"]), ("a/c unit", ["a/c", "unit"]),
    ("T-Shirts", ["t-shirts"]), ("f-250 trucks", ["f-250", "truck"]),
])
def test_a_token_with_a_one_letter_piece_stays_whole(q, terms):
    assert st.terms(q) == terms


def test_a_term_matches_at_the_start_of_a_word_only():
    assert st.matches("100 Stacking Chairs - Burgundy", "stack chairs")
    assert st.matches("Chair, stack, vinyl (lot of 40)", "chairs stack")
    assert st.matches("Banquet Chair", "chairs")
    assert st.matches("Student chair-desk combo", "chair")
    assert st.matches("(42) Double Padded Stackable Chairs", "padded chairs")
    assert not st.matches("Folding Wheelchair Ramp", "chairs")
    assert not st.matches("Leather armchair", "chair")
    assert not st.matches("Stack of folding tables", "stack chairs")
    assert not st.matches(None, "chairs")
    assert st.matches("Enea Lottus Designer Chair", "lot")       # it does start the word: ranking's job


def test_a_kept_token_is_literal_and_starts_a_word():
    assert st.matches("2015 Ford F-150 XL", "f-150") and not st.matches("Lot of 150 folding chairs", "f-150")
    assert st.matches("X-Ray viewer", "x-ray") and not st.matches("Gray plastic tray", "x-ray")
    assert st.matches("Portable A/C unit", "a/c unit") and not st.matches("Storage unit shelving", "a/c unit")
    assert not st.matches("Lot of sweatshirts", "t-shirts")
    assert not st.matches("Pontiac/Chevy parts", "a/c")           # "c/C": the term must start a word


def test_negative_terms():
    assert st.parse("chairs -cover -wheel") == (["chair"], ["cover", "wheel"])
    assert st.parse("chairs -covers") == (["chair"], ["cover"])   # same stem as a positive word
    assert st.matches("Lot of 50 stack chairs", "chairs -cover")
    assert not st.matches("100-Pc Chair Covers", "chairs -cover")
    assert not st.matches("Chair with wheels", "chairs -cover -wheel")
    assert st.matches("Chair, recovered seat", "chairs -cover")   # a negative term starts a word too
    assert st.parse("chairs -x") == (["chair", "-x"], [])         # one letter: not a negative term
    assert st.excluded("chairs -cover") == ["\\mcover"] and st.patterns("chairs -cover") == ["\\mchair"]


@pytest.mark.parametrize("q", ["-cover", "-cover -wheel", "  -chairs "])
def test_only_negative_terms_is_no_search(q):
    assert st.parse(q) == ([], []) and st.patterns(q) == [] and st.excluded(q) == []
    assert st.matcher(q) is None
    where, args = deals_query.build_where(q=q, status="all", search_fields=("title",))
    assert (where, args) == ("TRUE", [])
    items = [{"title": "Chair covers"}]
    assert deals_sources.apply_filters(items, q=q) == items


@pytest.mark.parametrize("q", [100, 3.5, True, ["chairs"], {"a": 1}])
def test_a_keyword_of_any_type_is_read_as_text(q):
    assert st.terms(q) and st.patterns(q)
    assert isinstance(st.matches("Lot of 100 chairs", q), bool)


def test_control_characters_never_reach_a_pattern():
    for q in ("\x00", "a\x00b chairs", "chairs\x07", "\x1f\x7f"):
        assert all(not re.search(r"[\x00-\x1f\x7f]", p) for p in st.patterns(q) + st.excluded(q)), q
    assert st.terms("\x00") == [] and st.terms("chairs\x00") == ["chair"]


@pytest.mark.parametrize("ch", list("([\\*+?{|^$.)]}"))
def test_regex_metacharacters_are_literal_in_both_dialects(ch):
    q = f"a{ch}b"                                       # 1-letter pieces: kept whole, so the character is in the term
    (pattern,) = st.patterns(q)
    assert pattern == "\\ma\\" + ch + "b"               # Postgres: every ASCII punctuation mark escaped
    for title, want in ((f"x A{ch}B y", True), ("x ab y", False), ("x aXb y", False), (f"xa{ch}b", False)):
        assert st.matches(title, q) is want, (title, q)
        assert bool(pg_re(pattern).search(title)) is want, (title, pattern)
    (alone,) = st.patterns(ch)                          # the character alone: literal, no word start
    assert alone == "\\" + ch and st.matches(f"50{ch}off", ch) and not st.matches("chairs", ch)


def test_patterns_are_postgres_word_start_regexes():
    assert st.patterns("stack chairs") == ["\\mstack", "\\mchair"]
    assert st.patterns("f-150") == ["\\mf\\-150"]
    assert st.patterns("%_") == ["\\%\\_"]
    assert st.patterns("café") == ["\\mcafé"]            # a letter is never escaped
    assert not any("\\b" in p for p in st.patterns("stack chairs f-150"))     # backspace in Postgres


def test_build_where_ands_one_clause_per_word():
    where, args = deals_query.build_where(q="stack chairs", status="active", search_fields=("title",))
    assert where.count("title ~* %s") == 2 and "(title ~* %s) AND (title ~* %s)" in where
    assert args == ["\\mstack", "\\mchair"]


def test_build_where_searches_each_field_for_each_word():
    where, args = deals_query.build_where(q="stack chairs", status="all")
    assert where.count("(title ~* %s OR description ~* %s)") == 2
    assert args == ["\\mstack", "\\mstack", "\\mchair", "\\mchair"]


def test_build_where_negative_term_is_null_safe_on_every_field():
    where, args = deals_query.build_where(q="chairs -cover", status="all")
    assert "(COALESCE(title, '') !~* %s AND COALESCE(description, '') !~* %s)" in where
    assert args == ["\\mchair", "\\mchair", "\\mcover", "\\mcover"]


def test_public_where_finds_the_singular():
    where, args = public_deals.build_public_where(q="chairs", status="active")
    assert "title ~* %s" in where and "description" not in where
    assert "\\mchair" in args


def _item(title):
    return {"source": "gsa", "title": title, "canonical_category": None, "state": "GA",
            "bid_count": 0, "current_bid": 1.0, "currency_code": "USD", "lat": None, "lng": None,
            "end_utc": datetime(2099, 1, 1, tzinfo=timezone.utc)}


def test_snapshot_half_matches_like_the_sql_half():
    items = [_item("Stacking chairs, lot of 60"), _item("Banquet Chair"), _item("Stack of tables"),
             _item("Wheelchair"), _item("Chair covers")]
    got = deals_sources.apply_filters(items, q="stack chairs")
    assert [i["title"] for i in got] == ["Stacking chairs, lot of 60"]
    assert len(deals_sources.apply_filters(items, q="chairs")) == 3
    assert len(deals_sources.apply_filters(items, q="chairs -cover")) == 2
