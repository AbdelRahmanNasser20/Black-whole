# SEO — how black-whole.com gets found on Google

Shipped in BLACKWHOLE-11. This doc covers what the code does automatically
and the one-time manual steps only the operator can do.

## What the site now does automatically

- **Every public page describes itself** — unique `<title>` +
  `<meta name="description">`, canonical URL, and Open Graph tags (so
  links pasted into FB/iMessage/Slack unfurl with the hero photo).
- **Lot pages carry the local-ranking payload** — the title and
  description include quantity, price, and pickup city/state
  ("100× Burgundy Banquet Chairs — Athens, GA"), and an invisible
  JSON-LD `Product` block tells Google the price, availability, condition,
  and the exact city/state/zip where the chairs sit
  (`Offer.availableAtOrFrom`). This is what targets searches like
  *"banquet chairs for sale athens ga"*.
- **`/sitemap.xml`** — regenerated on every request from the inventory
  ledger; live lots appear, sold-out/hidden lots drop out on their own.
- **`/robots.txt`** — invites crawlers in, keeps them out of `/admin` and
  `/api/`, and points at the sitemap.

No cron, no rebuild step — it all renders from the ledger at request time.

## One-time operator setup (≈15 minutes)

1. **Google Search Console** — <https://search.google.com/search-console>
   1. Add property → **URL prefix** → `https://black-whole.com`.
   2. Choose the **HTML tag** verification method. Copy just the token
      (the `content="..."` value).
   3. In Render → `black-whole-web` → Environment, add
      `GOOGLE_SITE_VERIFICATION=<token>` and redeploy.
   4. Back in Search Console, click **Verify**.
2. **Submit the sitemap** — Search Console → Sitemaps → enter
   `sitemap.xml` → Submit.
3. *(Optional)* **Google Business Profile** —
   <https://business.google.com>. Only worth it if you want the business
   itself on Google Maps at its home base; it requires a real address +
   phone and a postcard/video verification. It does **not** help lots in
   other cities rank — the lot pages handle that.

## What to expect

- Indexing starts within days of sitemap submission; **ranking takes
  weeks to months** on a young domain. Watch Search Console →
  Performance for which queries you're appearing on.
- Each new city of inventory becomes rankable automatically the moment
  its lot page is public — nothing extra to do per lot.
- Force-check a single page: Search Console → URL Inspection → paste the
  lot URL → Request Indexing (useful for hot lots).

## Env vars

| Var | Default | Purpose |
|---|---|---|
| `PUBLIC_BASE_URL` | `https://black-whole.com` | canonical/OG/sitemap origin |
| `GOOGLE_SITE_VERIFICATION` | *(unset)* | Search Console HTML-tag token |
| `INDEXNOW_KEY` | *(unset)* | IndexNow key (32 hex chars, public — served at `/<key>.txt`). Unset = no pings, `/<key>.txt` 404s |

## Bing + IndexNow (ChatGPT search reads Bing)

ChatGPT search answers from Bing's index, so the site has to be in Bing,
not only Google. IndexNow tells Bing the moment a page changes:
`lot_channels` pings the lot page, `/listings` and the city page on every
site add / remove / restore (`automation/indexnow.py`, background thread,
failures logged and swallowed). Dark until `INDEXNOW_KEY` is set.

One-time operator setup:

1. Make a key: `openssl rand -hex 16`.
2. Render → Env Groups → `blackwhole-secrets` → add `INDEXNOW_KEY` = the key
   (saving redeploys the web service).
3. Put the same `INDEXNOW_KEY=…` line in the laptop `listing_automation/.env`.
4. Check: `curl -i https://black-whole.com/<key>.txt` → 200, body = the key.
5. Open bing.com/webmasters and sign in with the Google account that owns
   Search Console.
6. Import from Google Search Console → black-whole.com. (Fallback: verify by
   DNS CNAME in Cloudflare, proxy status grey cloud / DNS only.)
