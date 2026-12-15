"""Routes for the SurplusLens search pages (read model: `market_pages`).

    GET /auctions                  hub: every category and state
    GET /auctions/{slug}           one category or one state
    GET /sold-prices               hub: every item with a price page
    GET /sold-prices/{slug}        one item: what it sells for
    GET /auction-guides[/{slug}]   written guides (`auction_guides`)
    GET /sitemaps/pages.xml        every indexable page above

No handler reads the database: the pages come from a memo built in a background
thread. Before the first build a page answers 503 + Retry-After ("come back
soon" to a crawler), never a 404 and never an empty page.
"""
from __future__ import annotations

import importlib
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from .. import config
from deals.fees import SITE_BUYER_PREMIUM
from . import auction_guides, market_pages as mp, sold_items

router = APIRouter()
CACHE = {"Cache-Control": "public, max-age=300, s-maxage=1800"}
STATIC_PAGES = ("/sources", "/platform/how-it-works")


def home_path() -> str:
    """The landing's public path: "/" on its own host, "/platform" on a shared one."""
    return "/" if config.PLATFORM_HOST else "/platform"


def usd(v) -> str:
    return "—" if v is None else f"${v:,.0f}"


def _render(request: Request, name: str, ctx: dict) -> HTMLResponse:
    app = importlib.import_module("automation.web.app")         # lazy: app imports this module
    base = config.PLATFORM_BASE_URL
    return app.templates.TemplateResponse(request, name, {
        "base_url": base, "canonical_url": base + request.url.path, "robots_index": True, "usd": usd,
        "states": mp.STATES, "categories": mp.CATEGORIES, "items": sold_items.BY_SLUG,
        "state_path": mp.state_path, "category_path": mp.category_path, "item_path": mp.item_path,
        "source_name": mp.source_name, **ctx}, headers=CACHE)


def _data() -> dict:
    d = mp.data()
    if d is None:
        raise HTTPException(503, "This page is loading. Try again in a minute.",
                            headers={"Retry-After": "120", "Cache-Control": "no-store"})
    return d


def _a(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _itemlist(name: str, rows: list[dict]) -> dict:
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name, "numberOfItems": len(rows),
            "itemListElement": [{"@type": "ListItem", "position": i, "name": r["title"],
                                 "url": config.PLATFORM_BASE_URL + r["url"]}
                                for i, r in enumerate((r for r in rows if r["url"]), 1)]}


def _faq_ld(faq: list[tuple[str, str]]) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}


def _price_ld(name: str, description: str, s: dict) -> dict:
    url = config.PLATFORM_BASE_URL
    return {"@context": "https://schema.org", "@type": "Dataset", "name": name, "description": description,
            "creator": {"@type": "Organization", "name": config.PLATFORM_BRAND, "url": url},
            "temporalCoverage": f"{s['since'].isoformat()}/{s['until'].isoformat()}", "isAccessibleForFree": True,
            "variableMeasured": [{"@type": "PropertyValue", "name": n, "value": round(v, 2), "unitCode": "USD"}
                                 for n, v in (("Median sold price", s["median"]), ("25th percentile", s["p25"]),
                                              ("75th percentile", s["p75"]))]}


@router.get("/auctions", response_class=HTMLResponse)
def auctions_hub(request: Request):
    d = _data()
    cats = sorted(((s, p) for s, p in d["live_cats"].items()), key=lambda x: -x[1].count)
    sts = [(c, d["live_states"][c]) for c in mp.STATES if c in d["live_states"]]
    return _render(request, "market_hub.html", {
        "d": d, "cats": cats, "sts": sts, "lots": mp.live_now(d["live"], limit=12)})


