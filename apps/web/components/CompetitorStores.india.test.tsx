import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// An India deployment (NEXT_PUBLIC_MARKET=IN): a store price with no currency (a Shopify product list) is shown in rupees, not dollars.
vi.mock("@/lib/market", () => ({ MARKET: { code: "IN", country: "India", amazon: "Amazon India", currency: "INR" } }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getStoreMatches: vi.fn().mockResolvedValue([{ domain: "fabindia.com", title: "Cotton Kurta", url: null, price: 1290, compare_at_price: null,
    currency: null, availability: "in_stock", image_url: null, captured_on: "2026-10-28", previous_price: null, previous_availability: null, previous_on: null, match: 1 }]) };
});

import { StoreMatchesCard } from "@/components/CompetitorStores";

describe("Store prices on an India deployment", () => {
  it("shows a price without a currency in rupees", async () => {
    render(<StoreMatchesCard token="tok" productId="p1" />);
    expect((await screen.findByText(/1,290/)).textContent).toMatch(/₹/);
  });
});
