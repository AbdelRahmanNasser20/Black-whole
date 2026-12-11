-- 039: partial index for the Last Call page (/deals/last-call, automation/web/last_call.py).
--
-- The paid view pages the closed no-bid lots of deal_lots, newest close first.
-- Without this index every page is a scan of the whole table (474k rows, 614 MB
-- heap): 4.5 s for the unfiltered first page, 6-11 s with a filter (measured
-- 2026-12-10, 107k matching rows). The index holds only those rows, in the page's
-- own order, so the first page is an index walk and a filter reads 107k rows at most.
--
-- The predicate is the leading part of last_call.NO_BID_SQL. If that changes, the
-- planner stops using this index (the page still works, slow again): drop and
-- recreate it. tests/web/test_last_call.py fails when the two drift.
--
-- No table change and no RLS change. The page works without it (slow).
--
-- Apply: .venv/bin/python scripts/apply_sql.py scripts/sql/039_deal_lots_no_bid_closed_index.sql
-- (autocommit, and CONCURRENTLY does not block the deals crons' writes)

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_deal_lots_no_bid_closed
    ON deal_lots (closed_at DESC NULLS LAST, native_id)
    WHERE outcome_complete IS TRUE AND outcome = 'no_bid'
