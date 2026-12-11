/**
 * /admin/* needs a site session (bw_session, checked by asking Python).
 * /admin/login stays open. Everything else is untouched here; paths Next.js
 * does not own are rewritten to the Python site (next.config.mjs).
 */
import { NextResponse, type NextRequest } from "next/server";

import { hasSession } from "./server/session";

export const LOGIN_PATH = "/admin/login";

export async function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;
  if (pathname === LOGIN_PATH || pathname.startsWith(LOGIN_PATH + "/")) {
    return NextResponse.next();
  }
  if (await hasSession(req.headers.get("cookie"))) {
    return NextResponse.next();
  }
  const url = req.nextUrl.clone();
  url.pathname = LOGIN_PATH;
  url.search = `?next=${encodeURIComponent(pathname + search)}`;
  return NextResponse.redirect(url, 303);
}

export const config = {
  matcher: ["/admin", "/admin/:path*"],
};
