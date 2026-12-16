"""SurplusLens search pages: the memo, the index rules, the privacy rules and the head of each page."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from automation import config
from automation.web import auction_guides, deals_sources, market_pages as mp, public_deals, public_sold, sold_items
from automation.web.app import app

HOST = "https://surpluslens.test"
NOW = datetime.now(timezone.utc)


def _live(i, **kw):
    return {"site": "govdeals", "native_id": f"{i}/2/3", "title": f"2015 Ford F-150 #{i}", "canonical_category": "vehicles",
            "native_category_name": "Trucks", "city": "AUSTIN", "state": "TX", "bid_count": i, "current_bid": 100 + i,
            "currency_code": "USD", "end_utc": NOW + timedelta(days=2), **kw}


def _sold(i, **kw):
    return {"source": "govdeals", "lot_key": f"{i}/2/3", "title": "2014 Ford F-150", "canonical_category": "vehicles",
            "category_name": "Trucks", "city": "Austin", "state": "TX", "closed_at": NOW - timedelta(days=i),
            "final_price": 1000 * i, "bid_count": 3, **kw}


@pytest.fixture
def rows(monkeypatch):
    live = [_live(i) for i in range(1, 13)] + [
        _live(50, title="Lot of 200 Banquet Chairs", canonical_category="seating_furniture", state="OH"),
        _live(51, title="Toyota Forklift", canonical_category="other", native_category_name="Forklifts", state="OH",
              currency_code="CAD"),
        _live(52, title="Odd thing", canonical_category="other", native_category_name="Unknown", state="18")]
    sold = [_sold(i) for i in range(1, 14)] + [_sold(90, title="Banquet chairs", canonical_category="seating_furniture")]
    sql = []

    def fetch_all(q, params=()):
        sql.append(q)
        return live if "FROM deal_lots" in q else sold
    monkeypatch.setattr(mp.db, "fetch_all", fetch_all)
    monkeypatch.setattr(deals_sources, "lots", lambda status="active", **k: [])
    return sql


@pytest.fixture
def built(rows, monkeypatch):
    monkeypatch.setattr(config, "PLATFORM_HOST", "surpluslens.test")
    monkeypatch.setattr(config, "PLATFORM_BASE_URL", HOST)
    mp._refresh()
    assert mp._state["data"]
    return mp._state["data"]


def _get(path):
    return TestClient(app, base_url=HOST, follow_redirects=False).get(path, headers={"accept": "text/html"})


def test_a_request_never_reads_the_database_and_a_cold_memo_is_a_503(monkeypatch):
    monkeypatch.setattr(mp.db, "fetch_all", lambda *a, **k: (_ for _ in ()).throw(AssertionError("DB on the request path")))
    for path in ("/auctions", "/auctions/texas", "/sold-prices", "/sold-prices/laptop"):
        r = TestClient(app).get(path)
        assert r.status_code == 503 and r.headers["retry-after"], path
    assert TestClient(app).get("/auctions/nowhere").status_code == 404      # unknown is 404 even when cold
    assert TestClient(app).get("/auction-guides").status_code == 200
    assert "/auctions</loc>" in TestClient(app).get("/sitemaps/pages.xml").text


def test_a_failed_build_keeps_the_last_good_pages(built, monkeypatch):
    monkeypatch.setattr(mp, "build", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    mp._refresh()
    assert mp._state["data"] is built


def test_reads_go_through_the_public_policy(built, rows):
    assert len(rows) == 2
    for q in rows:
        for table in ("tracked_lots", "auction_favorites", "deal_list_items"):
            assert f"FROM {table}" in q
    assert public_sold.SOLD in rows[1] and "currency = %s" in rows[1]


def test_seating_never_reaches_a_search_page(built):
    dump = str([x.lots for x in (built["live"], *built["live_cats"].values(), *built["live_states"].values())]) + str(built["sold"])
    assert "Banquet" not in dump
    assert not any("seat" in s or "chair" in s for s in (*mp.CATEGORIES, *sold_items.BY_SLUG))


def test_categories_prices_and_states(built):
    assert built["live_cats"]["vehicles"].count == 12
    assert mp.category_of("other", "Forklifts") == "heavy-equipment" and mp.category_of("other", "Unknown") is None
    assert mp.category_of("seating_furniture", "Office Equipment") is None
    forklift = built["live_states"]["OH"].lots[0]
    assert forklift["bid"] is None                          # CAD is never shown as dollars
    assert "18" not in built["live_states"]                 # not a US state
    assert built["sold_items"]["ford-f-150"]["median"] == 7000 and built["sold_items"]["ford-f-150"]["n"] == 13
    assert "laptop" not in built["sold_items"]


def test_ended_lots_drop_off_before_the_next_build(built):
    assert len(mp.live_now(built["live_cats"]["vehicles"], now=NOW)) == 12
    assert mp.live_now(built["live_cats"]["vehicles"], now=NOW + timedelta(days=3)) == []


@pytest.mark.parametrize("path", ["/auctions", "/auctions/texas", "/auctions/vehicles", "/sold-prices",
                                  "/sold-prices/ford-f-150", "/auction-guides", *(g.path for g in auction_guides.GUIDES)])
def test_every_page_has_a_full_head_and_valid_schema(built, path):
    r = _get(path)
    html = r.text
    assert r.status_code == 200
    assert html.count("<h1") == 1 and html.count("<title>") == 1
    assert re.findall(r'<link rel="canonical" href="([^"]+)"', html) == [HOST + path]
    assert 'name="robots" content="index,follow"' in html
    desc = re.search(r'<meta name="description" content="([^"]+)"', html).group(1)
    assert 50 < len(desc) < 330
    blocks = [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]
    kinds = {x["@type"] for b in blocks for x in (b if isinstance(b, list) else [b])}
    assert {"Organization", "WebSite", "BreadcrumbList"} <= kinds
    assert "LocalBusiness" not in html and "storage_note" not in html and "<img" not in html


def test_a_thin_page_stays_up_but_is_not_indexed(built):
    r = _get("/auctions/ohio")                              # one lot
    assert r.status_code == 200 and 'content="noindex,follow"' in r.text
    assert _get("/auctions/wyoming").status_code == 200     # no lots today: still no 404
    assert _get("/sold-prices/laptop").status_code == 404   # no sales: nothing true to say
    xml = _get("/sitemaps/pages.xml").text
    assert f"<loc>{HOST}/auctions/texas</loc>" in xml and "ohio" not in xml and "laptop" not in xml
    assert f"<loc>{HOST}/</loc>" in xml and "/platform</loc>" not in xml


def test_every_sitemap_page_answers_200_and_is_indexed(built, monkeypatch):
    monkeypatch.setattr(public_deals, "fetch_facets", lambda: {
        "categories": [], "states": [], "sites": [], "stats": {}, "cached_at": 0})
    for url in re.findall(r"<loc>([^<]+)</loc>", _get("/sitemaps/pages.xml").text):
        r = _get(url.removeprefix(HOST))
        assert r.status_code == 200, url
        assert "noindex" not in r.text, url
        assert re.findall(r'<link rel="canonical" href="([^"]+)"', r.text) == [url]


def test_a_title_cannot_break_out_of_the_schema_script(rows, built):
    built["live_states"]["TX"].lots[0]["title"] = "x</script><script>alert(1)</script>"
    assert "<script>alert(1)" not in _get("/auctions/texas").text


def test_landing_is_the_indexed_home_page_only_on_its_own_host(built, monkeypatch):
    html = _get("/").text
    assert "noindex" not in html and f'<link rel="canonical" href="{HOST}/">' in html
    assert 'href="/auctions/vehicles"' in html and "LocalBusiness" not in html
    monkeypatch.setattr(config, "PLATFORM_HOST", "")
    assert "noindex,nofollow" in TestClient(app).get("/platform").text


def test_feed_page_ships_links_a_crawler_can_follow(built):
    html = _get("/deals").text
    assert html.count("<h1") == 1 and "/deals/lot/2015-ford-f-150" in html and 'href="/auctions/vehicles"' in html


def test_chair_host_sends_the_new_pages_to_the_platform_host(built):
    r = TestClient(app, base_url="https://black-whole.com", follow_redirects=False).get("/sold-prices/laptop")
    assert r.status_code == 301 and r.headers["location"] == f"{HOST}/sold-prices/laptop"


def test_head_answers_like_get_without_a_body(built):
    r = TestClient(app, base_url=HOST).head("/auctions")
    assert r.status_code == 200 and r.content == b"" and r.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("title,category,slug", [
    ("2018 Ford F-150 XL", "vehicles", "ford-f-150"), ("Dell Latitude 5400", "computers_electronics", "laptop"),
    ("Pallet of 12 laptops", "general_merchandise", "laptop"), ("Toyota Forklift", "other", "forklift")])
def test_items_match(title, category, slug):
    assert slug in [i.slug for i in sold_items.classify(title, category)]


@pytest.mark.parametrize("title,category", [
    ("Laptop charging cart", "computers_electronics"), ("Ford F-150 tires and wheels", "vehicles"),
    ("Aluminum Boat with Trailer", "vehicles"), ("Dodge charger", "computers_electronics")])
def test_parts_and_lookalikes_do_not_match(title, category):
    assert sold_items.classify(title, category) == []


def test_the_build_takes_the_shared_heavy_read_lock_and_feeds_sources(rows, monkeypatch):
    from automation.web import flip_top
    held = []
    facets = {"categories": [], "states": [], "sites": [{"value": "govdeals", "name": "GovDeals", "count": 7}], "stats": {}}
    monkeypatch.setattr(public_deals, "fetch_facets", lambda: held.append(flip_top.HEAVY_READ.locked()) or facets)
    mp._refresh()
    assert held == [True] and not flip_top.HEAVY_READ.locked()
    monkeypatch.setattr(public_deals, "fetch_facets", lambda: (_ for _ in ()).throw(AssertionError("read on the request path")))
    html = TestClient(app).get("/sources").text
    assert "GovDeals" in html and "You will not find chairs" not in html


def test_category_labels_read_well_on_their_own():
    assert mp.category_label("vehicles") == "Vehicles" and mp.category_label("heavy-equipment") == "Heavy equipment"
    assert set(mp._LABELS) <= set(mp.CATEGORIES)


def test_robots_names_the_ai_crawlers_with_the_same_rules_on_both_hosts():
    import importlib
    from automation.web import scrape_guard
    web = importlib.import_module("automation.web.app")
    for path in ("/robots.txt", "/platform/robots.txt"):
        star, ai, _ = TestClient(app).get(path).text.split("\n\n")
        for bot in ("OAI-SearchBot", "GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended"):
            assert f"User-agent: {bot}\n" in ai, bot
        rules = lambda g: [l for l in g.splitlines() if not l.startswith("User-agent")]  # noqa: E731
        assert rules(ai) == rules(star) and "Allow: /" in ai       # a named crawler ignores the "*" group
        assert any(scrape_guard.TRAP_PATH.startswith(l.split(": ")[1]) for l in rules(ai) if l.startswith("Disallow"))
    assert len(set(web.AI_CRAWLERS)) == len(web.AI_CRAWLERS)


def test_llms_txt_is_served_at_the_root_of_the_platform_host(built, monkeypatch):
    r = _get("/llms.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert r.text.startswith("# ") and f"]({HOST}/sold-prices/ford-f-150): median $7,000 from 13 sales" in r.text
    assert f"]({HOST}/auctions/texas)" in r.text and "ohio" not in r.text and "Banquet" not in r.text
    mp.clear_cache()                                        # cold memo: the fixed pages, no numbers
    cold = _get("/llms.txt")
    assert cold.status_code == 200 and "/auction-guides/" in cold.text and "## Sold prices by item" not in cold.text


def test_platform_pages_carry_the_platform_search_console_tag(built):
    tag = f'<meta name="google-site-verification" content="{config.PLATFORM_GOOGLE_SITE_VERIFICATION}">'
    assert config.PLATFORM_GOOGLE_SITE_VERIFICATION and tag in _get("/").text and tag in _get("/auctions").text
    assert tag not in TestClient(app).get("/sell").text         # the chair site keeps its own tag only
