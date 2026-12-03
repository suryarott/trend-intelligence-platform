import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getFlipkartVelocity: vi.fn() };
});

import { getFlipkartVelocity, type FlipkartVelocity as Listing } from "@/lib/api";
import { FlipkartVelocity, paceCell } from "@/components/FlipkartVelocity";

const listing = (over: Partial<Listing> = {}): Listing => ({
  fsn: "KTAGZ7YQH8XJ2MPA", title: "Cotton Kurta Blue", url: "https://www.flipkart.com/x", rank: 4, rank_before: 18, places_per_week: 14,
  rating_count: 1300, ratings_per_day: 10, price: 499, mrp: 999, discount_pct: 50, yours: true, ...over,
});

describe("Flipkart velocity", () => {
  it("says the rank pace in one cell", () => {
    expect(paceCell(listing(), true)).toBe("▲ 14/wk");
    expect(paceCell(listing({ places_per_week: -2 }), true)).toBe("▼ 2/wk");
    expect(paceCell(listing({ places_per_week: 0 }), true)).toBe("same");
    expect(paceCell(listing({ rank_before: null, places_per_week: null }), true)).toBe("new");
    expect(paceCell(listing(), false)).toBe("—");
  });

  it("loads on demand and marks the client's own listing", async () => {
    vi.mocked(getFlipkartVelocity).mockResolvedValue([
      { phrase: "cotton kurta", captured_on: "2026-12-02", compared_on: "2026-11-25", listings: [listing(), listing({ yours: false, title: "Rival", fsn: null, ratings_per_day: null })] },
    ]);
    render(<FlipkartVelocity token="t" productId="p1" />);
    fireEvent.click(screen.getByText("Flipkart velocity"));
    expect(await screen.findByText("Cotton Kurta Blue")).toBeTruthy();
    expect(getFlipkartVelocity).toHaveBeenCalledWith("t", "p1");
    expect(screen.getByText("yours")).toBeTruthy();
    expect(screen.getByText(/compared with 2026-11-25/)).toBeTruthy();
    expect(screen.getByText(/not units sold/)).toBeTruthy();
  });
});
