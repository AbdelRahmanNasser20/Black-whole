-- 045_lead_source_metrics.sql -- track results per lead source
-- STATUS: APPLIED to prod 2026-12-27 in one transaction, with the outreach_orgs_touch trigger off so updated_at did not move.
-- Apply from listing_automation: .venv/bin/python scripts/apply_sql.py scripts/sql/045_lead_source_metrics.sql
-- Idempotent. One small table, two nullable columns, one backfill, one view.
--
-- WARNING: view numbers are low until Smartlead SENDS are synced. smartlead_sync.py stores only
-- replies, bounces and unsubscribes. On 2026-12-26 Smartlead held 8,615 distinct sent addresses
-- and only 6 of them had a matching email_sent row here. Add a sends pass that writes one
-- email_sent row per lead (meta email, sl_stats_id, sl_campaign_id) before anyone trusts the rates.
--
-- outreach_orgs.source stays as the raw batch label. source_slug is the clean FIRST-TOUCH channel.
-- A later re-check of a known org must not change source_slug. Use outreach_activities.campaign
-- to measure one list or one wave.

CREATE TABLE IF NOT EXISTS lead_sources (
  slug       TEXT PRIMARY KEY,
  label      TEXT NOT NULL,
  cost_usd   NUMERIC(10,2),
  notes      TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON COLUMN lead_sources.cost_usd IS 'Total spend to date on this source. NULL means unknown, 0 means free.';
ALTER TABLE lead_sources ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS service_role_all ON lead_sources;
CREATE POLICY service_role_all ON lead_sources FOR ALL TO service_role USING (true) WITH CHECK (true);

-- Costs stay NULL on purpose. The operator fills them in.
INSERT INTO lead_sources (slug, label) VALUES
  ('apollo',         'Apollo'),
  ('irs',            'IRS exempt-org list'),
  ('osm',            'OpenStreetMap'),
  ('google-maps',    'Google Maps or Places'),
  ('directory',      'Denomination or faith directory'),
  ('city-scrape',    'City list scrape'),
  ('venue-list',     'Large venue list'),
  ('web-search',     'Web search'),
  ('plant-network',  'Church-plant network page'),
  ('irs-new-filing', 'New IRS church filing'),
  ('expansion',      'Building or expansion search'),
  ('facebook',       'Facebook'),
  ('bidwatch',       'Bid watch'),
  ('legacy',         'Old rows, true channel unknown')
ON CONFLICT (slug) DO NOTHING;

ALTER TABLE outreach_orgs ADD COLUMN IF NOT EXISTS source_slug TEXT REFERENCES lead_sources(slug);
CREATE INDEX IF NOT EXISTS outreach_orgs_source_slug_idx ON outreach_orgs (source_slug);

-- Joins a CRM buyer to the org we found. Without it, sales and revenue cannot reach a source.
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS outreach_org_id BIGINT REFERENCES outreach_orgs(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS contacts_outreach_org_id_idx ON contacts (outreach_org_id);

-- Backfill. Touches only rows that have no slug yet.
UPDATE outreach_orgs SET source_slug =
  /*slug-map*/ CASE
    WHEN source ~* '^apollo'                      THEN 'apollo'
    WHEN source ~* '^(phx-|la-)?irs$'             THEN 'irs'
    WHEN source = 'osm'                           THEN 'osm'
    WHEN source ~* '^(gmaps|gplaces)'             THEN 'google-maps'
    WHEN source ~* '^dir:' OR source = 'la-denom' THEN 'directory'
    WHEN source IN ('boise','atlanta','nc')       THEN 'city-scrape'
    WHEN source ~* '^(venues-|hotel-casino)'      THEN 'venue-list'
    WHEN source ~* '^(web|la-web|buyside-web|deep-research|sourcing-agent)' THEN 'web-search'
    WHEN source = 'expansion'                     THEN 'expansion'
    WHEN source = 'facebook'                      THEN 'facebook'
    WHEN source ~* '^bidwatch'                    THEN 'bidwatch'
    ELSE 'legacy' END /*end-slug-map*/
WHERE source_slug IS NULL;

-- Backfill buyer links on exact email, only when the email points to one org.
UPDATE contacts c SET outreach_org_id = m.org_id
FROM (
  SELECT email, min(org_id) AS org_id FROM (
    SELECT lower(email) AS email, id AS org_id FROM outreach_orgs WHERE email IS NOT NULL
    UNION SELECT lower(email), org_id FROM outreach_contacts WHERE email IS NOT NULL AND org_id IS NOT NULL
  ) e GROUP BY email HAVING count(DISTINCT org_id) = 1
) m
WHERE c.outreach_org_id IS NULL AND lower(c.email) = m.email;

-- All counts are DISTINCT ORGS, because one send is often logged two or three times.
-- valid_emails: org has an address with a verified_url, no bounce, and no do-not-contact entry.
-- bought: org linked to a contact that is sold to or has a sales row.
-- revenue_usd: amount_paid on paid invoices. Sales with no invoice add zero.
CREATE OR REPLACE VIEW lead_source_metrics WITH (security_invoker = true) AS
WITH addr AS (
  SELECT id AS org_id, lower(email) AS email, verified_url FROM outreach_orgs WHERE email <> ''
  UNION
  SELECT org_id, lower(email), verified_url FROM outreach_contacts WHERE email <> '' AND org_id IS NOT NULL
),
owner AS (
  SELECT email, min(org_id) AS org_id FROM addr GROUP BY email
),
act AS (
  -- The blank-name catch-all org holds mail that belongs to other orgs. Move it by email.
  SELECT CASE WHEN btrim(o.name) = '' THEN w.org_id ELSE a.org_id END AS org_id,
         a.kind, coalesce(a.classification, '') AS cls,
         coalesce(lower(a.meta->>'email'), lower(c.email), lower(o.email)) AS email,
         concat_ws(' ', a.subject, a.classification, a.body) AS txt
  FROM outreach_activities a
  JOIN outreach_orgs o ON o.id = a.org_id
  LEFT JOIN outreach_contacts c ON c.id = a.contact_id
  LEFT JOIN owner w ON w.email = lower(a.meta->>'email')
  WHERE a.kind IN ('email_sent', 'email_reply')
),
bad AS (
  SELECT email FROM act WHERE cls IN ('bounce', 'bounced') AND email IS NOT NULL
  UNION SELECT lower(email) FROM outreach_dnc WHERE email IS NOT NULL
),
valid AS (
  SELECT DISTINCT a.org_id FROM addr a
  WHERE a.verified_url <> '' AND NOT EXISTS (SELECT 1 FROM bad b WHERE b.email = a.email)
),
org_act AS (
  SELECT org_id,
    bool_or(kind = 'email_reply' OR (cls <> 'error' AND txt !~* 'first touch queued|backfill:.*failed')) AS contacted,
    bool_or(cls IN ('bounce', 'bounced')) AS bounced,
    bool_or(kind = 'email_reply' AND cls NOT IN ('bounce', 'bounced', 'auto-reply')) AS replied,
    bool_or(cls = 'replied-interested') AS interested
  FROM act WHERE org_id IS NOT NULL GROUP BY org_id
),
money AS (
  SELECT c.outreach_org_id AS org_id,
    bool_or(coalesce(c.is_sold_to, false) OR s.thread_url IS NOT NULL) AS bought,
    sum(coalesce(i.paid, 0)) AS revenue
  FROM contacts c
  LEFT JOIN (SELECT DISTINCT thread_url FROM sales) s ON s.thread_url = c.thread_url
  LEFT JOIN (SELECT thread_url, sum(amount_paid) AS paid FROM invoices
             WHERE status = 'paid' GROUP BY thread_url) i ON i.thread_url = c.thread_url
  WHERE c.outreach_org_id IS NOT NULL GROUP BY c.outreach_org_id
),
agg AS (
  SELECT coalesce(o.source_slug, '(unmapped)') AS slug,
    count(*) AS leads_found,
    count(v.org_id) AS valid_emails,
    count(*) FILTER (WHERE x.contacted) AS contacted,
    count(*) FILTER (WHERE x.bounced) AS bounced,
    count(*) FILTER (WHERE x.replied) AS replied,
    count(*) FILTER (WHERE x.interested) AS interested,
    count(*) FILTER (WHERE m.bought) AS bought,
    coalesce(sum(m.revenue), 0) AS revenue_usd
  FROM outreach_orgs o
  LEFT JOIN valid v ON v.org_id = o.id
  LEFT JOIN org_act x ON x.org_id = o.id
  LEFT JOIN money m ON m.org_id = o.id
  WHERE btrim(o.name) <> ''
  GROUP BY 1
)
SELECT g.slug AS source, s.label, g.leads_found, g.valid_emails, g.contacted, g.bounced,
       g.replied, g.interested, g.bought, g.revenue_usd, s.cost_usd,
       round(s.cost_usd / nullif(g.leads_found, 0), 2)  AS cost_per_lead,
       round(s.cost_usd / nullif(g.valid_emails, 0), 2) AS cost_per_valid_email
FROM agg g LEFT JOIN lead_sources s ON s.slug = g.slug;
