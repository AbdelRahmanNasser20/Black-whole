-- 040: indexes for the scraper reads that drain the Supabase Disk IO budget.
--
-- Measured 2026-12-10 (pg_stat_statements): four recorder / deals-watch reads
-- ran 16-43 s each and read 470-730 GB from disk between them. Each one visited
-- every heap row of listing_snapshots (1.1 GB) or every live row of deal_lots
-- (1.6 GB) to answer "latest row per lot" or "lots due for a poll".
--
-- 1. ix_listing_snapshots_latest_cover: the "latest status / end_date / bid per
--    lot" reads (recorder/store.py: _TRACKED_ACTIVE_SQL, _LATEST_STATE_SQL,
--    _FINALS_BACKFILL_SQL, _ARCHIVE_CANDIDATES_SQL) become index-only scans.
--    The old idx_listing_snapshots_lot stays - drop it in a later migration once
--    this one is seen in use.
-- 2. ix_listing_snapshots_bidbox_final: the SOA re-check read
--    (_SOA_RECHECK_DUE_SQL) starts from the few bidbox_final rows and no longer
--    sorts SELECT * over the whole source. Its predicate must stay identical to
--    the one in that query.
-- 3. ix_deal_lots_due_poll: deals.store.due_for_poll filters site and
--    next_poll_at inside the index and reads the heap only for due lots.
--
-- Apply: .venv/bin/python scripts/apply_sql.py scripts/sql/040_scraper_read_indexes.sql
-- (autocommit, and CONCURRENTLY does not block the crons' writes)

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_listing_snapshots_latest_cover
    ON listing_snapshots (source, source_lot_id, observed_at DESC, id DESC)
    INCLUDE (status, end_date, current_bid, bid_count);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_listing_snapshots_bidbox_final
    ON listing_snapshots (source, observed_at)
    WHERE status = 'closed'
      AND raw->'recorder_capture'->>'method' = 'bidbox_final';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_deal_lots_due_poll
    ON deal_lots (site, end_utc)
    INCLUDE (next_poll_at)
    WHERE outcome_complete IS NOT TRUE
      AND raw IS NOT NULL
      AND end_utc IS NOT NULL;

ANALYZE listing_snapshots;
