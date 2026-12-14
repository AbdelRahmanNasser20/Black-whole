"""Wave 4 storefront UI: does the markup actually render, in both states?

Same offline shape as ``tests/web/test_reserve.py`` — ``TestClient`` built
WITHOUT a ``with`` block so the lifespan never runs, and every DB call site
monkeypatched. These are Jinja smoke tests: they prove each template compiles
and that the two feature gates (``freight.enabled``, ``reserve_enabled``)
actually change what a buyer sees, rather than re-testing the endpoints those
templates call (covered in test_freight_endpoint.py / test_reserve.py).
"""
import sys

import pytest
from fastapi.testclient import TestClient

from automation import config as config_mod
from automation import deposits, inventory, site_settings, stripe_gateway
import importlib
web_app = importlib.import_module("automation.web.app")
from automation.web.app import app

app_module = sys.modules["automation.web.app"]


@pytest.fixture(autouse=True)
def _dark_by_default(monkeypatch):
    monkeypatch.setattr(config_mod, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config_mod, "STRIPE_WEBHOOK_SECRET", "")
    monkeypatch.setattr(
        site_settings, "get_all",
        lambda: {"deposit_pct": 0.15, "deposit_min_usd": 200},
    )


def _lit(monkeypatch):
    monkeypatch.setattr(config_mod, "STRIPE_SECRET_KEY", "sk_test_unit")


def _client():
    return TestClient(app, base_url="https://testserver")


def make_lot(**over) -> dict:
    lot = {
        "lot_id": "31225",
        "title": "Mity-Lite folding chairs",
        "status": "listed",
        "price_per_chair": 12,
        "quantity_remaining": 400,
        "quantity_original": 945,
        "city": "Boise",
        "state": "ID",
        "zip_code": "83702",
        "hero_image_url": "https://cdn.example/31225.jpg",
        "image_urls": ["https://cdn.example/31225/00.jpg"],
    }
    lot.update(over)
    return lot


@pytest.fixture
def lot(monkeypatch):
    row = make_lot()
    monkeypatch.setattr(
        inventory, "get",
        lambda lot_id: dict(row) if lot_id == row["lot_id"] else None,
    )
    return row


# ───────────────────────── lot detail — freight widget ──────────────────────

def test_freight_widget_renders_on_a_locatable_lot(lot):
    r = _client().get("/listings/31225")
    assert r.status_code == 200
    assert "FREIGHT TO YOUR ZIP" in r.text
    assert 'id="freight-widget"' in r.text
    assert 'data-lot-id="31225"' in r.text
    assert 'data-default-qty="400"' in r.text
    assert "ESTIMATE — FINALIZED AT SHIP TIME" in r.text
    assert "LOCAL PICKUP ALWAYS FREE" in r.text
    # The plain fallback row must NOT also be there.
    assert "freight quoted on request" not in r.text
    # One step: ZIP, chairs, email and phone are all asked BEFORE the price.
    widget = r.text.split('id="freight-widget"')[1].split("fw-framing")[0]
    for field in ('name="dest_zip"', 'name="quantity"', 'name="email"', 'name="phone"'):
        assert field in widget, field
    assert widget.count("<form") == 1          # no second "email me this" step
    assert 'type="tel"' in widget and 'type="email"' in widget


@pytest.mark.parametrize(
    "patch", [{"zip_code": None, "state": None}, {"status": "sold_out"}]
)
def test_unlocatable_or_sold_lots_lose_the_widget(lot, patch):
    lot.update(patch)
    r = _client().get("/listings/31225")
    assert r.status_code == 200
    assert 'id="freight-widget"' not in r.text
    # A sold lot drops the pickup row entirely; an unlocatable live one keeps it.
    if patch.get("status") != "sold_out":
        assert "Local pickup free · freight quoted on request" in r.text


# ───────────────────────── lot detail — reserve CTA ─────────────────────────

def test_reserve_cta_replaces_the_lead_form_button_when_lit(monkeypatch, lot):
    _lit(monkeypatch)
    r = _client().get("/listings/31225")
    assert "RESERVE WITH DEPOSIT →" in r.text
    assert 'href="/reserve/31225"' in r.text
    assert "ASK A QUESTION" in r.text
    assert "I WANT THIS LOT" not in r.text


def test_dark_mode_keeps_the_original_cta(lot):
    r = _client().get("/listings/31225")
    assert "RESERVE WITH DEPOSIT" not in r.text
    assert "I WANT THIS LOT →" in r.text


