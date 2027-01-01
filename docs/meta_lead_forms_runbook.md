# Meta lead forms → black-whole.com (runbook)

**What it does.** A person fills a Facebook / Instagram lead form. The lead lands in
Sales (an inquiry + a CRM person, source chip "FB Lead Form") and you get one Telegram `leads` alert.
No Zapier, no Sheet. On Meta's "Lead Integration / Connect CRM" screen, **pick no tile**.

**State today (checked 2026-12-19, read-only).** The code is deployed dark. The current Page token
(app "BLACKWHOLE CRM") does NOT have `leads_retrieval` or `pages_manage_ads`, and the Page is
subscribed to no app. Nothing works until steps 1-5 are done.

Code: `automation/meta_leads.py`, `automation/web/meta_leads_routes.py`. Check: `scripts/meta_leads_check.py`.

## Fast path: Messenger copy (2026-12-30, no Meta approval)

Meta also posts each form's answers in the Page's Messenger. The site reads them with the Page token the CRM
already uses (`FB_PAGE_TOKEN` in the facebook-scraper-crm `.env`), so steps 1-4 below are not needed for it.

1. Render, `blackwhole-secrets`: set `META_PAGE_TOKEN` to that same token. Do not paste it in chat.
2. Check that `LEAD_CONFIRM_ENABLED=1` and `QUO_API_KEY` are there (they are what sends the text), then redeploy.

New leads (last 6 hours) become an inquiry within 5 minutes. `lead_confirm.py` then saves the Quo contact and sends
one text (summary of the request, address, "what date and time?"), 11 AM to 8 PM Eastern.
Addresses: `site_settings` row `fb_lead_viewing` = `[{"address", "zip", "after"}]`. Change it there when a lot moves or sells. It works only for forms that open Messenger.

## Lead list (Notion "Recent leads" today, any CRM later)

`automation/lead_crm.py` sends each stored form lead to the operator's lead list: once when the lead is stored
(`new`), once when the text went out (`texted`). It builds one neutral record; a sink turns it into that product's
row. `automation/lead_crm_notion.py` is the only file that knows Notion. Another CRM = one new file with a class that
has `upsert(record)`, registered at the bottom of `lead_crm.py`, then `LEAD_CRM_SINKS=<name>`.

Off until these are in Render (web service):
1. notion.so/profile/integrations: make an internal integration, copy its secret. Do not paste it in chat.
2. Open the "Recent leads" database in Notion, `...` > Connections > add that integration.
3. Set `NOTION_TOKEN` (the secret), `NOTION_LEADS_DB_ID` (the 32-character id in the database link) and
   `LEAD_CRM_SINKS=notion`, then redeploy.

One row per person (phone, then email). A row the operator works (`A - Hot`, or a Status he moved) keeps its Status,
Tags and Next step. The chair name in "Interested in" comes from the optional `interest` key of a `fb_lead_viewing`
place. **Not yet proven against the live Notion API.**

## Steps (you do these; about 20 minutes)

1. **Add permissions to the app.** developers.facebook.com → My Apps → BLACKWHOLE CRM.
   Add `leads_retrieval` and `pages_manage_ads`. Keep `pages_show_list`, `pages_read_engagement`,
   `pages_manage_metadata`. `ads_management` is UNVERIFIED: add it only if Meta refuses the token without it.
2. **Make a new Page token.** Graph API Explorer → app BLACKWHOLE CRM → tick the permissions from step 1 →
   Generate → exchange for a long-lived user token → `GET /me/accounts` → copy the token of the Page
   "Black whole LLC". Do not paste it in chat.
3. **Point the webhook at the site.** App → Webhooks → object **Page** → Callback URL
   `https://black-whole.com/meta/leads` → Verify token = a random string you invent → Verify and save →
   subscribe the field **`leadgen`**. (Do step 5 first: the site answers the check only with the env vars set.)
4. **Subscribe the Page to the app.** Run once (this is the only write to Meta; the site never writes):
   ```
   curl -X POST "https://graph.facebook.com/v21.0/me/subscribed_apps" \
     --data-urlencode "subscribed_fields=leadgen" --data-urlencode "access_token=$META_PAGE_TOKEN"
   ```
5. **Set env vars in Render** (`blackwhole-secrets`), then redeploy:
   - `META_PAGE_TOKEN` = the token from step 2. This is the on switch.
   - `META_APP_SECRET` = App → Settings → Basic → App secret. Needed for the webhook.
   - `META_LEADS_VERIFY_TOKEN` = the string from step 3.
   - Optional: `META_LEADS_POLL_SEC` (default 300; 0 = no poll), `META_LEADS_LOOKBACK_HOURS` (default 6).
6. **Check.** `.venv/bin/python scripts/meta_leads_check.py` (read-only, prints no token).
   It ends with the exact next step, or "none".
7. **Test.** developers.facebook.com/tools/lead-ads-testing → pick the Page and a form → Create lead.
   Expect: one row in Sales › Inquiries that starts `[FB LEAD FORM]`, one Telegram alert.

## What Meta may still ask for (UNVERIFIED)

The Meta developer docs could not be read from here (login wall), so these are not confirmed:
- **App Review / Advanced Access** for `leads_retrieval` and `pages_manage_ads`. It is likely that an app
  in Development mode works only for people with a role on the app, and that leads from real ads need
  the app in **Live** mode with Advanced Access.
- **Business Verification** may be required for Advanced Access.
- The person who makes the token may need the "Leads access" right on the Page (Business Settings →
  Integrations → Leads Access).
The check script and the test in step 7 show the truth: if a real lead does not arrive, read the script's output.

## How it behaves

- **Two ways in.** The webhook (seconds). The poll backstop (every 5 minutes, reads each form's new leads),
  so a webhook Meta did not deliver is still picked up. After a restart the poll looks back 6 hours (a stored lead is texted, so an old lead is not read in).
- **No double leads.** Each inquiry message ends with `leadgen:<Meta lead id>`. Before an insert, one query
  looks for that line. No migration.
- **Gate.** No `META_PAGE_TOKEN` = `/meta/leads` answers 404 and no poll runs. POST also needs `META_APP_SECRET`.
- **Security.** POST is accepted only with a valid `X-Hub-Signature-256` (HMAC of the raw body, app secret).
  Bad or missing = 403, nothing stored. Lead text is data: it is stored and shown, never acted on.
- **Fields.** Name, phone (10 US digits), email, ZIP, city, state, a chair count question. Every other
  question is kept as a "Question: answer" line. A form with no ZIP question is fine.
- **A lead with no usable phone and no email is not stored** (logged only).
- **Permission error.** One log line an hour; the loop keeps running.
- **Off switch.** Remove `META_PAGE_TOKEN` and redeploy.
