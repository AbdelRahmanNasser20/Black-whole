-- 043_crm_note_pushes.sql -- marker table: which site note lines were pushed to Quo.
--
-- STATUS: PENDING -- NOT applied to prod. Operator gate.
-- Apply with `.venv/bin/python scripts/apply_sql.py scripts/sql/043_crm_note_pushes.sql`
--
-- WHAT
--   A note written on the admin Sales views is one dated line in the CRM `contacts.notes`
--   (`YYYY-MM-DD site: text`, automation/customer_notes.py). `scripts/push_site_notes_to_quo.py`
--   copies each such line once to the matching Quo contact as a contact note. This table is its
--   memory: one row per (target, contact row, line). The row is written BEFORE the note is sent,
--   so a crash can lose one push and can never send a line twice.
--   The note text is not stored here, only its SHA-256.
--
-- RLS: the table enables Row Level Security plus one `service_role_all` policy, the rule from
-- 029_rls_service_role.sql. No FORCE, the postgres owner connection bypasses RLS.
-- Idempotent, safe to re-run. No statement here contains a semicolon inside a comment or a string.

CREATE TABLE IF NOT EXISTS public.crm_note_pushes (
    target         TEXT NOT NULL DEFAULT 'quo',
    thread_url     TEXT NOT NULL,
    line_hash      TEXT NOT NULL,
    quo_contact_id TEXT,
    quo_note_id    TEXT,
    pushed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (target, thread_url, line_hash)
);

ALTER TABLE public.crm_note_pushes ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS service_role_all ON public.crm_note_pushes;
CREATE POLICY service_role_all ON public.crm_note_pushes
    FOR ALL TO service_role USING (true) WITH CHECK (true);