@pytest.mark.parametrize(
    "patch",
    [{"price_per_chair": None}, {"quantity_remaining": 0}, {"status": "sold_out"}],
)
def test_unreservable_lots_keep_the_original_cta_even_when_lit(
    monkeypatch, lot, patch
):
    _lit(monkeypatch)
    lot.update(patch)
    r = _client().get("/listings/31225")
    assert "RESERVE WITH DEPOSIT" not in r.text
    assert ("FIND ME ONE LIKE THIS →" in r.text) or ("I WANT THIS LOT →" in r.text)


# ──────────────────────────── reserve page ──────────────────────────────────

def test_reserve_page_carries_the_form_contract(monkeypatch, lot):
    _lit(monkeypatch)
    r = _client().get("/reserve/31225")
    assert r.status_code == 200
    assert 'id="reserve-form"' in r.text
    assert 'data-endpoint="/reserve/31225/checkout"' in r.text
    assert 'data-pct="0.15"' in r.text
    assert 'data-min-cents="20000"' in r.text
    assert 'data-max-qty="400"' in r.text
    for el in ("quote-subtotal", "quote-due-now", "quote-balance"):
        assert f'id="{el}"' in r.text
    assert "CONTINUE TO SECURE PAYMENT →" in r.text
    assert 'href="/terms#deposits"' in r.text
    assert 'href="/listings/31225"' in r.text          # back-link to the lot


def test_reserve_page_shows_the_cancel_hook(monkeypatch, lot):
    """`canceled=1` is what Stripe's cancel_url sends back."""
    _lit(monkeypatch)
    assert 'data-canceled="1"' in _client().get("/reserve/31225?canceled=1").text
    assert 'data-canceled="0"' in _client().get("/reserve/31225").text


# ──────────────────────────── success page ──────────────────────────────────

def _deposit(**over) -> dict:
    row = {
        "id": 7, "lot_id": "31225", "kind": "deposit", "quantity": 30,
        "subtotal_cents": 300000, "amount_cents": 45000, "status": "paid",
    }
    row.update(over)
    return row


@pytest.mark.parametrize(
    "status,expected,absent",
    [
        ("paid", "DEPOSIT RECEIVED — LOT LOCKED", "BANK TRANSFER INITIATED"),
        ("processing", "BANK TRANSFER INITIATED", "LOT LOCKED"),
    ],
)
def test_success_page_states(monkeypatch, status, expected, absent):
    _lit(monkeypatch)
    monkeypatch.setattr(
        deposits, "get_by_session", lambda sid: _deposit(status=status)
    )
    r = _client().get("/reserve/success?session_id=cs_1")
    assert r.status_code == 200
    assert expected in r.text
    assert absent not in r.text
    assert "#7" in r.text                       # the reference
    assert "$450.00" in r.text                  # amount, in dollars
    assert "$2,550.00" in r.text                # balance at delivery
    assert 'href="/listings/31225"' in r.text


# ──────────────────────────────── terms ─────────────────────────────────────

def test_terms_page_anchors_and_policy():
    r = _client().get("/terms")
    assert r.status_code == 200
    assert 'id="deposits"' in r.text
    assert 'id="freight"' in r.text
    assert stripe_gateway.REFUND_POLICY_SHORT in r.text
    assert "Fully refundable" in r.text


def test_footer_links_the_terms_everywhere():
    assert 'href="/terms#deposits"' in _client().get("/terms").text


# ─────────────────────────────── privacy ────────────────────────────────────

def test_privacy_page_renders_with_contact_details(monkeypatch):
    monkeypatch.setattr(config_mod, "ALERTS_POSTAL_ADDRESS", "1 Test St, Phoenix, AZ 85054")
    monkeypatch.setattr(config_mod, "PUBLIC_CONTACT_PHONE", "(555) 010-0000")
    r = _client().get("/privacy")
    assert r.status_code == 200
    for anchor in ('id="collect"', 'id="use"', 'id="choices"'):
        assert anchor in r.text
    assert "We do not sell your information" in r.text
    assert "(555) 010-0000" in r.text
    assert "1 Test St, Phoenix, AZ 85054" in r.text


def test_privacy_and_footer_carry_a2p_legal_name_and_sms_clause():
    # A2P 10DLC: carriers match the legal name on the site and need an SMS clause.
    r = _client().get("/privacy")
    assert 'id="sms"' in r.text
    assert "will not be shared with any third parties" in r.text
    assert "Black whole LLC" in r.text
    assert "Black whole LLC" in _client().get("/").text
    assert "Black whole LLC" in _client().get("/terms").text


