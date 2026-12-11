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
