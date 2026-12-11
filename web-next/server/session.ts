/**
 * Is this request signed in to the site admin?
 *
 * The Python site owns the session (automation/web/auth.py: bw_session cookie,
 * itsdangerous, salt bw-session-v1). We do not re-implement the signature
 * check here: we ask Python's cheap GET /api/auth/status with only the
 * bw_session cookie, and cache the answer briefly per cookie value.
 *
 * - Python auth disabled (ADMIN_PASSWORD unset) -> Python answers
 *   authenticated=true, so this is open too, the same as the Python admin.
 * - Python unreachable / bad answer -> false (fail closed), never cached.
 *
 * Edge-safe (fetch + AbortController only): middleware and route handlers both
 * use it.
 */
import { pySiteUrl } from "./config";

export const SESSION_COOKIE = "bw_session";
export const SESSION_CACHE_TTL_MS = 30_000;
const STATUS_TIMEOUT_MS = 5_000;
const MAX_ENTRIES = 500;

type Entry = { ok: boolean; exp: number };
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

export async function hasSession(
  cookieHeader: string | null | undefined,
  deps: { fetch?: typeof fetch; now?: () => number } = {}
): Promise<boolean> {
  const doFetch = deps.fetch ?? fetch;
  const now = (deps.now ?? Date.now)();
  const token = sessionCookieFrom(cookieHeader);

  const hit = cache.get(token);
  if (hit && hit.exp > now) return hit.ok;

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), STATUS_TIMEOUT_MS);
  let ok: boolean;
  try {
    const res = await doFetch(`${pySiteUrl()}/api/auth/status`, {
      method: "GET",
      headers: token
        ? { cookie: `${SESSION_COOKIE}=${token}`, accept: "application/json" }
        : { accept: "application/json" },
      cache: "no-store",
      signal: ctrl.signal,
    });
    if (!res.ok) return false;
    const body = (await res.json()) as { authenticated?: unknown };
    ok = body?.authenticated === true;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }

  if (cache.size >= MAX_ENTRIES) cache.clear();
  cache.set(token, { ok, exp: now + SESSION_CACHE_TTL_MS });
  return ok;
}