def test_privacy_page_hides_missing_contact_details(monkeypatch):
    monkeypatch.setattr(config_mod, "ALERTS_POSTAL_ADDRESS", "")
    monkeypatch.setattr(config_mod, "PUBLIC_CONTACT_PHONE", "")
    r = _client().get("/privacy")
    assert r.status_code == 200
    assert "By mail" not in r.text
    assert "call or" not in r.text


def test_footer_links_the_privacy_policy():
    assert 'href="/privacy"' in _client().get("/terms").text


def test_sitemap_lists_the_policy_pages(monkeypatch):
    monkeypatch.setattr(inventory, "list_public", lambda: [])
    monkeypatch.setattr(inventory, "list_sold_showcase", lambda: [])
    body = _client().get("/sitemap.xml").text
    assert "/privacy</loc>" in body and "/terms</loc>" in body


# ─────────────────────────────── landing copy ───────────────────────────────

@pytest.fixture
def landing(monkeypatch):
    monkeypatch.setattr(
        inventory, "stats",
        lambda: {"lots": 3, "chairs": 900, "cities": 2, "moved": 4900},
    )
    monkeypatch.setattr(inventory, "list_public", lambda: [])
    monkeypatch.setattr(inventory, "get", lambda lot_id: None)


def test_landing_copy_follows_the_gate(monkeypatch, landing):
    dark = _client().get("/")
    assert "Pay on collection — no deposit games." in dark.text
    _lit(monkeypatch)
    lit = _client().get("/")
    assert "Lock your lot with a refundable deposit" in lit.text
    assert "no deposit games" not in lit.text


def test_terms_returns_policy_section():
    t = _client().get("/terms").text
    assert 'id="returns"' in t
    for head in ("ALL SALES FINAL", "SEE THEM FIRST", "NOT AS DESCRIBED", "FREIGHT DAMAGE",
                 "BUYING WITHOUT SEEING", "HOLD PERIOD", "PAYMENT RETURNS", "ALREADY COVERED"):
        assert head in t
    assert "14 days" in t and "2 business days" in t
    assert 'href="/terms#returns"' in t  # footer


