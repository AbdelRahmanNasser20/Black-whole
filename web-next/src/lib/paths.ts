/**
 * Old CRM SPA paths -> new Next.js admin paths. Pure, so it is unit-tested.
 * Paths already under /admin/<x> pass through unchanged; so do external URLs.
 */
const MAP: Record<string, string> = {
  "/": "/admin/today",
  "/respond": "/admin/customers",
  "/pipeline": "/admin/pipeline",
  "/sequencing": "/admin/ready",
  "/sales": "/admin/sales",
  "/map": "/admin/map",
  "/admin": "/admin/crm-admin",
  "/poller": "/admin/crm-admin",
  "/activity": "/admin/crm-admin?tab=activity",
  "/login": "/admin/login",
};

export function mapPath(to: string): string {
  if (!to.startsWith("/") || to.startsWith("//")) return to;
  const q = to.search(/[?#]/);
  const path = q === -1 ? to : to.slice(0, q);
  const rest = q === -1 ? "" : to.slice(q);
  if (path.startsWith("/admin/")) return to;
  const mapped = MAP[path];
  if (!mapped) return to;
  if (!rest) return mapped;
  // "/activity" already carries a query; merge with "&".
  return mapped.includes("?") && rest.startsWith("?") ? `${mapped}&${rest.slice(1)}` : mapped + rest;
}

const SAFE_NEXT_FALLBACK = "/admin/today";
const PROBE_ORIGIN = "http://x";

/**
 * Post-login target: a strict allow-list, so `next` can never send the
 * operator off-site (open redirect).
 *
 * 1. Decode once (a malformed escape = reject).
 * 2. Reject any control or whitespace character and any backslash. The URL
 *    parser deletes tab/newline, so "/\t/evil.com" would otherwise become
 *    "//evil.com".
 * 3. Must start with "/admin", and must parse against a fixed probe origin
 *    without leaving it; the parsed path must be /admin or /admin/...
 *    (not /admin/login).
 */
export function safeNext(next: string | null | undefined, fallback = SAFE_NEXT_FALLBACK): string {
  if (!next) return fallback;
  let value: string;
  try {
    value = decodeURIComponent(next);
  } catch {
    return fallback;
  }
  if (/[\s\x00-\x1f\x7f-\x9f\\]/.test(value)) {
    return fallback;
  }
  if (!value.startsWith("/admin")) return fallback;
  let url: URL;
  try {
    url = new URL(value, PROBE_ORIGIN);
  } catch {
    return fallback;
  }
  if (url.origin !== PROBE_ORIGIN) return fallback;
  const path = url.pathname;
  if (path !== "/admin" && !path.startsWith("/admin/")) return fallback;
  if (path === "/admin/login" || path.startsWith("/admin/login/")) return fallback;
  return path + url.search + url.hash;
}
