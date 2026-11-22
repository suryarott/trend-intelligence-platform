import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { MarketplaceMomentum, MarketplaceMovement } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getMarketplaceMomentum: vi.fn() };
});

import { getMarketplaceMomentum } from "@/lib/api";
import { listingLabel, MarketplaceMomentumCard, movementText } from "@/components/MarketplaceMomentumCard";

const get = vi.mocked(getMarketplaceMomentum);

const mv = (over: Partial<MarketplaceMovement>): MarketplaceMovement => ({
  metric: "rank_climb", value: 12, rank: 4, day: "2026-11-20", source: "scrape_amazon_charts", listing: "bestsellers/kitchen-dining",
  url: "https://www.amazon.com/dp/B0ABC12345", ...over,
});

const empty: MarketplaceMomentum = { asin: "B0ABC12345", window_days: 14, movements: [], factor: 0 };

function show(data: MarketplaceMomentum) {
  get.mockResolvedValue(data);
  render(<MarketplaceMomentumCard token="t" productId="p1" />);
}

afterEach(() => vi.clearAllMocks());

describe("movement text and listing labels", () => {
  it("states the numbers only", () => {
    expect(movementText(mv({}))).toBe("Up 12 places to #4");
    expect(movementText(mv({ value: -3, rank: 20 }))).toBe("Down 3 places to #20");
    expect(movementText(mv({ value: 5, rank: null }))).toBe("Up 5 places");
    expect(movementText(mv({ metric: "new_on_chart", value: 7 }))).toBe("New on the chart at #7");
    expect(movementText(mv({ metric: "new_on_chart", value: 6, source: "scrape_search" }))).toBe("New in the top 10 at #6");
    expect(movementText(mv({ metric: "review_velocity", value: 2.46 }))).toBe("2.5 new reviews a day");
  });

  it("names the chart or the search", () => {
    expect(listingLabel(mv({}))).toBe("Amazon Best Sellers · kitchen dining");
    expect(listingLabel(mv({ listing: "new-releases" }))).toBe("Amazon New Releases");
    expect(listingLabel(mv({ source: "scrape_search", listing: "garlic press" }))).toBe("Amazon search “garlic press”");
  });
});

describe("MarketplaceMomentumCard", () => {
  it("asks for an ASIN when the product has none", async () => {
    show({ ...empty, asin: null });
    expect(await screen.findByText(/Add the product's Amazon ASIN/)).toBeTruthy();
  });

  it("says when nothing moved in the window", async () => {
    show(empty);
    expect(await screen.findByText("No chart or search movement for B0ABC12345 in the last 14 days.")).toBeTruthy();
  });

  it("lists each movement and links only https listings", async () => {
    show({ ...empty, factor: 1, movements: [mv({}), mv({ metric: "review_velocity", value: 3, source: "scrape_search", listing: "garlic press", url: "javascript:alert(1)" })] });
    expect(await screen.findByText("Up 12 places to #4")).toBeTruthy();
    expect(screen.getByText("3 new reviews a day")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Amazon Best Sellers · kitchen dining" }).getAttribute("href")).toBe("https://www.amazon.com/dp/B0ABC12345");
    expect(screen.queryByRole("link", { name: /garlic press/ })).toBeNull();
    expect(screen.getByText(/only once a scoring rule version that uses it is published/)).toBeTruthy();
  });

  it("says so when loading fails", async () => {
    get.mockRejectedValue(new Error("boom"));
    render(<MarketplaceMomentumCard token="t" productId="p1" />);
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy();
  });
});
