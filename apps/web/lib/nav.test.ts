import { describe, expect, it } from "vitest";
import { activeHref, ADMIN_NAVIGATION, CLIENT_NAVIGATION, sectionTabs } from "@/lib/nav";

describe("the highlighted menu item", () => {
  it("is the most specific one the path sits under, never two", () => {
    expect(activeHref("/trends", CLIENT_NAVIGATION)).toBe("/trends");
    expect(activeHref("/trends/abc-123", CLIENT_NAVIGATION)).toBe("/trends"); // a trend's own page
    expect(activeHref("/opportunities/42", CLIENT_NAVIGATION)).toBe("/opportunities");
    expect(activeHref("/", CLIENT_NAVIGATION)).toBe("/");
    expect(activeHref("/ask", CLIENT_NAVIGATION)).toBe("/ask");
    expect(activeHref("/admin/creators", ADMIN_NAVIGATION)).toBe("/admin/creators");
    expect(activeHref("/admin/ask", ADMIN_NAVIGATION)).toBe("/admin/ask");
    expect(activeHref("/admin", ADMIN_NAVIGATION)).toBe("/admin");
  });

  it("is the section a tab belongs to", () => {
    expect(activeHref("/trends/relevant", CLIENT_NAVIGATION)).toBe("/opportunities"); // matched trends are a tab of Opportunities
    expect(activeHref("/research", CLIENT_NAVIGATION)).toBe("/reports");
    expect(activeHref("/results", CLIENT_NAVIGATION)).toBe("/reports");
    expect(activeHref("/rank-tracker", CLIENT_NAVIGATION)).toBe("/trends"); // Search
    expect(activeHref("/sales", CLIENT_NAVIGATION)).toBe("/catalog");
    expect(activeHref("/news", CLIENT_NAVIGATION)).toBe("/discover");
    expect(activeHref("/deals", CLIENT_NAVIGATION)).toBe("/pricing");
  });

  it("matches whole path segments only", () => {
    expect(activeHref("/dealsx", CLIENT_NAVIGATION)).toBeNull();
    expect(activeHref("/settings", CLIENT_NAVIGATION)).toBeNull(); // not under Dashboard ("/")
  });
});

describe("the menu", () => {
  // 11 since 2026-12-11: Surya put Ask in the main menu (docs/RAG_PLAN.md, phase 4).
  it("has at most 11 entries in 4 groups, lists no page twice and still reaches every page it used to", () => {
    const entries = CLIENT_NAVIGATION.flatMap((g) => g.items);
    expect(CLIENT_NAVIGATION.map((g) => g.label)).toEqual(["This week", "Market", "Your business", "More"]);
    expect(entries.length).toBeLessThanOrEqual(11);
    const hrefs = entries.flatMap((i) => (i.tabs ?? []).map((t) => t.href).concat(i.tabs ? [] : [i.href]));
    expect(new Set(hrefs).size).toBe(hrefs.length);
    const reachable = new Set(entries.flatMap((i) => [i.href, ...(i.tabs ?? []).map((t) => t.href)]));
    for (const href of ["/", "/ask", "/trends", "/trends/relevant", "/research", "/discover", "/news", "/catalog", "/sales", "/pricing", "/deals",
      "/opportunities", "/buy-list", "/alerts", "/reports", "/team", "/rank-tracker", "/results"]) {
      expect(reachable.has(href)).toBe(true);
    }
  });
});

describe("section tabs", () => {
  it("show the section's pages with the current one active", () => {
    expect(sectionTabs("/reports", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Weekly report", "Research", "Your results"]);
    expect(sectionTabs("/research", CLIENT_NAVIGATION)).toEqual({ tabs: expect.any(Array), active: "/research" });
    expect(sectionTabs("/trends/relevant", CLIENT_NAVIGATION)?.active).toBe("/trends/relevant");
    expect(sectionTabs("/trends/abc-123", CLIENT_NAVIGATION)?.active).toBe("/trends"); // a trend's page sits under the explorer
    expect(sectionTabs("/deals", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Pricing", "Deals"]);
    expect(sectionTabs("/billing", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Members", "Billing"]);
    expect(sectionTabs("/rank-tracker", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Trends & keywords", "Rank Tracker"]);
    expect(sectionTabs("/trends/relevant", CLIENT_NAVIGATION)?.tabs.map((t) => t.name)).toEqual(["Board", "New product ideas"]);
  });

  it("are absent on a page without siblings", () => {
    expect(sectionTabs("/alerts", CLIENT_NAVIGATION)).toBeNull();
    expect(sectionTabs("/buy-list", CLIENT_NAVIGATION)).toBeNull();
  });
});