def test_returns_short_link_redirects_to_terms_anchor():
    r = _client().get("/returns", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/terms#returns"


# ───────────────────────────── phone contact ────────────────────────────────

def test_phone_defaults_to_the_google_voice_number(monkeypatch):
    import os, subprocess
    env = {k: v for k, v in os.environ.items() if k != "PUBLIC_CONTACT_PHONE"}
    out = subprocess.run(
        [sys.executable, "-c", "from automation import config; print(config.PUBLIC_CONTACT_PHONE)"],
        env=env, capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()[-1]
    assert out == "(619) 407-8945"


def test_landing_contact_offers_call_and_text(monkeypatch):
    assert web_app.PUBLIC_CONTACT["tel"] == "+16194078945"
    monkeypatch.setattr(inventory, "list_public", lambda: [])
    monkeypatch.setattr(inventory, "list_sold_showcase", lambda: [])
    html = _client().get("/").text
    assert 'href="tel:+16194078945"' in html
    assert 'href="sms:+16194078945"' in html


# ───────────────────── landing hero: moving photos + quote form ─────────────

def _lot_with_photo(n):
    return {"lot_id": f"L{n}", "title": f"Lot {n}", "status": "live",
            "quantity_remaining": 100, "price_per_chair": 20.0,
            "city": "Atlanta", "state": "GA",
            "hero_image_url": f"https://cdn.example.com/p/{n}.jpg", "image_urls": []}


def _hero_more(hero: str) -> list:
    """The photos site.js adds after `load` ([src, srcset, full] each)."""
    import html as _html
    import json
    raw = hero.split('data-shots="', 1)[1].split('"', 1)[0]
    return json.loads(_html.unescape(raw))


def test_landing_hero_has_no_form_and_shop_goes_to_the_map(landing):
    html = _client().get("/").text
    hero = html.split('<section class="hero', 1)[1].split("</section>", 1)[0]
    assert "<form" not in hero                           # the ZIP-less quote form is gone
    assert '<a href="/map" class="btn btn-primary">SHOP AVAILABLE CHAIRS</a>' in hero


def test_landing_hero_shows_moving_lot_photos_when_lots_have_them(monkeypatch, landing):
    from automation.web import readcache
    readcache.invalidate_all()
    monkeypatch.setattr(inventory, "list_public", lambda: [_lot_with_photo(n) for n in range(6)])
    html = _client().get("/").text
    readcache.invalidate_all()
    hero = html.split('<section class="hero', 1)[1].split("</section>", 1)[0]
    assert "hero--media" in html
    assert hero.count('class="hero-shot"') == 1          # one photo in the HTML (the LCP)…
    assert len(_hero_more(hero)) == 5                    # …the rest wait for `load`: 4 lots + 2 stock rooms
    assert "https://cdn.example.com/p/0.jpg" in hero
    assert "animation-duration: 36s" in hero             # 6 s per photo


def test_landing_hero_stock_rooms_play_last_and_are_served(landing):
    html = _client().get("/").text
    hero = html.split('<section class="hero', 1)[1].split("</section>", 1)[0]
    assert hero.index("hero/banquet-room.jpg") < hero.index("hero/white-tables.jpg")
    for name in ("banquet-room.jpg", "white-tables.jpg"):
        assert _client().get(f"/static/site/hero/{name}").status_code == 200


def test_landing_hero_plays_the_picked_photos_in_the_operators_order(monkeypatch, landing):
    from automation.web import readcache
    readcache.invalidate_all()
    monkeypatch.setattr(inventory, "list_public", lambda: [_lot_with_photo(n) for n in range(6)])
    galleries = {
        "31225-atl": [f"https://cdn.example.com/p/boise/{n}.jpg" for n in range(8)],
        "blue-silver-frame-3000": [f"https://cdn.example.com/p/blue/{n}.jpg" for n in range(4)],
    }
    monkeypatch.setattr(inventory, "get", lambda lot_id: {
        "lot_id": lot_id, "hero_image_url": galleries[lot_id][0], "image_urls": galleries[lot_id]})
    html = _client().get("/").text
    readcache.invalidate_all()
    hero = html.split('<section class="hero', 1)[1].split("</section>", 1)[0]
    order = [hero.index(u) for u in ("boise/0.jpg", "boise/2.jpg", "blue/0.jpg", "boise/1.jpg")]
    assert order == sorted(order)                        # hall, tables, blue, classroom
    assert hero.count('class="hero-shot"') == 1
    assert [full for _src, _set, full in _hero_more(hero)][:3] == [
        "https://cdn.example.com/p/boise/2.jpg", "https://cdn.example.com/p/blue/0.jpg",
        "https://cdn.example.com/p/boise/1.jpg"]
    assert hero.index("boise/1.jpg") < hero.index("hero/banquet-room.jpg")   # stock rooms play last
    assert "cdn.example.com/p/0.jpg" not in hero         # picks win over the featured lots


# ──────────────── SITE-SPEED: small photos, one hero, fonts, memo ───────────

R2 = "https://pub-x.r2.dev/p/tok"


@pytest.fixture
def disguised_lot(monkeypatch, lot):
    lot.update(hero_image_url=f"{R2}/h.jpg?v=aa",
               image_urls=[f"{R2}/a.jpg?v=bb", f"{R2}/b.jpg?v=cc"])
    return lot


def test_detail_main_photo_is_a_small_copy_with_srcset_and_high_priority(disguised_lot):
    html = _client().get("/listings/31225").text
    main = html.split('id="gal-main-img"', 1)[1].split(">", 1)[0]
    assert f'src="{R2}/h.w800.jpg?v=aa"' in main
    assert f'srcset="{R2}/h.w320.jpg?v=aa 320w, {R2}/h.w800.jpg?v=aa 800w"' in main
    assert 'fetchpriority="high"' in main
    assert 'loading="lazy"' not in main
    assert f'data-full="{R2}/h.jpg?v=aa"' in main            # onerror falls back to the full photo
    assert '<link rel="preconnect" href="https://pub-x.r2.dev">' in html


def test_detail_thumbnails_use_the_320_copy_and_click_to_the_full_photo(disguised_lot):
    html = _client().get("/listings/31225").text
    thumbs = html.split('class="gal-thumbs"', 1)[1].split("</div>", 1)[0]
    assert f'data-src="{R2}/a.jpg?v=bb"' in thumbs            # site.js swaps the full photo in on click
    assert f'src="{R2}/a.w320.jpg?v=bb"' in thumbs
    assert 'fetchpriority="low"' in thumbs
    assert f'<img src="{R2}/a.jpg' not in thumbs


def test_detail_photo_without_copies_renders_unchanged(lot):
    html = _client().get("/listings/31225").text
    main = html.split('id="gal-main-img"', 1)[1].split(">", 1)[0]
    assert 'src="https://cdn.example/31225.jpg"' in main      # legacy key: full URL, no srcset
    assert "srcset" not in main and "onerror" not in main


def test_listings_cards_stay_lazy_and_use_copies(monkeypatch):
    # The /listings LCP is the page text. Eager card photos fought site.css for
    # the slow link and pushed first paint from 2.8 s to 4.6 s (weak phone lab).
    rows = [dict(make_lot(lot_id=f"L{n}", hero_image_url=f"{R2}/{n}.jpg", image_urls=[]))
            for n in range(4)]
    monkeypatch.setattr(inventory, "list_public", lambda: [dict(r) for r in rows])
    monkeypatch.setattr(inventory, "list_sold_showcase", lambda: [])
    html = _client().get("/listings").text
    grid = html.split('id="lot-grid"', 1)[1]
    imgs = [chunk.split(">", 1)[0] for chunk in grid.split("<img")[1:5]]
    assert all('loading="lazy"' in i and 'fetchpriority' not in i for i in imgs)
    assert f'src="{R2}/0.w800.jpg"' in imgs[0] and 'srcset=' in imgs[0]


def test_public_pages_self_host_fonts_admin_keeps_google(landing, lot):
    for path in ("/", "/listings/31225"):
        html = _client().get(path).text
        assert "fonts.googleapis.com" not in html
        assert 'href="/static/site/fonts/archivo-black.woff2" as="font"' in html
    css = _client().get("/static/site/site.css").text
    assert "font-display: swap" in css and "size-adjust" in css
    for name in ("archivo-black", "fraunces", "jetbrains-mono"):
        assert _client().get(f"/static/site/fonts/{name}.woff2").status_code == 200
    from pathlib import Path
    base = (Path(app_module.__file__).parent / "templates" / "_base.html").read_text()
    assert "fonts.googleapis.com" in base                   # admin shell unchanged


def test_listings_and_detail_are_memoised_but_every_view_is_tracked(monkeypatch, lot):
    reads = {"list": 0, "get": 0}
    tracked = []
    monkeypatch.setattr(app_module.visits, "track",
                        lambda request, lot_id=None: tracked.append(lot_id))

    def _sold():  # only /listings reads the sold showcase
        reads["list"] += 1
        return []
    monkeypatch.setattr(inventory, "list_public", lambda: [make_lot()])
    monkeypatch.setattr(inventory, "list_sold_showcase", _sold)
    real_get = inventory.get

    def _get(lot_id):
        reads["get"] += 1
        return real_get(lot_id)
    monkeypatch.setattr(inventory, "get", _get)

    for _ in range(2):
        assert _client().get("/listings").status_code == 200
    assert reads["list"] == 1                               # one DB read per minute
    for _ in range(2):
        assert _client().get("/listings/31225").status_code == 200
    assert reads["get"] == 1
    assert tracked == [None, None, "31225", "31225"]       # visits.track runs outside the memo
    reads["list"] = 1                                       # the lot page may read it too (nearby, city crumb)

    from automation.web import readcache
    readcache.invalidate_all()                              # what an API write does
    _client().get("/listings")
    assert reads["list"] == 2


def test_detail_404_is_not_cached_as_a_page(monkeypatch, lot):
    tracked = []
    monkeypatch.setattr(app_module.visits, "track",
                        lambda request, lot_id=None: tracked.append(lot_id))
    from automation.web import readcache
    before = readcache.stats()["entries"]
    for n in range(3):
        assert _client().get(f"/listings/nope-{n}").status_code == 404
    assert tracked == [None, None, None]
    assert readcache.stats()["entries"] == before          # an unknown URL leaves no memo entry


def test_hero_srcset_has_no_full_size_candidate(monkeypatch, landing):
    # A 390 px DPR-3 phone wants ~1170 px; with the full photo listed it would
    # skip the 800 px copy. The hero sits under a dark gradient — 800 is enough.
    galleries = {"31225-atl": [f"{R2}/boise{n}.jpg?v=1" for n in range(3)],
                 "blue-silver-frame-3000": [f"{R2}/blue0.jpg?v=2"]}
    monkeypatch.setattr(inventory, "get", lambda lot_id: {
        "lot_id": lot_id, "hero_image_url": galleries[lot_id][0], "image_urls": galleries[lot_id]})
    hero = _client().get("/").text.split('<section class="hero', 1)[1].split("</section>", 1)[0]
    lead = hero.split('<img class="hero-shot"', 1)[1].split(">", 1)[0]
    assert f'srcset="{R2}/boise0.w320.jpg?v=1 320w, {R2}/boise0.w800.jpg?v=1 800w"' in lead
    assert "1560w" not in hero
    assert all(full not in srcset for _src, srcset, full in _hero_more(hero))   # copies only
