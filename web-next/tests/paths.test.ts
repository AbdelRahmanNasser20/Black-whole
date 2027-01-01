import { describe, expect, it } from "vitest";

import { mapPath, safeNext } from "@/lib/paths";

describe("mapPath (old CRM SPA paths -> /admin/*)", () => {
  it.each([
    ["/", "/admin/today"],
    ["/respond?sel=1", "/admin/customers?sel=1"],
    ["/sequencing", "/admin/ready"],
    ["/admin", "/admin/crm-admin"],
    ["/admin?tab=log", "/admin/crm-admin?tab=log"],
    ["/activity", "/admin/crm-admin?tab=activity"],
    ["/map", "/admin/map"],
    ["/sales", "/admin/sales"],
    ["/admin/customers", "/admin/customers"],
    ["https://example.com/x", "https://example.com/x"],
  ])("%s -> %s", (from, to) => {
    expect(mapPath(from)).toBe(to);
  });
});

describe("safeNext", () => {
  it("keeps same-site paths only", () => {
    expect(safeNext("/admin/map?x=1")).toBe("/admin/map?x=1");
    expect(safeNext("//evil.com")).toBe("/admin/today");
    expect(safeNext("https://evil.com")).toBe("/admin/today");
    expect(safeNext("/admin/login")).toBe("/admin/today");
    expect(safeNext(null)).toBe("/admin/today");
  });
});

describe("safeNext: strict allow-list (open redirect, fix round 1)", () => {
  it.each([
    "/\t/evil.com",
    "/%09/evil.com",
    "/\n/evil.com",
    "/%0a/evil.com",
    "/%0d%0a/evil.com",
    "/\\evil.com",
    "/%5cevil.com",
    "/admin\\..\\..\\evil.com",
    "/admin/%5c%5cevil.com",
    "/admin/ x",
    "/admin/\u0000",
    "/%2F%2Fevil.com",
    "%2F%2Fevil.com",
    "/deals",
    "/administrator",
    "javascript:alert(1)",
    "/admin/%E0%A4%A",
  ])("rejects %j", (bad) => {
    expect(safeNext(bad)).toBe("/admin/today");
  });

  it.each([
    ["/admin", "/admin"],
    ["/admin/customers?sel=42", "/admin/customers?sel=42"],
    ["/admin/crm-admin?tab=log#x", "/admin/crm-admin?tab=log#x"],
    ["%2Fadmin%2Fmap", "/admin/map"],
  ])("keeps %j", (good, want) => {
    expect(safeNext(good)).toBe(want);
  });
});
