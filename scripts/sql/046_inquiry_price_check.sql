-- 046_inquiry_price_check.sql -- the price check on a "wants to sell" inquiry.
--
-- STATUS: PENDING. Apply with:
--   .venv/bin/python scripts/apply_sql.py scripts/sql/046_inquiry_price_check.sql
--
-- Writer: automation/seller_check.py. Reader: GET /api/inquiries (admin-walled).
-- Size: automation/seller_check.py keeps at most 9 listings of short, cut text, so a row is a few KB. The CHECK holds it.
-- `inquiries` already has RLS from 029. Until applied, the check still goes out on Telegram and is not stored.
-- Idempotent, safe to re-run.

ALTER TABLE public.inquiries ADD COLUMN IF NOT EXISTS price_check JSONB
    CHECK (price_check IS NULL OR length(price_check::text) <= 16000);
