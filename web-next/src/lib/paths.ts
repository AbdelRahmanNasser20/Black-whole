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

/** Only same-site relative paths survive as a post-login target. */
export function safeNext(next: string | null | undefined, fallback = "/admin/today"): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return fallback;
  if (next.startsWith("/admin/login")) return fallback;
  return next;
}
