-- 039_real_estate_category.sql -- move the stored real-estate lots into the `real_estate` category.
--
-- STATUS: PENDING -- NOT applied to prod. Operator gate.
-- Apply with `.venv/bin/python scripts/apply_sql.py scripts/sql/039_real_estate_category.sql`
-- No restart needed. The public facets memo refreshes itself within 5 minutes.
--
-- WHY
--   `real_estate` is a canonical category since 2026-12-10 (deals/real_estate.py,
--   deals/categories.py). New and re-swept lots get it at write time. Rows written
--   before that keep the old value: the "95" vehicle prefix filed land and houses
--   under `vehicles` (95A to 95H, 956, 958, 959) and code 84 under `other`.
--   Counted on 2026-12-10: 10,322 deal_lots rows (322 live), 673 lot_archive rows.
--
-- WHAT
--   Data only. No column, no index, no table: the sub-category (land / house /
--   commercial / other) is derived at read time and is not stored.
--   1. deal_lots: by native code. The list must stay equal to deals/real_estate.py CODES
--      (tests/deals/test_real_estate.py reads this file and fails on drift).
--   2. lot_archive: it has no code column, so by the native category NAME (GovDeals names
--      for the same codes).
--
-- UNTIL IT IS APPLIED
--   The code still runs. Live lots move to the new category on their next sweep. Closed lots
--   stay under `vehicles` / `other` on /deals and /deals/sold. The Flip Score already leaves
--   real estate out by native code (automation/web/flip_top.py), applied or not.
--
-- Safe to run twice. `updated_at` is left alone on purpose (nothing about the lot changed).

UPDATE deal_lots
   SET canonical_category = 'real_estate'
 WHERE upper(btrim(native_category_id)) IN ('84', '956', '958', '959', '95A', '95B', '95C', '95E', '95F', '95G', '95H')
   AND canonical_category IS DISTINCT FROM 'real_estate';

UPDATE lot_archive
   SET canonical_category = 'real_estate'
 WHERE source IN ('govdeals', 'allsurplus')
   AND category_name IN (
       'Real Estate / Land Parcels', 'Real Estate - Bid & Assume', 'Commercial Property',
       'Multi Family Property - Residential', 'Real Estate Tax Deed and Lien Sales',
       'Single Family Property - Residential', 'Other Real Estate', 'Vacant Land - Agricultural',
       'Vacant Land - Residential', 'Real Estate Foreclosures', 'Tax Lien')
   AND canonical_category IS DISTINCT FROM 'real_estate';
