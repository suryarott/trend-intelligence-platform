import type React from "react";
import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/trends/relevant" }));
vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a> }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/components/ProductDemandSection", () => ({ ProductDemandSection: () => null }));
vi.mock("@/lib/session", () => ({ useRequireSession: () => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true }) }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getRelevantTrends: vi.fn(), getYourProductsTrends: vi.fn(), getDiscovery: vi.fn() };
});

import { getDiscovery, getRelevantTrends, getYourProductsTrends, type RelevantTrend } from "@/lib/api";
import RelevantTrendsPage from "@/app/trends/relevant/page";

const trend = (id: string, name: string, sells: string[], ideas: string[], strength: number): RelevantTrend => ({
  trend_id: id, trend_name: name, trend_type: ["product"], lifecycle_stage: "ACCELERATING", trend_strength: strength, client_relevance: 40, opportunity: 30,
  confidence: 60, action: "MONITOR", opportunity_status: "active", opportunity_id: `opp-${id}`, matched_catalog_products: sells, suggested_products: ideas,
} as RelevantTrend);

function serve(items: RelevantTrend[]) {
  vi.mocked(getRelevantTrends).mockResolvedValue(items);
  vi.mocked(getYourProductsTrends).mockResolvedValue([]);
  vi.mocked(getDiscovery).mockResolvedValue({ phrases: [] } as never);
}

afterEach(() => vi.clearAllMocks());

describe("the relevant trends page", () => {
  it("lists idea-only trends under 'Ideas in your industries', strongest first, labelled as not tied to the catalog", async () => {
    serve([
      trend("a", "Trail running gear", [], ["Trail running vest"], 9),
      trend("b", "Recovery sandals", [], ["Recovery slides"], 12),
      trend("c", "Portable speakers", ["Anker Motion Boom"], [], 15),
    ]);
    render(<RelevantTrendsPage />);

    const heading = await screen.findByRole("heading", { name: "Ideas in your industries" });
    const section = heading.closest("section") as HTMLElement;
    const cards = within(section).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(cards).toEqual(["Recovery slides", "Trail running vest"]);
    expect(within(section).getAllByText(/not tied to your catalog/)).toHaveLength(2);
    expect(within(section).getByText(/trend strength 12\/100/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Trends affecting products you already sell" })).toBeTruthy();
  });

  it("says why there are no additions, pointing to the ideas only when there are some", async () => {
    serve([trend("a", "Recovery sandals", [], ["Recovery slides"], 12)]);
    const { unmount } = render(<RelevantTrendsPage />);
    expect(await screen.findByText(/The ideas below are demand in your industries/)).toBeTruthy();
    unmount();

    serve([trend("c", "Portable speakers", ["Anker Motion Boom"], [], 15)]);
    render(<RelevantTrendsPage />);
    expect(await screen.findByText(/No additions yet/)).toBeTruthy();
    expect(screen.queryByText(/ideas below/)).toBeNull();
    expect(screen.queryByRole("heading", { name: "Ideas in your industries" })).toBeNull();
  });

  it("keeps a trend that matches both what they sell and an idea under 'Potential products to add', not in the ideas list", async () => {
    serve([trend("a", "Badminton", ["Badminton racket"], ["Pickleball paddle"], 40)]);
    render(<RelevantTrendsPage />);
    expect(await screen.findByText("Potential addition · not in your catalog")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Ideas in your industries" })).toBeNull();
  });
});
