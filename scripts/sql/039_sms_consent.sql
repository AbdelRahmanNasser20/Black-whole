-- 039: SMS consent stamp on buyer leads (required checkbox on the buyer forms, 2026-12-03).
-- Only a lead with sms_consent_at gets the automatic Quo text (automation/quo_text.py).
-- Columns only: RLS and the service_role_all policies on these tables do not change.
ALTER TABLE inquiries      ADD COLUMN IF NOT EXISTS sms_consent_at timestamptz;
ALTER TABLE freight_quotes ADD COLUMN IF NOT EXISTS sms_consent_at timestamptz;
ALTER TABLE subscribers    ADD COLUMN IF NOT EXISTS sms_consent_at timestamptz;
