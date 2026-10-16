import { describe, expect, it } from "vitest";
import { activeHref, ADMIN_NAVIGATION, CLIENT_NAVIGATION } from "@/lib/nav";

describe("the highlighted menu item", () => {
  it("is the most specific one the path sits under, never two", () => {
    expect(activeHref("/trends/relevant", CLIENT_NAVIGATION)).toBe("/trends/relevant");
    expect(activeHref("/trends", CLIENT_NAVIGATION)).toBe("/trends");
    expect(activeHref("/trends/abc-123", CLIENT_NAVIGATION)).toBe("/trends"); // a trend's own page
    expect(activeHref("/opportunities/42", CLIENT_NAVIGATION)).toBe("/opportunities");
    expect(activeHref("/", CLIENT_NAVIGATION)).toBe("/");
    expect(activeHref("/admin/creators", ADMIN_NAVIGATION)).toBe("/admin/creators");
    expect(activeHref("/admin", ADMIN_NAVIGATION)).toBe("/admin");
  });

  it("matches whole path segments only", () => {
    expect(activeHref("/dealsx", CLIENT_NAVIGATION)).toBeNull();
    expect(activeHref("/settings", CLIENT_NAVIGATION)).toBeNull(); // not under Dashboard ("/")
  });
});
