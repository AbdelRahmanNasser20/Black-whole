/**
 * Is this request signed in to the site admin?
 *
 * The Python site owns the session (automation/web/auth.py: bw_session cookie,
 * itsdangerous, salt bw-session-v1). We do not re-implement the signature
 * check here: we ask Python's cheap GET /api/auth/status with only the
 * bw_session cookie, and cache the answer briefly per cookie value.
 *
 * - Python auth disabled (ADMIN_PASSWORD unset) -> Python answers
 *   authenticated=true + auth_enabled=false. Without CRM_INTERNAL_TOKEN that
 *   is "open", the same as the Python admin. WITH the token, callers must
 *   refuse (see proxy.ts / middleware.ts / assertSafeBoot): the token is an
 *   admin key to the CRM and must never go out for an anonymous visitor.
 * - Python unreachable / bad answer -> not signed in (fail closed), never cached.
 *
 * Edge-safe (fetch + AbortController only): middleware and route handlers both
 * use it.
 */
import { crmInternalToken, pySiteUrl } from "./config";

export const SESSION_COOKIE = "bw_session";
export const SESSION_CACHE_TTL_MS = 30_000;
const STATUS_TIMEOUT_MS = 5_000;
const MAX_ENTRIES = 500;

/** authEnabled: Python's auth_enabled flag; null = Python did not say. */
export type SessionState = { authed: boolean; authEnabled: boolean | null };

const SIGNED_OUT: SessionState = { authed: false, authEnabled: null };

type Entry = { state: SessionState; exp: number };
const cache = new Map<string, Entry>();

export function resetSessionCache(): void {
  cache.clear();
}

/** Value of the bw_session cookie in a raw Cookie header ("" if none). */
export function sessionCookieFrom(cookieHeader: string | null | undefined): string {
  if (!cookieHeader) return "";
  for (const part of cookieHeader.split(";")) {
    const i = part.indexOf("=");
    if (i === -1) continue;
    if (part.slice(0, i).trim() === SESSION_COOKIE) return part.slice(i + 1).trim();
  }
  return "";
}

export async function sessionState(
  cookieHeader: string | null | undefined,
  deps: { fetch?: typeof fetch; now?: () => number } = {}
): Promise<SessionState> {
  const doFetch = deps.fetch ?? fetch;
  const now = (deps.now ?? Date.now)();
  const token = sessionCookieFrom(cookieHeader);

  const hit = cache.get(token);
  if (hit && hit.exp > now) return hit.state;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), STATUS_TIMEOUT_MS);
  let state: SessionState;
  try {
    const res = await doFetch(`${pySiteUrl()}/api/auth/status`, {
      method: "GET",
      headers: token
        ? { cookie: `${SESSION_COOKIE}=${token}`, accept: "application/json" }
        : { accept: "application/json" },
      cache: "no-store",
      signal: ctrl.signal,
    });
    if (!res.ok) return SIGNED_OUT;
    const body = (await res.json()) as { authenticated?: unknown; auth_enabled?: unknown };
    state = {
      authed: body?.authenticated === true,
      authEnabled: typeof body?.auth_enabled === "boolean" ? body.auth_enabled : null,
    };
  } catch {
    return SIGNED_OUT;
  } finally {
    clearTimeout(timer);
  }

  if (cache.size >= MAX_ENTRIES) cache.clear();
  cache.set(token, { state, exp: now + SESSION_CACHE_TTL_MS });
  return state;
}

export async function hasSession(
  cookieHeader: string | null | undefined,
  deps: { fetch?: typeof fetch; now?: () => number } = {}
): Promise<boolean> {
  return (await sessionState(cookieHeader, deps)).authed;
}

/**
 * True when the CRM token is set but Python cannot prove the site's auth is
 * ON. Then nothing may use the token.
 */
export function tokenUnsafe(state: SessionState): boolean {
  return Boolean(crmInternalToken()) && state.authEnabled !== true;
}

export const UNSAFE_MESSAGE =
  "CRM_INTERNAL_TOKEN is set, but the site reports sign-in is OFF (ADMIN_PASSWORD unset) " +
  "or did not say. Refusing to use the CRM admin token. Set ADMIN_PASSWORD on the Python site.";

/**
 * Boot check (instrumentation.ts): in production, with the token set, refuse
 * to start when Python says its auth is OFF. Python unreachable at boot = a
 * warning only (the per-request checks still fail closed).
 */
export async function assertSafeBoot(
  deps: { env?: Record<string, string | undefined>; fetch?: typeof fetch } = {}
): Promise<void> {
  const env = deps.env ?? process.env;
  if (env.NODE_ENV !== "production" || !(env.CRM_INTERNAL_TOKEN || "").trim()) return;
  const doFetch = deps.fetch ?? fetch;
  let body: { auth_enabled?: unknown } | null = null;
  try {
    const res = await doFetch(`${pySiteUrl()}/api/auth/status`, { cache: "no-store" });
    body = res.ok ? ((await res.json()) as { auth_enabled?: unknown }) : null;
  } catch {
    body = null;
  }
  if (!body) {
    console.warn("[web-next] boot: Python site not reachable; per-request checks stay fail-closed.");
    return;
  }
  if (body.auth_enabled !== true) throw new Error(UNSAFE_MESSAGE);
}
