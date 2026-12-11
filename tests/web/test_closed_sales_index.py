"""The two closed-sales reads share one index (migration 042) and never run together."""
import re
from pathlib import Path

from automation.web import flip_top, last_call

DDL = (Path(__file__).resolve().parents[2] / "scripts/sql/042_deal_lots_closed_sales_index.sql").read_text()
PREDICATE = ("final_bid > 0 AND outcome IN ('sold', 'low_bid') AND currency_code = 'USD'",
             "title IS NOT NULL")


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s)


def test_both_reads_repeat_the_index_predicate():
    ddl = _flat(DDL)
    for sql in (flip_top._SOLD_SQL, last_call._COMP_SALES_SQL):
        for part in PREDICATE:
            assert part in _flat(sql)
            assert part in ddl


def test_index_covers_every_column_the_reads_select():
    cols = _flat(DDL).split("INCLUDE (", 1)[1].split(")", 1)[0]
    for col in ("site", "native_id", "native_category_id", "title", "final_bid"):
        assert col in cols


def test_the_two_heavy_reads_take_the_same_lock(monkeypatch):
    seen = []
    monkeypatch.setattr(last_call, "compute", lambda: seen.append(flip_top.HEAVY_READ.locked()) or {"rows": []})
    monkeypatch.setattr(flip_top, "compute", lambda *a, **k: seen.append(flip_top.HEAVY_READ.locked()) or {"cards": []})
    last_call._refresh()
    flip_top._refresh()
    assert seen == [True, True]
    assert not flip_top.HEAVY_READ.locked()
    last_call.clear_cache()
    flip_top.clear_cache()


def test_last_call_refreshes_every_six_hours_by_default():
    assert last_call.TTL == 21600
