-- 040: covering index for "each lot's newest snapshot" reads on listing_snapshots.
--
-- PENDING: not applied to prod. Operator applies it (see Apply below).
--
-- Why (measured 2026-12-11 on prod, read-only): the database (3.2 GB) is far
-- bigger than Micro's RAM (1 GB, shared_buffers 256 MB) and every active query
-- waited on DataFileRead. The top two statements in pg_stat_statements since
-- 2026-11-05 are the recorder's full-history DISTINCT ON reads of this table
-- (~1,000 calls each, mean 34-39 s, 168 M blocks read between them). The public
-- feeds (/platform/api/auctions, /deals/api/*) run the same shape over a 14-day
-- window. Each one walks idx_listing_snapshots_lot and then fetches EVERY row
-- from the 689 MB heap for status / bid / end date.
--
-- This index carries those columns, so the walk can be an index-only scan
-- (the table is append-only: autovacuum keeps the visibility map set) of an
-- index roughly a tenth of the heap's size, which stays in cache.
-- `id DESC` matches the recorder's tie-break (ORDER BY ..., observed_at DESC, id DESC).
--
-- Columns MUST cover every `latest` read: tests/web/test_live_feed_timeouts.py
-- fails when one of those queries starts to read a column this index lacks.
--
-- Apply: .venv/bin/python scripts/apply_sql.py scripts/sql/040_listing_snapshots_latest_cover.sql
-- (autocommit; CONCURRENTLY does not block the recorder's inserts. It reads the
-- whole table once: run it when the deals-discover cron is not running.)
-- Check after: EXPLAIN of platform_api._SQL's `latest` CTE shows "Index Only Scan
-- using ix_listing_snapshots_latest_cover".

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_listing_snapshots_latest_cover
    ON listing_snapshots (source, source_lot_id, observed_at DESC, id DESC)
    INCLUDE (status, current_bid, bid_count, end_date)
