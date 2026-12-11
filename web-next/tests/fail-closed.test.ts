/**
 * Fix round 1, I2: with CRM_INTERNAL_TOKEN set, the token is an admin key to
 * the CRM. If the Python site has auth OFF, /api/auth/status says everyone is
 * signed in, so web-next must refuse to forward (503), never attach the token.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { proxyToCrm } from "@server/proxy";
import { assertSafeBoot, resetSessionCache, sessionState } from "@server/session";
import { middleware } from "../middleware";
import { authOffStatusRoute, fakeFetch, jsonResponse, noFlagStatusRoute, statusRoute } from "./helpers";

beforeEach(() => {
  resetSessionCache();
  process.env.PY_SITE_URL = "http://py.test:8765";
  process.env.CRM_API_URL = "http://crm.test:8000";
  delete process.env.CRM_INTERNAL_TOKEN;
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const crmCalls = (f: ReturnType<typeof fakeFetch>) => f.calls.filter((c) => c.url.startsWith("http://crm.test"));
const req = (path: string) => new Request(`http://admin.test${path}`);

describe("sessionState", () => {
  it("reports auth_enabled from Python", async () => {
    const on = fakeFetch((u, i) => statusRoute(u, i)!);
    expect(await sessionState("bw_session=good", { fetch: on.fn })).toEqual({ authed: true, authEnabled: true });
    resetSessionCache();
    const off = fakeFetch((u) => authOffStatusRoute(u)!);
    expect(await sessionState(null, { fetch: off.fn })).toEqual({ authed: true, authEnabled: false });
    resetSessionCache();
    const none = fakeFetch((u) => noFlagStatusRoute(u)!);
    expect(await sessionState(null, { fetch: none.fn })).toEqual({ authed: true, authEnabled: null });
  });
});

describe("proxy fails closed when the token is set", () => {
  it("503s and never calls the CRM when Python auth is off", async () => {
    process.env.CRM_INTERNAL_TOKEN = "tok";
    const f = fakeFetch((u) => authOffStatusRoute(u) ?? jsonResponse({ secret: 1 }));
    const res = await proxyToCrm(req("/api/crm/contacts"), ["contacts"], { fetch: f.fn });
    expect(res.status).toBe(503);
    expect((await res.json()).detail).toBe("site_auth_disabled");
    expect(crmCalls(f)).toHaveLength(0);
  });

  it("503s when Python does not say whether auth is on", async () => {
    process.env.CRM_INTERNAL_TOKEN = "tok";
    const f = fakeFetch((u) => noFlagStatusRoute(u) ?? jsonResponse({}));
    const res = await proxyToCrm(req("/api/crm/contacts"), ["contacts"], { fetch: f.fn });
    expect(res.status).toBe(503);
    expect(crmCalls(f)).toHaveLength(0);
  });

  it("without a token, an auth-off site still forwards (the CRM gates itself)", async () => {
    const f = fakeFetch((u) => authOffStatusRoute(u) ?? jsonResponse({ ok: 1 }));
    const res = await proxyToCrm(req("/api/crm/stats"), ["stats"], { fetch: f.fn });
    expect(res.status).toBe(200);
    expect(crmCalls(f)).toHaveLength(1);
  });

  it("with the token and auth on, a signed-in user is forwarded", async () => {
    process.env.CRM_INTERNAL_TOKEN = "tok";
    const f = fakeFetch((u, i) => statusRoute(u, i) ?? jsonResponse({ ok: 1 }));
    const r = new Request("http://admin.test/api/crm/stats", { headers: { cookie: "bw_session=good" } });
    expect((await proxyToCrm(r, ["stats"], { fetch: f.fn })).status).toBe(200);
  });
});

describe("production refuses to serve the admin with the token and auth off", () => {
  it("middleware answers 503 in production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    process.env.CRM_INTERNAL_TOKEN = "tok";
    vi.stubGlobal("fetch", fakeFetch((u) => authOffStatusRoute(u)!).fn);
    const res = await middleware(new NextRequest(new URL("/admin/today", "http://admin.test")));
    expect(res.status).toBe(503);
  });

  it("middleware stays open-as-Python in development (no token)", async () => {
    vi.stubGlobal("fetch", fakeFetch((u) => authOffStatusRoute(u)!).fn);
    const res = await middleware(new NextRequest(new URL("/admin/today", "http://admin.test")));
    expect(res.headers.get("x-middleware-next")).toBe("1");
  });

  it("assertSafeBoot throws in production when Python says auth is off", async () => {
    const f = fakeFetch((u) => authOffStatusRoute(u)!);
    await expect(assertSafeBoot({ env: { NODE_ENV: "production", CRM_INTERNAL_TOKEN: "tok" }, fetch: f.fn })).rejects.toThrow(
      /ADMIN_PASSWORD/
    );
  });

  it("assertSafeBoot passes when auth is on, when there is no token, and outside production", async () => {
    const on = fakeFetch((u, i) => statusRoute(u, i)!);
    await expect(assertSafeBoot({ env: { NODE_ENV: "production", CRM_INTERNAL_TOKEN: "tok" }, fetch: on.fn })).resolves.toBeUndefined();
    const off = fakeFetch((u) => authOffStatusRoute(u)!);
    await expect(assertSafeBoot({ env: { NODE_ENV: "production" }, fetch: off.fn })).resolves.toBeUndefined();
    await expect(assertSafeBoot({ env: { NODE_ENV: "development", CRM_INTERNAL_TOKEN: "tok" }, fetch: off.fn })).resolves.toBeUndefined();
  });
});