7. Bing → Sitemaps: confirm `sitemap.xml` is listed (~72 URLs).
8. `.venv/bin/python scripts/indexnow_submit.py --dry-run`, then without
   `--dry-run`. Expect 200 or 202. 403 = key file unreachable,
   422 = host mismatch.
9. Bing → URL Inspection → live test + Request indexing for `/`,
   `/listings` and one lot page.
10. Cloudflare → Security → Bots: confirm "Block AI bots" is off and that
    Security Events show no challenges for bingbot / OAI-SearchBot.

## Where visitors come from (traffic attribution)

Two tools, no code:
1. **Cloudflare Web Analytics** (free, cookieless). black-whole.com is already proxied by Cloudflare, so: dash.cloudflare.com → black-whole.com → Analytics & Logs → Web Analytics → Enable. Cloudflare injects the beacon itself. Shows referrers (facebook.com, google.com, craigslist.org, ebay.com), countries, top pages, devices, Core Web Vitals. Data starts within an hour.
2. **UTM tags** on every channel link: FB catalog links carry `utm_source=facebook&utm_medium=catalog`, Google feed links `utm_source=google&utm_medium=feed`. Cloudflare and Apollo both group on these, so a click from a feed is attributed even when the app strips the Referer.

Already installed: **Apollo website-visitor pixel** (`_public_base.html`, tracker `6986af4f7ce37e001d9745cc`) — identifies *which companies* visited (Apollo → Website Visitors). It does not show traffic source; use Cloudflare for that.

Not installed on purpose: Google Analytics (cookie banner + consent work for no extra signal we would act on).

3. **Leads per channel** (does any of this turn into leads?): `docs/analytics_leads_plan.md`. site.js stores the visitor's first-touch source and sends it with every lead POST; the server keeps it on `inquiries` / `subscribers` / `freight_quotes` / `deposits` (migration `scripts/sql/022_lead_attribution.sql`). Weekly: `.venv/bin/python scripts/lead_funnel_report.py --days 7`.
4. **Cloudflare Zaraz** (free): `zaraz.track('lead', …)` fires from site.js on every lead; a no-op until Zaraz is enabled on the zone (steps in the plan). Web Analytics has no custom events, which is why Zaraz.

## Later (not built, deliberately)

- Per-city landing pages ("chairs in Boise") — revisit when there are
  enough lots per city that the pages aren't thin.
- `ItemList` JSON-LD on `/listings`, `FAQPage` on `/sell`.

## SurplusLens (surpluslens.com)

| Page | Search it answers | Indexed when |
|---|---|---|
| `/` | government surplus auctions | `PLATFORM_HOST` is set |
| `/auctions/{category}`, `/auctions/{state}` | "texas government auctions", "surplus vehicle auctions" | 10+ live lots or 12+ confirmed sales |
| `/sold-prices/{item}` | "how much do police cars sell for at auction" | 12+ confirmed sales (else 404) |
| `/auction-guides/{slug}` | how-to questions | always |
| `/deals/lot/...` | one lot; a confirmed sale has "Sold for $X" in its title | live, or sold with a confirmed price |

- Sitemap: `/sitemap-index.xml` → `/sitemaps/pages.xml` (the pages above) + `/sitemaps/deals-N.xml` (lots with more than 24 h left, and confirmed sales).
- New item page: add one `Item` to `automation/web/sold_items.py`. New guide: one entry in `auction_guides.py` + `templates/guides/{slug}.html`.
- After a deploy: in Google Search Console, add `https://surpluslens.com`, then submit `sitemap-index.xml`. Do the same in Bing Webmaster Tools.
- Check: `curl -s https://surpluslens.com/ | grep -i robots` must not show `noindex`.
- AI search: `robots.txt` names the AI crawlers (allowed, same rules as everyone) and `https://surpluslens.com/llms.txt` lists the main pages with their numbers. If an AI crawler gets 403, check Cloudflare > Security > Bots > "Block AI bots".
