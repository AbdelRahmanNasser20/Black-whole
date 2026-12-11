/**
 * Two jobs:
 *
 * 1. /admin and /admin/* need a site session (bw_session, checked by asking
 *    Python). /admin/login stays open. In production, with CRM_INTERNAL_TOKEN
 *    set and the site's sign-in OFF, the admin answers 503 (fail closed).
 * 2. Every page path: forward the public Host (x-forwarded-host) and the
 *    client IP headers (x-forwarded-for, cf-connecting-ip) to the Python
 *    fallback rewrite, plus the Next->Python shared secret from env
 *    PY_PROXY_SECRET (a browser-sent copy is always dropped). Python must trust
 *    the forwarded IP/Host only when that secret matches (not done yet; see
 *    README "Before a prod cut-over").
 */
import { NextResponse, type NextRequest } from "next/server";

import { sessionState, tokenUnsafe, UNSAFE_MESSAGE } from "./server/session";

export const LOGIN_PATH = "/admin/login";
export const PROXY_SECRET_HEADER = "x-bw-proxy-secret";

export function forwardHeaders(incoming: Headers): Headers {
  const h = new Headers(incoming);
  h.delete(PROXY_SECRET_HEADER);
  const host = incoming.get("host");
  if (host) h.set("x-forwarded-host", host);
  const xff = incoming.get("x-forwarded-for");
  if (xff) h.set("x-forwarded-for", xff);
  const cf = incoming.get("cf-connecting-ip");
  if (cf) h.set("cf-connecting-ip", cf);
  const secret = (process.env.PY_PROXY_SECRET || "").trim();
  if (secret) h.set(PROXY_SECRET_HEADER, secret);
  return h;
}

function isAdminPath(pathname: string): boolean {
  return pathname === "/admin" || pathname.startsWith("/admin/");
}

export async function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;
  const pass = () => NextResponse.next({ request: { headers: forwardHeaders(req.headers) } });

  if (!isAdminPath(pathname) || pathname === LOGIN_PATH || pathname.startsWith(LOGIN_PATH + "/")) {
    return pass();
  }

  const state = await sessionState(req.headers.get("cookie"));
  if (process.env.NODE_ENV === "production" && tokenUnsafe(state)) {
    return new NextResponse(UNSAFE_MESSAGE, {
      status: 503,
      headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
    });
  }
  if (state.authed) return pass();

  const url = req.nextUrl.clone();
  url.pathname = LOGIN_PATH;
  url.search = `?next=${encodeURIComponent(pathname + search)}`;
  return NextResponse.redirect(url, 303);
}

export const config = {
  // Every path except Next's own static assets.
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
