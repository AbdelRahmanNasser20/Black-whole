import { beforeEach, describe, expect, it } from "vitest";

import { hasSession, resetSessionCache, sessionCookieFrom, SESSION_CACHE_TTL_MS } from "@server/session";
import { fakeFetch, headerOf, jsonResponse, statusRoute } from "./helpers";

beforeEach(() => {
  resetSessionCache();
  process.env.PY_SITE_URL = "http://py.test:8765/";
});

describe("sessionCookieFrom", () => {
  it("reads only bw_session", () => {
    expect(sessionCookieFrom("a=1; bw_session=abc.def; bw_device=x")).toBe("abc.def");
    expect(sessionCookieFrom("bw_sessionx=1")).toBe("");
    expect(sessionCookieFrom(null)).toBe("");
  });
});

describe("hasSession", () => {
  it("asks Python /api/auth/status with only the bw_session cookie", async () => {
    const f = fakeFetch((u, i) => statusRoute(u, i)!);
    expect(await hasSession("other=secret; bw_session=good", { fetch: f.fn })).toBe(true);
    expect(f.calls[0].url).toBe("http://py.test:8765/api/auth/status");
    expect(headerOf(f.calls[0].init, "cookie")).toBe("bw_session=good");
  });

  it("is false for a bad or missing cookie", async () => {
    const f = fakeFetch((u, i) => statusRoute(u, i)!);
    expect(await hasSession("bw_session=forged", { fetch: f.fn })).toBe(false);
    expect(await hasSession(null, { fetch: f.fn })).toBe(false);
  });

  it("caches per cookie for the TTL, then asks again", async () => {
    const f = fakeFetch((u, i) => statusRoute(u, i)!);
    let t = 1_000;
    const now = () => t;
    await hasSession("bw_session=good", { fetch: f.fn, now });
    await hasSession("bw_session=good", { fetch: f.fn, now });
    expect(f.calls).toHaveLength(1);
    t += SESSION_CACHE_TTL_MS + 1;
    await hasSession("bw_session=good", { fetch: f.fn, now });
    expect(f.calls).toHaveLength(2);
  });

  it("fails closed when Python errors or is down, and does not cache that", async () => {
    const down = fakeFetch(() => {
      throw new Error("ECONNREFUSED");
    });
    expect(await hasSession("bw_session=good", { fetch: down.fn })).toBe(false);
    const err = fakeFetch(() => jsonResponse({ detail: "boom" }, 500));
    expect(await hasSession("bw_session=good", { fetch: err.fn })).toBe(false);
    const up = fakeFetch((u, i) => statusRoute(u, i)!);
    expect(await hasSession("bw_session=good", { fetch: up.fn })).toBe(true);
  });

  it("only a literal true counts", async () => {
    const f = fakeFetch(() => jsonResponse({ authenticated: "yes" }));
    expect(await hasSession("bw_session=good", { fetch: f.fn })).toBe(false);
  });
});
