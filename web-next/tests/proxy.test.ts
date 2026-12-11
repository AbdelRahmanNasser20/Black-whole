import { beforeEach, describe, expect, it } from "vitest";

import { INTERNAL_TOKEN_HEADER, proxyToCrm, upstreamUrl } from "@server/proxy";
import { resetSessionCache } from "@server/session";
import { stripForbidden } from "@server/strip";
import { fakeFetch, headerOf, jsonResponse, statusRoute } from "./helpers";

beforeEach(() => {
  resetSessionCache();
  process.env.PY_SITE_URL = "http://py.test:8765";
  process.env.CRM_API_URL = "http://crm.test:8000/";
  delete process.env.CRM_INTERNAL_TOKEN;
});

function crm(handler: (url: string, init: RequestInit) => Response) {
  return fakeFetch((u, i) => statusRoute(u, i) ?? handler(u, i));
}

function browserReq(path: string, init: RequestInit & { cookie?: string } = {}) {
  const headers = new Headers(init.headers);
  if (init.cookie !== undefined) headers.set("cookie", init.cookie);
  return new Request(`http://admin.test${path}`, { ...init, headers });
}

const crmCalls = (f: ReturnType<typeof fakeFetch>) => f.calls.filter((c) => c.url.startsWith("http://crm.test"));

describe("/api/crm proxy: auth", () => {
  it("401s without a site session and never calls the CRM", async () => {
    const f = crm(() => jsonResponse({}));
    const res = await proxyToCrm(browserReq("/api/crm/stats"), ["stats"], { fetch: f.fn });
    expect(res.status).toBe(401);
    expect(await res.json()).toEqual({ detail: "not_authenticated" });
    expect(crmCalls(f)).toHaveLength(0);
  });

  it("401s a forged session", async () => {
    const f = crm(() => jsonResponse({}));
    const res = await proxyToCrm(browserReq("/api/crm/stats", { cookie: "bw_session=forged" }), ["stats"], { fetch: f.fn });
    expect(res.status).toBe(401);
    expect(crmCalls(f)).toHaveLength(0);
  });
});

describe("/api/crm proxy: prefix rewrite + headers", () => {
  it("maps /api/crm/<path>?q to CRM_API_URL/api/<path>?q", async () => {
    const f = crm(() => jsonResponse({ ok: true }));
    const res = await proxyToCrm(
      browserReq("/api/crm/contacts/abc/messages?limit=5&x=a%20b", { cookie: "bw_session=good" }),
      ["contacts", "abc", "messages"],
      { fetch: f.fn }
    );
    expect(res.status).toBe(200);
    expect(crmCalls(f)[0].url).toBe("http://crm.test:8000/api/contacts/abc/messages?limit=5&x=a%20b");
  });

  it("forwards method + body, and adds X-Internal-Token when set", async () => {
    process.env.CRM_INTERNAL_TOKEN = "tok-123";
    const f = crm(() => jsonResponse({ queued: true }));
    await proxyToCrm(
      browserReq("/api/crm/drafts/7/approve", {
        method: "POST",
        cookie: "bw_session=good; other=1",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ text: "hi" }),
      }),
      ["drafts", "7", "approve"],
      { fetch: f.fn }
    );
    const call = crmCalls(f)[0];
    expect(call.init.method).toBe("POST");
    expect(new TextDecoder().decode(call.init.body as ArrayBuffer)).toBe('{"text":"hi"}');
    expect(headerOf(call.init, INTERNAL_TOKEN_HEADER)).toBe("tok-123");
    expect(headerOf(call.init, "content-type")).toBe("application/json");
    // The browser's cookies (site session) never go to the CRM.
    expect(headerOf(call.init, "cookie")).toBeNull();
  });

  it("sends no X-Internal-Token when the env is unset", async () => {
    const f = crm(() => jsonResponse({}));
    await proxyToCrm(browserReq("/api/crm/stats", { cookie: "bw_session=good" }), ["stats"], { fetch: f.fn });
    expect(headerOf(crmCalls(f)[0].init, INTERNAL_TOKEN_HEADER)).toBeNull();
  });

  it("refuses path traversal", () => {
    expect(upstreamUrl(["..", "admin"], "")).toBeNull();
    expect(upstreamUrl([], "")).toBeNull();
    expect(upstreamUrl(["a/b"], "")).toBeNull();
  });

  it("drops Set-Cookie from the CRM and keeps the status", async () => {
    const f = crm(() => jsonResponse({ detail: "nope" }, 409, { "set-cookie": "crm_session=x" }));
    const res = await proxyToCrm(browserReq("/api/crm/x", { cookie: "bw_session=good" }), ["x"], { fetch: f.fn });
    expect(res.status).toBe(409);
    expect(res.headers.get("set-cookie")).toBeNull();
  });

  it("answers 502 when the CRM is down", async () => {
    const f = crm(() => {
      throw new Error("down");
    });
    const res = await proxyToCrm(browserReq("/api/crm/stats", { cookie: "bw_session=good" }), ["stats"], { fetch: f.fn });
    expect(res.status).toBe(502);
  });
});

describe("/api/crm proxy: storage_note never leaves", () => {
  it("strips storage_note at any depth", async () => {
    const payload = {
      items: [
        { lot_id: "L1", storage_note: "gate 1234", city: "Boise", nested: { storage_note: "dock 9", ok: 1 } },
        { lot_id: "L2", Storage_Note: "x" },
      ],
      storage_note: "top",
    };
    const f = crm(() => jsonResponse(payload));
    const res = await proxyToCrm(browserReq("/api/crm/lotmap/listings", { cookie: "bw_session=good" }), ["lotmap", "listings"], { fetch: f.fn });
    const text = await res.text();
    expect(text.toLowerCase()).not.toContain("storage_note");
    expect(JSON.parse(text)).toEqual({
      items: [{ lot_id: "L1", city: "Boise", nested: { ok: 1 } }, { lot_id: "L2" }],
    });
  });

  it("refuses a JSON content-type body that does not parse", async () => {
    const f = crm(() => new Response('{"storage_note": "gate', { headers: { "content-type": "application/json" } }));
    const res = await proxyToCrm(browserReq("/api/crm/x", { cookie: "bw_session=good" }), ["x"], { fetch: f.fn });
    expect(res.status).toBe(502);
    expect((await res.text()).toLowerCase()).not.toContain("storage_note");
  });

  it("passes non-JSON bodies through", async () => {
    const f = crm(() => new Response("png-bytes", { headers: { "content-type": "image/png" } }));
    const res = await proxyToCrm(browserReq("/api/crm/img/1", { cookie: "bw_session=good" }), ["img", "1"], { fetch: f.fn });
    expect(res.headers.get("content-type")).toBe("image/png");
    expect(await res.text()).toBe("png-bytes");
  });

  it("stripForbidden leaves other values alone", () => {
    expect(stripForbidden([1, "a", null, { a: [{ b: 2 }] }])).toEqual([1, "a", null, { a: [{ b: 2 }] }]);
  });
});
