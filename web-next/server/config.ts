/** Server-side env. Read at call time so tests can flip values. */

function clean(url: string): string {
  return url.replace(/\/+$/, "");
}

/** The Python site (FastAPI, automation/web). Owns every path Next.js does not. */
export function pySiteUrl(): string {
  return clean(process.env.PY_SITE_URL || "http://127.0.0.1:8765");
}

/** The CRM API (facebook_scraper_Claude api/). Reached only through /api/crm/*. */
export function crmApiUrl(): string {
  return clean(process.env.CRM_API_URL || "http://127.0.0.1:8000");
}

/** Shared secret sent as X-Internal-Token to the CRM API. Unset = not sent. */
export function crmInternalToken(): string {
  return (process.env.CRM_INTERNAL_TOKEN || "").trim();
}