@router.get("/auctions/{slug}", response_class=HTMLResponse)
def auctions_page(request: Request, slug: str):
    known = slug in mp.CATEGORIES or slug in mp.STATE_SLUGS
    if not known:
        raise HTTPException(404, "no such page")
    d = _data()
    kind, key, page = mp.live_page(d, slug)
    lots = mp.live_now(page)
    if kind == "state":
        name = mp.STATES[key]
        sold = d["sold_states"].get(key)
        title = f"{name} Government Surplus Auctions"
        h1 = f"{name} government surplus auctions"
        feed = f"/deals?state={key}"
        top = ", ".join(c for c, _ in page.cities.most_common(3))
        intro = (f"{_a(page.count, 'live lot')} in {name} from {_a(len(page.sites), 'auction site')}, in one list."
                 + (f" Most of them are in {top}." if top else ""))
        meta = (f"{page.count:,} live government surplus lots in {name}: vehicles, equipment, electronics and more. "
                "See bids, end times and what similar lots sold for.")
        faq = [(f"Where can I find government auctions in {name}?",
                f"This page lists {_a(page.count, 'live lot')} in {name} from "
                + ", ".join(mp.source_name(s) for s, _ in page.sites.most_common(5))
                + ". Each lot links to the auction site, where you register and bid."),
               (f"Can anyone buy at a {name} surplus auction?",
                "Most online surplus auctions are open to the public. Some lots need a licence or a permit, "
                "and the seller can set other rules, so read the terms on the auction site before you bid.")]
        sold_items_here = d["state_items"].get(key) or []
    else:
        name, blurb = mp.CATEGORIES[key]
        sold = d["sold_cats"].get(key)
        title = f"Government Surplus {name.title()} Auctions"
        h1 = f"Government surplus {name} auctions"
        feed = None
        intro = f"{blurb} {_a(page.count, 'live lot')} in {_a(len(page.states), 'state')}, from {_a(len(page.sites), 'auction site')}."
        meta = (f"{page.count:,} live government surplus {name} lots in one list, with current bids, "
                "end times, places and confirmed sold prices.")
        top_states = ", ".join(mp.STATES[s] for s, _ in page.states.most_common(3))
        faq = [(f"Where does this {name} surplus come from?",
                "Cities, counties, schools, police departments and state or federal agencies sell what they no longer "
                f"need. Right now the most lots are in {top_states}." if top_states else
                "Cities, counties, schools, police departments and state or federal agencies sell what they no longer need."),
               ("Do I bid here?",
                "No. Each lot links to the auction site that runs the sale. You register, bid, pay and arrange pickup there.")]
        counts = {i: n for i, n in page.items.items() if i in d["sold_items"]}
        sold_items_here = [{"key": i, "n": d["sold_items"][i]["n"], "median": d["sold_items"][i]["median"]}
                           for i in sorted(counts, key=lambda i: -counts[i])[:10]]
    blocks = [_itemlist(h1, lots)]
    if sold:
        label = f"in {name}" if kind == "state" else f"for {name} lots"
        faq.append((f"What do surplus lots {'in ' + name if kind == 'state' else 'in this category'} sell for?",
                    f"The median confirmed price {label} is {usd(sold['median'])}, from {_a(sold['n'], 'sale')} since "
                    f"{sold['since']:%B %Y}. The middle half sold for {usd(sold['p25'])} to {usd(sold['p75'])}. "
                    "Buyer's premium and tax are not included."))
        blocks.append(_price_ld(f"{h1}: confirmed sold prices",
                                f"Confirmed closing prices of government surplus lots {label}.", sold))
    blocks.append(_faq_ld(faq))
    return _render(request, "market_live.html", {
        "d": d, "kind": kind, "key": key, "name": name, "page": page, "lots": lots, "sold": sold, "title": title,
        "h1": h1, "intro": intro, "meta_description": meta, "faq": faq, "feed": feed, "jsonld": blocks,
        "sold_items_here": sold_items_here, "robots_index": mp.indexable(page),
        "crumb_trail": [("Auctions", "/auctions")]})


@router.get("/sold-prices", response_class=HTMLResponse)
def sold_hub(request: Request):
    d = _data()
    rows = sorted(((sold_items.BY_SLUG[s], v) for s, v in d["sold_items"].items()), key=lambda x: x[0].name.lower())
    cats = sorted(d["sold_cats"].items(), key=lambda x: -x[1]["n"])
    return _render(request, "market_sold_hub.html", {"d": d, "rows": rows, "cats": cats})


@router.get("/sold-prices/{slug}", response_class=HTMLResponse)
def sold_item_page(request: Request, slug: str):
    item = sold_items.BY_SLUG.get(slug)
    if item is None:
        raise HTTPException(404, "no such page")
    d = _data()
    s = d["sold_items"].get(slug)
    if s is None:                                   # too few sales to say anything true
        raise HTTPException(404, "no price page for this item yet")
    live = d["live_items"].get(slug) or mp.Live()
    lots = mp.live_now(live, limit=8)
    plural = item.plural
    summary = (f"{plural[0].upper() + plural[1:]} sold for a median of {usd(s['median'])} at government auction, from "
               f"{_a(s['n'], 'confirmed sale')} since {s['since']:%B %Y}. The middle half sold for "
               f"{usd(s['p25'])} to {usd(s['p75'])}.")
    best = s["top"][0]
    faq = [(f"How much do {plural} sell for at government auction?", summary + " Buyer's premium and tax are not included."),
           (f"What is the highest {item.name} sale on record here?",
            f"{usd(best['price'])} on {best['closed']:%B} {best['closed'].day}, {best['closed'].year}: {best['title']}."),
           (f"Are there {plural} at auction now?",
            f"Yes. {_a(live.count, 'live lot')} matched on the last update. The soonest are on this page." if live.count else
            "Not on the last update. New lots open every day.")]
    others = [(sold_items.BY_SLUG[k], v) for k, v in sorted(d["sold_items"].items(), key=lambda x: -x[1]["n"])
              if k != slug and sold_items.BY_SLUG[k].cats == item.cats][:12]
    return _render(request, "market_sold_item.html", {
        "d": d, "item": item, "s": s, "live": live, "lots": lots, "summary": summary, "faq": faq, "others": others,
        "by_state": d["item_states"].get(slug) or [],
        "title": f"{plural[0].upper() + plural[1:]}: Auction Prices (Median {usd(s['median'])})",
        "meta_description": summary + f" {_a(live.count, 'live lot')} now.",
        "jsonld": [_price_ld(f"{plural[0].upper() + plural[1:]}: government auction sold prices", summary, s), _faq_ld(faq)]})


