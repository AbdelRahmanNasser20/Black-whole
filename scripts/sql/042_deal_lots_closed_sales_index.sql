-- 042: covering index for the closed-sales read behind the Flip Score lists.
--
-- flip_top._SOLD_SQL (the /platform top deals) and last_call._COMP_SALES_SQL
-- (Last Call) both stream every confirmed USD sale of the last 180 days in a set
-- of categories. Without an index that is a scan of deal_lots (1.6 GB): about
-- 30 s each, and with the Supabase Disk IO budget spent it ran for minutes and
-- starved the public feed (2026-12-11).
--
-- The predicate must stay identical to the WHERE of those two queries
-- (tests/web/test_closed_sales_index.py). If one changes, recreate the index.
--
-- Apply: .venv/bin/python scripts/apply_sql.py scripts/sql/042_deal_lots_closed_sales_index.sql
-- (autocommit, CONCURRENTLY does not block the crons' writes)

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_deal_lots_closed_sales
    ON deal_lots (canonical_category, closed_at)
    INCLUDE (site, native_id, native_category_id, title, final_bid)
    WHERE final_bid > 0
      AND outcome IN ('sold', 'low_bid')
      AND currency_code = 'USD'
      AND title IS NOT NULL;
