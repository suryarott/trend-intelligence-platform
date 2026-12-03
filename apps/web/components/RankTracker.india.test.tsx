import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/market", () => ({ MARKET: { code: "IN", country: "India", amazon: "Amazon India", currency: "INR" } }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getRankTracker: vi.fn(), getRankEvents: vi.fn().mockResolvedValue([]) };
});

import { getRankTracker } from "@/lib/api";
import { RankTracker } from "@/components/RankTracker";

describe("the India rank tracker", () => {
  it("shows the Flipkart place next to the Amazon.in one", async () => {
    vi.mocked(getRankTracker).mockResolvedValue({
      products: [{
        product_id: "p1", product: "Cotton Kurta", asin: null, flipkart_fsn: "KTAGZ7YQH8XJ2MPA", top10: 0, top50: 0, not_found: 0, not_read: 0,
        top10_before: 0,
        phrases: [{
          tracked_id: null, phrase: "cotton kurta", tag: null, status: "no_asin", rank: null, depth: null, organic: false, captured_on: null,
          rank_before: null, before_on: null, change: null, monthly_searches: null,
          flipkart: { captured_on: "2026-12-02", rank: 4, depth: 40, held: true, before_on: "2026-11-25", rank_before: 18, change: 14 },
        }],
      }],
      available_phrases: ["cotton kurta"], tracked: 0, cap: 50, refresh_days: 1, as_of: null,
    });
    render(<RankTracker token="t" />);
    expect(await screen.findByText("Cotton Kurta")).toBeTruthy();
    expect(screen.getByText("Flipkart")).toBeTruthy();
    expect(screen.getByText("#4 ▲14")).toBeTruthy();
    expect(screen.getByText("FSN KTAGZ7YQH8XJ2MPA")).toBeTruthy();
  });
});