@router.get("/auction-guides", response_class=HTMLResponse)
def guides_index(request: Request):
    return _render(request, "guides/index.html", {"guides": auction_guides.GUIDES})


@router.get("/auction-guides/{slug}", response_class=HTMLResponse)
def guide_page(request: Request, slug: str):
    guide = auction_guides.BY_SLUG.get(slug)
    if guide is None:
        raise HTTPException(404, "no such guide")
    base = config.PLATFORM_BASE_URL
    org = {"@type": "Organization", "name": config.PLATFORM_BRAND, "url": base + "/"}
    article = {"@context": "https://schema.org", "@type": "Article", "headline": guide.title,
               "description": guide.description, "datePublished": guide.published, "dateModified": guide.updated,
               "author": org, "publisher": org, "mainEntityOfPage": base + guide.path}
    d = mp.data()                                   # a guide renders without the numbers
    return _render(request, f"guides/{guide.slug}.html", {
        "guide": guide, "guides": auction_guides.GUIDES, "d": d, "jsonld": [article],
        "premiums": SITE_BUYER_PREMIUM})


@router.get("/sitemaps/pages.xml", include_in_schema=False)
def sitemap_pages():
    d = mp.data()
    day = (d["built_at"] if d else datetime.now(timezone.utc)).date().isoformat()
    rows = [(home_path(), None), *((p, None) for p in STATIC_PAGES),
            *((p, day if d else None) for p in mp.sitemap_paths(d)),
            ("/auction-guides", None), *((g.path, g.updated) for g in auction_guides.GUIDES)]
    body = "".join(f"<url><loc>{config.PLATFORM_BASE_URL}{p}</loc>{f'<lastmod>{m}</lastmod>' if m else ''}</url>"
                   for p, m in rows)
    return Response('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"{body}</urlset>", media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600" if d else "no-cache"})


@router.get("/platform/llms.txt", response_class=PlainTextResponse, include_in_schema=False)
def llms_txt():
    """llmstxt.org summary for AI assistants, served at /llms.txt on the platform host
    (host_split rewrites it). Memo only; before the first build it lists the fixed pages."""
    base, brand, d = config.PLATFORM_BASE_URL, config.PLATFORM_BRAND, mp.data()
    link = lambda path, text, note="": f"- [{text}]({base}{path})" + (f": {note}" if note else "")  # noqa: E731
    out = [f"# {brand}", "",
           f"> {brand} is a free search over live US government surplus auctions (GovDeals, GSA Auctions, AllSurplus, "
           "Public Surplus and more) with confirmed sold prices. Bidding happens on the auction site, not here.", "",
           "- A sold price is the winning bid from the auction site's own close record, in US dollars, per lot, "
           "before buyer's premium and tax. A top bid under the reserve is not counted as a sale.",
           "- Live bids are a reading from the last update; the auction site has the current number.", ""]
    if d:
        out[5:5] = [f"- {d['live'].count:,} live lots from {len(d['live'].sites)} auction sites and "
                    f"{d['sold']['n']:,} confirmed sales, as of {d['built_at']:%Y-%m-%d}."]
    out += ["## Main pages", link(home_path(), "Home"), link("/deals", "Live auction search", "filter by keyword, category, state, ZIP and site"),
            link("/auctions", "Auctions by category and state"), link("/sold-prices", "Sold prices by item"),
            link("/deals/sold", "Every confirmed sale"), link("/deals/last-call", "Last Call", "lots that ended with no bids or sold cheap"),
            link("/sources", "Sources and method"), "", "## Guides",
            *(link(g.path, g.title, g.description) for g in auction_guides.GUIDES), ""]
    if d:
        out += ["## Sold prices by item",
                *(link(mp.item_path(i.slug), i.plural[0].upper() + i.plural[1:],
                       f"median {usd(d['sold_items'][i.slug]['median'])} from {d['sold_items'][i.slug]['n']} sales")
                  for i in sold_items.ITEMS if i.slug in d["sold_items"]), "",
                "## Live auctions by category",
                *(link(mp.category_path(s), mp.category_label(s), f"{p.count:,} live lots")
                  for s, p in sorted(d["live_cats"].items(), key=lambda x: -x[1].count) if mp.indexable(p)), "",
                "## Live auctions by state",
                *(link(mp.state_path(c), mp.STATES[c], f"{d['live_states'][c].count:,} live lots")
                  for c in mp.STATES if c in d["live_states"] and mp.indexable(d["live_states"][c])), ""]
    return PlainTextResponse("\n".join(out), media_type="text/markdown; charset=utf-8",
                             headers={"Cache-Control": "public, max-age=3600" if d else "no-cache"})
