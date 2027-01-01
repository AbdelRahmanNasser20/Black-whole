import { vi } from "vitest";

export type Call = { url: string; init: RequestInit };

/** A fake fetch: `route(url, init)` returns the Response; every call is kept. */
export function fakeFetch(route: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push({ url, init });
    return route(url, init);
  });
  return { fn: fn as unknown as typeof fetch, calls };
}

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

/** Python /api/auth/status: authenticated only for the cookie "good". */
export function statusRoute(url: string, init: RequestInit): Response | null {
  if (!url.endsWith("/api/auth/status")) return null;
  const cookie = new Headers(init.headers).get("cookie") || "";
  return jsonResponse({ auth_enabled: true, authenticated: cookie === "bw_session=good", totp_enabled: false });
}

export function headerOf(init: RequestInit, name: string): string | null {
  return new Headers(init.headers).get(name);
}

/** Python /api/auth/status when the site has NO ADMIN_PASSWORD: everyone "authenticated". */
export function authOffStatusRoute(url: string): Response | null {
  if (!url.endsWith("/api/auth/status")) return null;
  return jsonResponse({ auth_enabled: false, authenticated: true, totp_enabled: false });
}

/** An old/odd Python answer that does not say whether auth is on. */
export function noFlagStatusRoute(url: string): Response | null {
  if (!url.endsWith("/api/auth/status")) return null;
  return jsonResponse({ authenticated: true });
}
