import type React from "react";
import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/trends/relevant" }));
vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a> }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/components/UpsideList", () => ({ UpsideList: () => <h2>Products with upside in your industries</h2> }));
const sessionMock = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true })); // one object, as the real hook keeps it
vi.mock("@/lib/session", () => ({ useRequireSession: () => sessionMock }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getRelevantTrends: vi.fn(), getDiscovery: vi.fn() };
});

import { getDiscovery, getRelevantTrends, type RelevantTrend } from "@/lib/api";
import RelevantTrendsPage from "@/app/trends/relevant/page";

const trend = (id: string, name: string, sells: string[], ideas: string[], strength: number): RelevantTrend => ({
  trend_id: id, trend_name: name, trend_type: ["product"], lifecycle_stage: "ACCELERATING", trend_strength: strength, client_relevance: 40, opportunity: 30,
  confidence: 60, action: "MONITOR", opportunity_status: "active", opportunity_id: `opp-${id}`, matched_catalog_products: sells, suggested_products: ideas,
} as RelevantTrend);

function serve(items: RelevantTrend[]) {
  vi.mocked(getRelevantTrends).mockResolvedValue(items);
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
    expect(screen.queryByRole("heading", { name: "Trends affecting products you already sell" })).toBeNull(); // on the Board, not repeated here
    expect(screen.queryByText("Portable speakers")).toBeNull();
  });

  it("leads with the products with upside in the client's industries", async () => {
    serve([]);
    render(<RelevantTrendsPage />);
    expect(await screen.findByRole("heading", { name: "Products with upside in your industries" })).toBeTruthy();
    expect(screen.queryByText(/No additions yet/)).toBeNull();
  });

  it("lists a trend that matches both what they sell and an idea on its own, not in the ideas list, and hides that list when empty", async () => {
    serve([trend("a", "Badminton", ["Badminton racket"], ["Pickleball paddle"], 40)]);
    render(<RelevantTrendsPage />);
    expect(await screen.findByText("Potential addition · not in your catalog")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Trends linking what you sell to a new product" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Ideas in your industries" })).toBeNull();
  });

  it("shows no linking section when no trend links what they sell to a new product, and points to the Board for those", async () => {
    serve([trend("c", "Portable speakers", ["Anker Motion Boom"], [], 15)]);
    render(<RelevantTrendsPage />);
    expect(await screen.findByRole("link", { name: "Board" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Trends linking what you sell to a new product" })).toBeNull();
  });
});
