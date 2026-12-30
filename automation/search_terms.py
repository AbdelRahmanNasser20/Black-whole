"""Keyword search terms: one rule for the SQL half, the in-memory half and the alerts.

A typed keyword is split into words. A lot matches when EVERY word is somewhere in
the text, in any order. A plural ending is dropped, so "chairs" also finds "chair".
Every term is a piece of the typed text, so this can only add lots to what the old
exact-substring match found. Pure: no DB, no I/O.
"""
from __future__ import annotations

import re

MAX_TERMS = 8
_WORD_RX = re.compile(r"[^\W_]+")


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3]                                  # batteries -> batter(y)
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]                                  # benches -> bench
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]                                  # chairs -> chair
    return word


def terms(q: str | None) -> list[str]:
    text = (q or "").strip().lower()
    words = [_singular(w) for w in _WORD_RX.findall(text) if len(w) > 1]
    return list(dict.fromkeys(words))[:MAX_TERMS] or ([text] if text else [])


def matches(text: str | None, q: str | None) -> bool:
    hay = (text or "").lower()
    return all(t in hay for t in terms(q))


def patterns(q: str | None) -> list[str]:
    """One `%term%` LIKE pattern per term (backslash is Postgres' default LIKE escape)."""
    return ["%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            for t in terms(q)]
