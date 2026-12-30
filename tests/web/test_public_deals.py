"""Chair-buyer isolation + paging contract for the public /deals surface.
Pure SQL-building tests; fetch_* are covered via the endpoint tests in
tests/web/test_public_deals_api.py with the DB monkeypatched."""
import re

import pytest

from automation.web import deal_lot_urls
from automation.web import public_deals as pd


def test_exclusion_where_hides_only_operator_picks_by_default():
    # Operator decision 2026-11-15: seating lots are public; his picks never are.
    where, args = pd.exclusion_where()
    assert "canonical_category" not in where and "title" not in where and args == []
    for tbl in ("tracked_lots", "auction_favorites", "deal_list_items"):
        assert f"FROM {tbl}" in where
    assert not pd.is_excluded({"canonical_category": "seating_furniture", "title": "Stacking chairs x 200"})
    assert pd.is_seating({"canonical_category": "seating_furniture", "title": "Desk"})   # the Chairs feed test is unchanged


def test_exclusion_where_names_every_operator_table(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEALS_HIDE_SEATING", "1")   # the old chair-buyer isolation, still a switch
    where, args = pd.exclusion_where()
    assert "canonical_category <> ALL(%s)" in where
    assert "COALESCE(title, '') !~* %s" in where
    for tbl in ("tracked_lots", "auction_favorites", "deal_list_items"):
        assert f"FROM {tbl}" in where
    assert args[0] == sorted(pd.EXCLUDED_CATEGORIES)
    assert args[1] == pd.EXCLUDED_TITLE_SQL_RE


def test_sql_regex_uses_postgres_word_boundary():
    # Postgres reads `\b` as backspace, so the Python-dialect regex would match
    # nothing in SQL and every chair lot would leak (live smoke, 2026-09-04).
    assert "\\b" not in pd.EXCLUDED_TITLE_SQL_RE and "\\y" in pd.EXCLUDED_TITLE_SQL_RE
    assert pd.EXCLUDED_TITLE_SQL_RE.replace("\\y", "\\b") == pd.EXCLUDED_TITLE_RE


def test_title_regex_blocks_seating_only():
    rx = re.compile(pd.EXCLUDED_TITLE_RE, re.I)
    assert rx.search("Lot of (199) Banquet Chairs")
    assert rx.search("Church pews - 40 sections")
    assert rx.search("Bar Stools, set of 12")
    assert not rx.search("Lot of (30) Lenovo Thinkpads T460")
    assert not rx.search("Wheelchair accessible van")  # 'chair' must be a whole word


def test_is_excluded_row(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEALS_HIDE_SEATING", "1")   # the old chair-buyer isolation, still a switch
    assert pd.is_excluded({"canonical_category": "seating_furniture", "title": "Desk"})
    assert pd.is_excluded({"canonical_category": "other", "title": "Stacking chairs x 200"})
    assert not pd.is_excluded({"canonical_category": "other", "title": "Vulcan fryer"})
    assert not pd.is_excluded({"canonical_category": None, "title": "Water plant pumps"})


def test_build_public_where_is_title_only_search():
    where, args = pd.build_public_where(q="laptop", status="active")
    assert "title ~* %s" in where and "description" not in where
    assert args.count("\\mlaptop") == 1


def test_public_order_rejects_private_sorts():
    assert pd.public_order("margin", None) == "ORDER BY end_utc ASC NULLS LAST"
    # `bid` ranks USD bids only (a CAD bid is not a dollar amount): tests/web/test_cad_lots.py
    assert pd.public_order("bid", "asc") == f"ORDER BY {pd.USD_BID_SQL} ASC NULLS LAST"
    assert pd.public_order("newest", None) == "ORDER BY first_seen_at DESC NULLS LAST"


def test_public_cols_never_leak_private_fields():
    # hero_image_url IS selected since 2026-11-19: it is the SOURCE site's own link and leaves
    # as `photo_url` through deals_sources.safe_photo_url (enrich_public); never our copies.
    for col in ("archived_hero_url", "gallery_urls", "description",
                "seller", "high_bidder", "raw"):
        assert col not in pd.PUBLIC_COLS


@pytest.mark.parametrize("page,per_page,expect", [(0, 25, (1, 25)), (5, 33, (5, 25)), (9999, 100, (400, 100))])
def test_page_clamping(page, per_page, expect):
    assert pd.clamp_page(page, per_page) == expect


# ───────────────────────── union of deal_lots + the other recorder sources ─────────────────────────
from datetime import datetime, timedelta, timezone  # noqa: E402

from automation.web import deals_sources as ds  # noqa: E402

NOW = datetime.now(timezone.utc)


def _gd(asset_id, *, bid, bids, hours, state="TX"):
    return {"asset_id": asset_id, "account_id": 10, "auction_id": 1, "title": f"Lot {asset_id}",
            "canonical_category": "computers_electronics", "native_category_name": "Computers",
            "city": "Houston", "state": state, "bid_count": bids, "current_bid": bid, "currency_code": "USD",
            "end_utc": NOW + timedelta(hours=hours), "outcome": None, "final_bid": None,
            "final_bid_count": None, "outcome_complete": False, "first_seen_at": NOW - timedelta(days=1),
            "lat": 29.76, "lng": -95.37}


def _snap(source, lot, *, bid, bids, hours, state="OK", lat=None, lng=None):
    return {"id": f"{source}:{lot}", "source": source, "source_name": ds.SITES[source], "source_lot_id": lot,
            "asset_id": None, "account_id": None, "auction_id": None, "title": f"Lot of (4) {lot}",
            "canonical_category": None, "native_category_name": None, "city": "Woodward", "state": state,
            "lat": lat, "lng": lng, "bid_count": bids, "current_bid": bid, "currency_code": "USD",
            "end_utc": NOW + timedelta(hours=hours), "outcome": None, "final_bid": None,
            "final_bid_count": None, "outcome_complete": False, "first_seen_at": NOW - timedelta(hours=2),
            "url": f"https://example.test/{lot}", "viewer_url": None}


class _Conn:
    """deal_lots rows for the page query, a count for the count query; records every SQL."""

    def __init__(self, rows):
        self.rows, self.seen = rows, []

    def execute(self, sql, params=()):
        self.seen.append((sql, params))
        if "FILTER" in sql:
            return type("Cur", (), {"fetchone": lambda _s: {"tracked": 100, "active": 50, "closed": 50, "no_bid": 5, "states": 3, "since": None}})()
        if "SELECT site AS value" in sql:      # the per-site facet: one GovDeals group in USD
            return type("Cur", (), {"fetchall": lambda _s: [{"value": "govdeals", "cad": False, "count": len(self.rows)}]})()
        if "GROUP BY" in sql:
            col = "canonical_category" if "SELECT canonical_category AS value" in sql else "state"
            return type("Cur", (), {"fetchall": lambda _s: [{"value": "computers_electronics" if col == "canonical_category" else "TX", "count": len(self.rows)}]})()
        if "count(*)" in sql:
            return type("Cur", (), {"fetchone": lambda _s: {"c": len(self.rows)}})()
        limit = params[-1]
        return type("Cur", (), {"fetchall": lambda _s: [dict(r) for r in self.rows[:limit]]})()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


GD = [_gd(1, bid=10, bids=0, hours=1), _gd(2, bid=500, bids=3, hours=3), _gd(3, bid=None, bids=0, hours=9)]
SNAP = [_snap("gsa", "g1", bid=100, bids=1, hours=2, lat=36.4, lng=-99.4),
        _snap("purple_wave", "p1", bid=None, bids=None, hours=5)]


@pytest.fixture
def union(monkeypatch):
    conn = _Conn(GD)
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: conn)
    monkeypatch.setattr(pd.db, "fetch_all", lambda sql, params=(): [dict(r) for r in GD if r["lat"] is not None])
    monkeypatch.setattr(ds, "lots", lambda status="active", now=None: [dict(r) for r in SNAP])
    pd.clear_cache()
    yield conn
    pd.clear_cache()


def test_page_merges_both_halves_in_sort_order(union):
    body = pd.fetch_page(sort="ends")
    assert body["total"] == 5 and body["pages"] == 1
    assert [(r["source"], r.get("asset_id") or r.get("source_lot_id")) for r in body["rows"]] == [
        ("govdeals", 1), ("gsa", "g1"), ("govdeals", 2), ("purple_wave", "p1"), ("govdeals", 3)]
    gd, gsa = body["rows"][0], body["rows"][1]
    assert gd["url"] == gd["govdeals_url"] and gd["viewer_url"] == deal_lot_urls.for_row(gd) and gd["landed_cost"] == 11.25
    assert gd["viewer_url"].startswith("/deals/lot/") and gd["viewer_url"].endswith("-govdeals-1.10.1")
    assert gsa["viewer_url"] is None and gsa["landed_cost"] is None            # no invented buyer premium
    assert (gsa["quantity"], gsa["quantity_source"], gsa["unit_bid"]) == (4, "title", 25.0)   # lot_quantity ran on the snapshot title
    # bid sorts: NULLS LAST on both halves, in both directions
    assert [r.get("current_bid") for r in pd.fetch_page(sort="bid", dir="desc")["rows"]] == [500, 100, 10, None, None]
    assert [r.get("current_bid") for r in pd.fetch_page(sort="bid", dir="asc")["rows"]] == [10, 100, 500, None, None]
    assert [r["source"] for r in pd.fetch_page(sort="newest")["rows"]][:2] == ["gsa", "purple_wave"]


def test_paging_pulls_top_n_from_sql_and_slices_the_union(union, monkeypatch):
    p1 = pd.fetch_page(sort="ends", page=1, per_page=25)
    sql, params = [x for x in union.seen if "LIMIT %s" in x[0]][-1]
    assert params[-1] == 25 and "OFFSET" not in sql and len(p1["rows"]) == 5
    union.seen.clear()
    monkeypatch.setattr(pd, "PER_PAGE_CHOICES", (2, 25, 50, 100))
    p2 = pd.fetch_page(sort="ends", page=2, per_page=2)
    assert [x for x in union.seen if "LIMIT %s" in x[0]][-1][1][-1] == 4       # N = page × per_page
    assert [r.get("asset_id") or r["source_lot_id"] for r in p2["rows"]] == [2, "p1"]
    assert p2["total"] == 5 and p2["pages"] == 3 and len(pd.fetch_page(page=3, per_page=2)["rows"]) == 1


def test_site_filter_selects_one_half(union):
    only_gd = pd.fetch_page(site="govdeals")
    assert only_gd["total"] == 3 and {r["source"] for r in only_gd["rows"]} == {"govdeals"}
    union.seen.clear()
    only_gsa = pd.fetch_page(site="gsa")
    assert union.seen == []                                                    # deal_lots is not even queried
    assert only_gsa["total"] == 1 and only_gsa["rows"][0]["source"] == "gsa"


def test_pins_union_keeps_only_mapped_points(union):
    pins = pd.fetch_pins()
    assert [(p["source"], p.get("asset_id") or p.get("source_lot_id")) for p in pins["points"]] == [
        ("govdeals", 1), ("gsa", "g1"), ("govdeals", 2), ("govdeals", 3)]
    gd, gsa = pins["points"][0], pins["points"][1]
    assert gd["viewer_url"].endswith("-govdeals-1.10.1") and gd["url"] == gd["govdeals_url"]
    assert "native_id" not in gd
    assert gsa["viewer_url"] is None and gsa["url"] == "https://example.test/g1" and gsa["source_name"] == "GSA Auctions"
    assert "raw" not in gsa and pins["capped"] is False
    assert {p["source"] for p in pd.fetch_pins(site="gsa")["points"]} == {"gsa"}


def test_facets_union_adds_sites_states_and_live_counts(union):
    f = pd.fetch_facets()
    assert [(s["value"], s["count"]) for s in f["sites"]] == [("govdeals", 3), ("gsa", 1), ("purple_wave", 1)]
    assert f["sites"][1]["name"] == "GSA Auctions"
    assert {s["value"]: s["count"] for s in f["states"]} == {"TX": 3, "OK": 2}
    assert f["stats"]["active"] == 52 and f["stats"]["states"] == 2
    assert [c["value"] for c in f["categories"]] == ["computers_electronics"]


def test_facets_survive_a_failed_snapshot_read(union, monkeypatch):
    def boom(status="active", now=None):
        raise RuntimeError("backing off")

    monkeypatch.setattr(ds, "lots", boom)
    f = pd.fetch_facets()
    assert f["sites"] == [{"value": "govdeals", "name": "GovDeals", "count": 3}] and f["stats"]["active"] == 50


def test_pins_carry_the_source_photo_and_strip_photos_removes_it(union):
    pins = pd.fetch_pins()
    assert all("photo_url" in p and "hero_image_url" not in p for p in pins["points"])
    bare = pd.strip_photos(pins)
    assert bare["capped"] is False and len(bare["points"]) == len(pins["points"])
    assert all("photo_url" not in p for p in bare["points"])
    assert all("photo_url" in p for p in pins["points"])          # the memoised payload is not changed
    page = pd.strip_photos(pd.fetch_page())
    assert page["rows"] and all("photo_url" not in r for r in page["rows"])


# ───────────────────────── sort=qty: biggest lots first ─────────────────────────
def _titled(row, title):
    return {**row, "title": title}


@pytest.fixture
def chairs(monkeypatch):
    gd = [_titled(_gd(1, bid=5, bids=0, hours=1), "Chair covers"),                       # unknown count, ends first
          _titled(_gd(2, bid=5, bids=0, hours=9), "Lot of 50 Black stackable chairs"),
          _titled(_gd(3, bid=5, bids=0, hours=3), "Lot of 2 Massage Chair"),
          _titled(_gd(4, bid=5, bids=0, hours=2), "(50) Banquet chairs")]                 # tie on 50: ends sooner
    snap = [_titled(_snap("gsa", "g1", bid=1, bids=0, hours=4), "Lot of 120 stack chairs"),
            _titled(_snap("gsa", "g2", bid=1, bids=0, hours=5), "Desk chair"),
            _titled(_snap("gsa", "g3", bid=1, bids=0, hours=6), "#4142942 - 40 Black Banquet Chairs - Lot B")]
    conn = _Conn(gd)
    monkeypatch.setattr(pd.db, "connect", lambda *a, **k: conn)
    monkeypatch.setattr(ds, "lots", lambda status="active", now=None: [dict(r) for r in snap])
    return conn


def _ids(body):
    return [r.get("asset_id") or r["source_lot_id"] for r in body["rows"]]


def test_a_keyword_sorts_biggest_lots_first_by_default(chairs):
    body = pd.fetch_page(q="chairs")
    assert body["sort"] == "qty" and "truncated" not in body and body["total"] == 7
    # 120, 50 (ends sooner), 50, 40 ("N <words> chairs": ranked, not shown as a quantity), 2, then no count by close
    assert _ids(body) == ["g1", 4, 2, "g3", 3, 1, "g2"]
    assert [r["quantity_source"] for r in body["rows"]] == ["title"] * 3 + ["default", "title"] + ["default"] * 2
    assert body["rows"][3]["quantity"] == 1 and body["rows"][3]["unit_bid"] == 1.0       # no invented $/unit
    assert not [sql for sql, _p in chairs.seen if "count(*)" in sql]     # the whole set was read: no second query


def test_an_explicit_sort_wins_over_the_keyword_default(chairs):
    body = pd.fetch_page(q="chairs", sort="ends")
    assert body["sort"] == "ends" and _ids(body)[:2] == [1, 4]
    assert pd.fetch_page(q="chairs", sort="bid")["sort"] == "bid"
    assert pd.fetch_page()["sort"] == "ends" and pd.fetch_page(sort="nope")["sort"] == "ends"
    assert pd.fetch_page(q="-cover")["sort"] == "ends"                  # only "-words" is no keyword


def test_qty_sort_pages_the_merged_set(chairs, monkeypatch):
    monkeypatch.setattr(pd, "PER_PAGE_CHOICES", (2, 25, 50, 100))
    p2 = pd.fetch_page(q="chairs", sort="qty", page=2, per_page=2)
    assert _ids(p2) == [2, "g3"] and p2["total"] == 7 and p2["pages"] == 4
    assert pd.fetch_page(q="chairs", sort="qty", dir="asc", per_page=2)["rows"][0]["asset_id"] == 3    # smallest stated first
    assert all("ORDER BY end_utc ASC" in sql for sql, _p in chairs.seen if "LIMIT %s" in sql)     # the cap read never follows `dir`


def test_qty_sort_without_a_narrowing_filter_is_refused_not_scanned(chairs):
    body = pd.fetch_page(sort="qty")
    assert body["sort"] == "ends" and "truncated" not in body
    sql, params = [x for x in chairs.seen if "LIMIT %s" in x[0]][-1]
    assert params[-1] == 25                                              # the normal top-N read, not the cap
    chairs.seen.clear()
    assert pd.fetch_page(sort="qty", state="TX")["sort"] == "qty"        # a state narrows it


def test_qty_sort_says_when_the_matching_set_is_past_the_cap(chairs, monkeypatch):
    monkeypatch.setattr(pd, "QTY_SORT_ROW_CAP", 3)
    body = pd.fetch_page(q="chairs")
    sql, params = [x for x in chairs.seen if "LIMIT %s" in x[0]][-1]
    assert params[-1] == 4 and "ORDER BY end_utc ASC" in sql             # cap + 1, soonest to close first
    assert body["truncated"] is True and body["total"] == 7              # the real count, from SQL
    assert 4 not in _ids(body) and len(body["rows"]) == 6                # the row past the cap was not ranked


def test_memo_evicts_the_oldest_entry_and_keeps_the_ttl(monkeypatch):
    pd.clear_cache()
    monkeypatch.setattr(pd, "CACHE_MAX", 3)
    calls = []
    for k in ("a", "b", "c", "a", "d"):                    # "a" is a hit; "d" pushes out the oldest ("a")
        pd._cached(k, lambda k=k: calls.append(k) or k)
    assert calls == ["a", "b", "c", "d"] and list(pd._CACHE) == ["b", "c", "d"]
    monkeypatch.setattr(pd, "CACHE_TTL", 0)                # an expired entry is reloaded in place, no growth
    pd._cached("b", lambda: calls.append("b2") or "b2")
    assert calls[-1] == "b2" and len(pd._CACHE) == 3
    pd.clear_cache()
