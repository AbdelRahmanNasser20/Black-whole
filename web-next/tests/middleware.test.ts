import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { config, middleware } from "../middleware";
import { resetSessionCache } from "@server/session";
import { fakeFetch, statusRoute } from "./helpers";

function req(path: string, cookie?: string) {
  return new NextRequest(new URL(path, "http://admin.test"), {
    headers: cookie ? { cookie } : {},
  });
}

let f: ReturnType<typeof fakeFetch>;

beforeEach(() => {
  resetSessionCache();
  process.env.PY_SITE_URL = "http://py.test:8765";
  f = fakeFetch((u, i) => statusRoute(u, i)!);
  vi.stubGlobal("fetch", f.fn);
});
afterEach(() => vi.unstubAllGlobals());

describe("admin login gate", () => {
  it("runs on /admin and every /admin/* path", () => {
    const re = new RegExp(`^${config.matcher[0]}$`);
    expect(re.test("/admin")).toBe(true);
    expect(re.test("/admin/customers")).toBe(true);
  });

  it("redirects a signed-out visitor to /admin/login with next", async () => {
    const res = await middleware(req("/admin/customers?sel=42"));
    expect(res.status).toBe(303);
    const loc = new URL(res.headers.get("location")!);
    expect(loc.pathname).toBe("/admin/login");
    expect(loc.searchParams.get("next")).toBe("/admin/customers?sel=42");
  });

  it("redirects a forged cookie", async () => {
    const res = await middleware(req("/admin/today", "bw_session=forged"));
    expect(res.status).toBe(303);
  });

  it("lets a valid session through", async () => {
    const res = await middleware(req("/admin/today", "bw_session=good"));
    expect(res.headers.get("x-middleware-next")).toBe("1");
    expect(res.headers.get("location")).toBeNull();
  });

  it("never gates the login page itself", async () => {
    const res = await middleware(req("/admin/login?next=/admin/map"));
    expect(res.headers.get("x-middleware-next")).toBe("1");
    expect(f.calls).toHaveLength(0);
  });

  it("fails closed when the Python site is down", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("down");
      })
    );
    const res = await middleware(req("/admin/today", "bw_session=good"));
    expect(res.status).toBe(303);
  });
});
