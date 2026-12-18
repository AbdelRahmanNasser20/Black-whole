import { describe, expect, it, vi } from "vitest";

describe("next.config rewrites", () => {
  it("sends every path Next.js does not own to PY_SITE_URL, as a fallback", async () => {
    vi.stubEnv("PY_SITE_URL", "http://py.test:8765/");
    vi.resetModules();
    // @ts-expect-error -- plain .mjs config, no type declarations
    const { default: cfg } = await import("../next.config.mjs");
    const r = await cfg.rewrites();
    expect(r.beforeFiles ?? []).toEqual([]);
    expect(r.afterFiles ?? []).toEqual([]);
    expect(r.fallback).toEqual([{ source: "/:path*", destination: "http://py.test:8765/:path*" }]);
    vi.unstubAllEnvs();
  });
});
