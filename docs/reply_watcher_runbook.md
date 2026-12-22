# Reply watcher: setup

A reply lands -> Composio calls black-whole.com -> the watcher reads it -> Telegram link -> you press Send.
The `reply-watch` cron does the same check every 15 minutes, for a call that got lost.

## Turn it on (in this order)

1. Apply `scripts/sql/044_reply_leads.sql` with `scripts/apply_sql.py`.
2. In Composio, make a project API key. Connect each Gmail inbox and copy its connected account id.
   **Open point:** the docs do not say if inboxes connected through Claude (Composio Connect) can be used by a
   normal project key. If they cannot, use a user API key and also set `COMPOSIO_ORG_ID` and
   `COMPOSIO_PROJECT_ID`, or connect the inboxes again inside the project.
3. In the Render env group `blackwhole-secrets` set `COMPOSIO_API_KEY` and
   `REPLY_INBOXES` = `me@x.com=<account id>,you@y.com=<account id>` (business inboxes only).
4. First run, last 30 days: `python scripts/reply_watch.py --days 30 --limit 200`.
5. Webhook: `POST https://backend.composio.dev/api/v3.1/webhook_subscriptions` with
   `{"webhook_url": "https://black-whole.com/hooks/composio", "enabled_events": ["composio.trigger.message"],
   "version": "V3"}`. Put the returned secret in `COMPOSIO_WEBHOOK_SECRET` on the web service.
   Then add the trigger `GMAIL_NEW_GMAIL_MESSAGE` for each inbox.
6. Set `REPLY_SEND_ENABLED=1` on the web service. Until then the Send button answers "switched off".

## Know this

- The text of a reply goes to the same LLM provider as the deals pipeline (`deals/llm_provider.py`, Groq first).
- Approval is a link, not an `ok` message: the Mac job `tg_approve.py` already reads the bot's messages, and two
  readers of one Telegram bot take messages from each other.
- `unknown` status = Gmail gave no answer to a send. Look in Sent. The watcher never retries it.
- Limits: 30 emails a day, 90 seconds apart (`REPLY_MAX_SENDS_PER_DAY`, `REPLY_MIN_SECONDS_BETWEEN_SENDS`).
- The opt-out file on the Mac (`outreach/`) is not visible here. A "no" counts from the first sweep on.
