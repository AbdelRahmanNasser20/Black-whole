-- 044_reply_leads.sql -- replies to our outreach emails, and the draft each referral got.
--
-- STATUS: PENDING -- NOT applied to prod. Operator gate.
-- Apply with `.venv/bin/python scripts/apply_sql.py scripts/sql/044_reply_leads.sql`
--
-- WHAT
--   One row per inbox mail the reply watcher looked at (automation/reply_watcher.py).
--   A mail that is not an answer to us is kept as an id only (status `ignored`, no content),
--   so the watcher does not read it twice.
--   status: ignored, logged (no draft), drafted (waits for the operator), sending, sent, skipped,
--   unknown (Gmail gave no answer, look in Sent first).
--
-- RLS: enabled plus one `service_role_all` policy, the rule from 029_rls_service_role.sql.
-- Idempotent, safe to re-run. No statement here contains a semicolon inside a comment or a string.

CREATE TABLE IF NOT EXISTS public.reply_leads (
    id              BIGSERIAL PRIMARY KEY,
    inbox           TEXT NOT NULL,
    message_id      TEXT NOT NULL,
    thread_id       TEXT,
    received_at     TIMESTAMPTZ,
    from_name       TEXT,
    from_email      TEXT,
    org             TEXT,
    org_type        TEXT,
    kind            TEXT CHECK (kind IN ('referral','interested','question','decline','auto','other')),
    summary         TEXT,
    reply_text      TEXT,
    target_name     TEXT,
    target_email    TEXT,
    draft_to        TEXT,
    draft_subject   TEXT,
    draft_body      TEXT,
    in_thread       BOOLEAN NOT NULL DEFAULT false,
    warning         TEXT,
    status          TEXT NOT NULL
                    CHECK (status IN ('ignored','logged','drafted','sending','sent','skipped','unknown')),
    error           TEXT,
    sent_message_id TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    notified_at     TIMESTAMPTZ,
    sent_at         TIMESTAMPTZ,
    UNIQUE (inbox, message_id)
);

CREATE INDEX IF NOT EXISTS reply_leads_from_idx ON public.reply_leads (from_email);

ALTER TABLE public.reply_leads ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS service_role_all ON public.reply_leads;
CREATE POLICY service_role_all ON public.reply_leads
    FOR ALL TO service_role USING (true) WITH CHECK (true);
