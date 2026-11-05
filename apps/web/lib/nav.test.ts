import { describe, expect, it } from "vitest";
import { activeHref, ADMIN_NAVIGATION, CLIENT_NAVIGATION, sectionTabs } from "@/lib/nav";

describe("the highlighted menu item", () => {
  it("is the most specific one the path sits under, never two", () => {
    expect(activeHref("/trends", CLIENT_NAVIGATION)).toBe("/trends");
    expect(activeHref("/trends/abc-123", CLIENT_NAVIGATION)).toBe("/trends"); // a trend's own page
    expect(activeHref("/opportunities/42", CLIENT_NAVIGATION)).toBe("/opportunities");
    expect(activeHref("/", CLIENT_NAVIGATION)).toBe("/");
    expect(activeHref("/admin/creators", ADMIN_NAVIGATION)).toBe("/admin/creators");
    expect(activeHref("/admin", ADMIN_NAVIGATION)).toBe("/admin");
  });

  it("is the section a tab belongs to", () => {
    expect(activeHref("/trends/relevant", CLIENT_NAVIGATION)).toBe("/trends");
    expect(activeHref("/research", CLIENT_NAVIGATION)).toBe("/trends");
    expect(activeHref("/news", CLIENT_NAVIGATION)).toBe("/discover");
    expect(activeHref("/deals", CLIENT_NAVIGATION)).toBe("/pricing");
  });

  it("matches whole path segments only", () => {
    expect(activeHref("/dealsx", CLIENT_NAVIGATION)).toBeNull();
    expect(activeHref("/settings", CLIENT_NAVIGATION)).toBeNull(); // not under Dashboard ("/")
  });
});

describe("the menu", () => {
  it("has at most 12 entries in 4 groups and still reaches every page it used to", () => {
    const entries = CLIENT_NAVIGATION.flatMap((g) => g.items);
    expect(CLIENT_NAVIGATION.map((g) => g.label)).toEqual(["This week", "Market", "Your business", "Reports & alerts"]);
    expect(entries.length).toBeLessThanOrEqual(12);
    const reachable = new Set(entries.flatMap((i) => [i.href, ...(i.tabs ?? []).map((t) => t.href)]));
    for (const href of ["/", "/trends", "/trends/relevant", "/research", "/keywords", "/discover", "/news", "/catalog", "/sales", "/pricing", "/deals",
      "/opportunities", "/buy-list", "/alerts", "/reports", "/team", "/rank-tracker"]) {
      expect(reachable.has(href)).toBe(true);
    }
  });
});

describe("section tabs", () => {
  it("show the section's pages with the current one active", () => {
    expect(sectionTabs("/research", CLIENT_NAVIGATION)).toEqual({ tabs: expect.any(Array), active: "/research" });
    expect(sectionTabs("/trends/relevant", CLIENT_NAVIGATION)?.active).toBe("/trends/relevant");
    expect(sectionTabs("/trends/abc-123", CLIENT_NAVIGATION)?.active).toBe("/trends"); // a trend's page sits under the explorer
    expect(sectionTabs("/deals", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Pricing", "Deals"]);
    expect(sectionTabs("/rank-tracker", CLIENT_NAVIGATION)).toEqual({ tabs: [{ name: "Keywords", href: "/keywords" }, { name: "Rank Tracker", href: "/rank-tracker" }], active: "/rank-tracker" });
  });

  it("are absent on a page without siblings", () => {
    expect(sectionTabs("/team", CLIENT_NAVIGATION)).toBeNull();
    expect(sectionTabs("/buy-list", CLIENT_NAVIGATION)).toBeNull();
  });
});
