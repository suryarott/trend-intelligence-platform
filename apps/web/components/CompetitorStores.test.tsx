import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getCompetitorStoreWeek: vi.fn(), getStoreMatches: vi.fn() };
});

import { getCompetitorStoreWeek, getStoreMatches, type StoreWeek } from "@/lib/api";
import { CompetitorStoresCard, StoreMatchesCard } from "@/components/CompetitorStores";

afterEach(() => vi.clearAllMocks());

const item = { domain: "allbirds.com", product_key: "shopify:1", url: "https://allbirds.com/products/wool-runner", title: "Wool Runner", currency: null,
  availability: "in_stock", captured_on: "2026-10-26", previous_on: "2026-10-19" };

describe("Competitor stores card", () => {
  it("shows new products, price moves and stockouts with links to the stores' pages", async () => {
    vi.mocked(getCompetitorStoreWeek).mockResolvedValue({
      stores: ["allbirds.com"],
      new_products: [{ domain: "allbirds.com", url: "https://allbirds.com/products/tree-dasher", title: "Tree Dasher 2, 135.00", price: "135.00", seen_on: "2026-10-26" }],
      price_moves: [{ ...item, price: 80, previous_price: 100, change_pct: -20 }],
      stockouts: [{ ...item, product_key: "shopify:2", title: "Wool Lounger", availability: "out_of_stock", price: 95, previous_price: 95 }],
    });
    render(<CompetitorStoresCard token="tok" />);
    expect(await screen.findByText("Tree Dasher 2, 135.00")).toBeTruthy();
    expect(screen.getByText("-20%")).toBeTruthy();
    expect(screen.getByText(/\$100\.00 → \$80\.00/)).toBeTruthy();
    expect(screen.getByText(/in stock on 2026-10-19/)).toBeTruthy();
    expect(screen.getByRole("link", { name: /Wool Runner/ }).getAttribute("href")).toBe("https://allbirds.com/products/wool-runner");
  });

  it("renders nothing without stores, and says when a week was quiet", async () => {
    vi.mocked(getCompetitorStoreWeek).mockResolvedValue({ stores: [], new_products: [], price_moves: [], stockouts: [] } as StoreWeek);
    const { container } = render(<CompetitorStoresCard token="tok" />);
    await waitFor(() => expect(getCompetitorStoreWeek).toHaveBeenCalled());
    expect(container.textContent).toBe("");
    vi.mocked(getCompetitorStoreWeek).mockResolvedValue({ stores: ["allbirds.com"], new_products: [], price_moves: [], stockouts: [] });
    render(<CompetitorStoresCard token="tok" />);
    expect(await screen.findByText(/No new products, price changes or stockouts/)).toBeTruthy();
  });
});

describe("Store matches on Product Detail", () => {
  it("lists the closest store products with the previous price and stock, and nothing when none match", async () => {
    vi.mocked(getStoreMatches).mockResolvedValue([{ domain: "allbirds.com", title: "Wool Runner Mizzle", url: "javascript:alert(1)", price: 80, compare_at_price: 110,
      currency: "USD", availability: "out_of_stock", image_url: null, captured_on: "2026-10-26", previous_price: 100, previous_availability: "in_stock",
      previous_on: "2026-10-19", match: 0.8 }]);
    render(<StoreMatchesCard token="tok" productId="p1" />);
    expect(await screen.findByText(/80% of the name's words/)).toBeTruthy();
    expect(screen.getByText("Out of stock")).toBeTruthy();
    expect(screen.getByText("$100.00")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull(); // not an https link: shown as text
    expect(getStoreMatches).toHaveBeenCalledWith("tok", "p1");
  });
});
