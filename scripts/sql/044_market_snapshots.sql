-- 044_market_snapshots.sql -- one rival-listing snapshot per day for the admin Competitors tab.
--
-- STATUS: PENDING -- NOT applied to prod. Operator gate.
-- Apply with `.venv/bin/python scripts/apply_sql.py scripts/sql/044_market_snapshots.sql`
--
-- Writer: scripts/push_competitors.py (operator's Mac, after the daily sweep). Reader: automation/competitors.py.
-- Size: about 1 MB a day. automation/competitors.py deletes rows older than 14 days on every save, so the table
-- is a bounded cache and needs no archive path. The full history stays in the sweep's own files.
--
-- RLS: enabled plus one `service_role_all` policy, the rule from 029_rls_service_role.sql.
-- Idempotent, safe to re-run. No statement here contains a semicolon inside a comment or a string.

CREATE TABLE IF NOT EXISTS public.market_snapshots (
    day       DATE PRIMARY KEY,
    pushed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload   JSONB NOT NULL
);

ALTER TABLE public.market_snapshots ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS service_role_all ON public.market_snapshots;
CREATE POLICY service_role_all ON public.market_snapshots
    FOR ALL TO service_role USING (true) WITH CHECK (true);
