"""Keyword search terms: one rule for the feed SQL, the in-memory half, the alerts,
the sold feed and Last Call.

The typed keyword is split on spaces into tokens:

* a plain token is split into words, a plural ending is dropped ("chairs" -> "chair");
* a token with a 1-character piece ("f-150", "x-ray", "a/c") stays whole, punctuation and all;
* a token that starts with "-" and has 2+ letters or digits after it is a negative term.

A lot matches when EVERY term starts a word of the text (any order) and NO negative
term does: "chair" finds "Chairs" and "chair-desk", not "wheelchair". A keyword with
only negative terms is no keyword. Pure: no DB, no I/O.

Two dialects of one pattern: Postgres ARE spells "start of a word" `\\m` (and reads `\\b`
as backspace); Python `re` has no `\\m`, so it is `(?<!\\w)`.
"""
from __future__ import annotations

import re
from typing import Callable

MAX_TERMS = 8
_WORD_RX = re.compile(r"[^\W_]+")
_CONTROL_RX = re.compile(r"[\x00-\x1f\x7f]")     # NUL and the other C0 controls: Postgres refuses NUL


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3]                                  # batteries -> batter(y)
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]                                  # benches -> bench
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]                                  # chairs -> chair
    return word


def _token_terms(token: str) -> list[str]:
    words = _WORD_RX.findall(token)
    if any(len(w) == 1 for w in words):
        return [token]                                    # f-150, x-ray, a/c: one literal term
    return [_singular(w) for w in words]


def parse(q) -> tuple[list[str], list[str]]:
    """(terms every title must have, terms no title may have). Both lower-case, no repeats,
    MAX_TERMS in total. `q` may be any type (a saved search stores free JSON)."""
    text = _CONTROL_RX.sub(" ", "" if q is None else str(q)).strip().lower()
    must: dict[str, None] = {}
    must_not: dict[str, None] = {}
    for token in text.split():
        if len(must) + len(must_not) >= MAX_TERMS:
            break
        negative = token.startswith("-") and sum(c.isalnum() for c in token) >= 2
        for term in _token_terms(token[1:] if negative else token):
            if len(must) + len(must_not) < MAX_TERMS:
                (must_not if negative else must)[term] = None
    if not must and not must_not and text:
        must[text] = None                                 # no word at all ("%", "!!!"): the text itself
    if not must:
        return [], []                                     # only negative terms: not a search
    return list(must), list(must_not)


def terms(q) -> list[str]:
    return parse(q)[0]


def _anchored(term: str) -> bool:
    return term[0].isalnum()          # a term that starts with punctuation has no word start


def _py(term: str) -> str:
    return (r"(?<!\w)" if _anchored(term) else "") + re.escape(term)


def _pg(term: str) -> str:
    """Postgres ARE: a backslash before ASCII punctuation makes it literal; letters and
    digits are never escaped (`\\d`, `\\m`... are class and constraint escapes)."""
    body = "".join("\\" + c if c.isascii() and not c.isalnum() else c for c in term)
    return ("\\m" if _anchored(term) else "") + body


def matcher(q) -> Callable[[str | None], bool] | None:
    """A compiled test for one keyword (None when the keyword is no search)."""
    must, must_not = parse(q)
    if not must:
        return None
    yes = [re.compile(_py(t), re.I) for t in must]
    no = [re.compile(_py(t), re.I) for t in must_not]

    def test(text: str | None) -> bool:
        hay = text or ""
        return all(rx.search(hay) for rx in yes) and not any(rx.search(hay) for rx in no)
    return test


def matches(text: str | None, q) -> bool:
    test = matcher(q)
    return test(text) if test else True


def patterns(q) -> list[str]:
    """One Postgres regex per term the title must have: `title ~* pattern`."""
    return [_pg(t) for t in parse(q)[0]]


def excluded(q) -> list[str]:
    """One Postgres regex per negative term: `title !~* pattern`."""
    return [_pg(t) for t in parse(q)[1]]


def title_where(q, column: str = "title") -> tuple[str, list]:
    """(` AND ...` SQL, args) for one text column; ("", []) when the keyword is no search."""
    yes, no = patterns(q), excluded(q)
    sql = f" AND {column} ~* %s" * len(yes) + f" AND COALESCE({column}, '') !~* %s" * len(no)
    return sql, yes + no
