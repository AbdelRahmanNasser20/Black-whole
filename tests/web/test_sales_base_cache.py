"""The Sales base reads are memoised: a filter click must not read the tables again."""
from automation import customers_store, sales_map
from automation.web import readcache


def test_rows_read_once_until_a_write(monkeypatch):
    readcache.invalidate_all()
    calls = []
    monkeypatch.setattr(customers_store.db, "fetch_all", lambda sql, params=None: calls.append(sql) or [])
    customers_store._rows()
    customers_store._rows()
    assert len(calls) == 1
    readcache.invalidate_all()  # what every successful API write does
    customers_store._rows()
    assert len(calls) == 2
    readcache.invalidate_all()


def test_base_loads_every_reader_once(monkeypatch):
    readcache.invalidate_all()
    seen = []
    for name, value in (("_contacts", ["c"]), ("_inquiries", ["i"]), ("_subscribers", ["s"]),
                        ("_lots", ["l"]), ("_lot_data", (["k"], ["v"]))):
        monkeypatch.setattr(sales_map, name, lambda n=name, v=value: seen.append(n) or v)
    assert sales_map.base() == (["c"], ["i"], ["s"], ["l"], ["k"], ["v"])
    assert sorted(seen) == ["_contacts", "_inquiries", "_lot_data", "_lots", "_subscribers"]
