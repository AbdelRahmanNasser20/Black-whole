/**
 * Fix round 1, I3: the fallback rewrite to Python must keep the public Host
 * and the client IP headers, carry the Next->Python shared secret (only from
 * env, never from the browser), and not time out at Next's 30 s default.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { config, forwardHeaders, middleware, PROXY_SECRET_HEADER } from "../middleware";
import { resetSessionCache } from "@server/session";
import { fakeFetch, statusRoute } from "./helpers";

const browser = {
  host: "black-whole.com",
  "x-forwarded-for": "203.0.113.7, 172.68.1.1",
  "cf-connecting-ip": "203.0.113.7",
  [PROXY_SECRET_HEADER]: "spoofed-by-browser",
};

let f: ReturnType<typeof fakeFetch>;
beforeEach(() => {
  resetSessionCache();
  delete process.env.PY_PROXY_SECRET;
  process.env.PY_SITE_URL = "http://py.test:8765";
  f = fakeFetch((u, i) => statusRoute(u, i)!);
  vi.stubGlobal("fetch", f.fn);
});
afterEach(() => vi.unstubAllGlobals());

describe("forwardHeaders", () => {
  it("keeps Host as x-forwarded-host and keeps the client IP headers", () => {
    const h = forwardHeaders(new Headers(browser));
    expect(h.get("x-forwarded-host")).toBe("black-whole.com");
    expect(h.get("x-forwarded-for")).toBe("203.0.113.7, 172.68.1.1");
    expect(h.get("cf-connecting-ip")).toBe("203.0.113.7");
  });

  it("drops a browser-sent proxy secret; adds the env one only", () => {
    expect(forwardHeaders(new Headers(browser)).get(PROXY_SECRET_HEADER)).toBeNull();
    process.env.PY_PROXY_SECRET = "from-env";
    expect(forwardHeaders(new Headers(browser)).get(PROXY_SECRET_HEADER)).toBe("from-env");
  });
});

describe("middleware on public paths", () => {
  it("runs on every page path (not on Next static assets)", () => {
    const m = config.matcher;
    expect(m).toHaveLength(1);
    const re = new RegExp(`^${m[0]}$`);
    expect(re.test("/deals")).toBe(true);
    expect(re.test("/_next/static/chunk.js")).toBe(false);
  });

  it("passes /deals through with forwarded headers and no session call", async () => {
    process.env.PY_PROXY_SECRET = "from-env";
    const res = await middleware(new NextRequest(new URL("/deals?x=1", "http://black-whole.com"), { headers: browser }));
    expect(res.headers.get("x-middleware-next")).toBe("1");
    expect(res.headers.get("x-middleware-request-x-forwarded-host")).toBe("black-whole.com");
    expect(res.headers.get("x-middleware-request-cf-connecting-ip")).toBe("203.0.113.7");
    expect(res.headers.get(`x-middleware-request-${PROXY_SECRET_HEADER}`)).toBe("from-env");
    expect(f.calls).toHaveLength(0);
  });
});

describe("next.config proxy timeout", () => {
  it("is well above Next's 30 s default", async () => {
    // @ts-expect-error -- plain .mjs config, no type declarations
    const { default: cfg } = await import("../next.config.mjs");
    expect(cfg.experimental?.proxyTimeout).toBeGreaterThanOrEqual(130_000);
  });
});
