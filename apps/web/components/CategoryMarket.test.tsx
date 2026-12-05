import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getCategoryMarket: vi.fn() };
});

import { getCategoryMarket, type SiteBestSellers, type TrendingItem } from "@/lib/api";
import { CategoryMarket, siteFacts } from "@/components/CategoryMarket";

const item = (over: Partial<TrendingItem>): TrendingItem => ({
  rank: 1, asin: "X1", title: "Pressure Cooker", price: 1299, currency: "INR", rating: 4.3, reviews: 5400, url: "https://www.flipkart.com/p/x1",
  image_url: null, previous_rank: null, rank_change: null, places_per_week: null, reviews_per_day: null, new_on_chart: false, bought_past_month: null,
  bsr: null, bsr_category: null, bsr_change: null, mrp: null, seller: null, ...over,
});
const site = (over: Partial<SiteBestSellers>): SiteBestSellers => ({
  marketplace: "flipkart", name: "Flipkart", captured_on: "2026-12-05", previous_on: "2026-11-28", products: 40, currency: "INR", price_low: 299,
  price_median: 499, price_high: 899, rating_median: 4.2, ratings_median: 3100, discounted_share: 0.82, discount_median_pct: 55, new_entrants: 6,
  items: [item({})], ...over,
});
const Row = ({ item: i }: { item: TrendingItem }) => <li>{i.title}</li>;

afterEach(() => vi.clearAllMocks());

describe("CategoryMarket", () => {
  it("puts a site's list into figures and leaves missing ones out", () => {
    expect(siteFacts(site({}))).toEqual([
      "Median price ₹499.00 (half between ₹299.00 and ₹899.00)", "Median 4.2★ over 3,100 ratings", "82% below MRP, by a median 55%", "6 new since 2026-11-28",
    ]);
    expect(siteFacts(site({ price_low: 10, price_median: 10, price_high: 10, currency: "USD", rating_median: null, ratings_median: null, discounted_share: null,
      new_entrants: null }))).toEqual(["Median price $10.00"]);
    expect(siteFacts(site({ discounted_share: 0, discount_median_pct: null }))).toContain("No discounts below MRP");
  });

  it("shows the findings and every marketplace, another site's list first, and switches lists", async () => {
    vi.mocked(getCategoryMarket).mockResolvedValue({ path: "kitchen", label: "Home & Kitchen", findings: ["Flipkart's best sellers sell at a median ₹499, 35% below Amazon's ₹769."],
      sites: [site({ marketplace: "amazon", name: "Amazon", items: [item({ title: "Amazon Kettle" })] }), site({})] });
    render(<CategoryMarket token="t" path="kitchen" Row={Row} />);
    expect(await screen.findByText(/35% below Amazon/)).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Flipkart best sellers" })).getByText("Pressure Cooker")).toBeTruthy();
    fireEvent.click(within(screen.getByRole("list", { name: "Marketplaces" })).getByRole("button", { name: /Amazon/ }));
    expect(within(screen.getByRole("list", { name: "Amazon best sellers" })).getByText("Amazon Kettle")).toBeTruthy();
  });

  it("shows nothing when no site has a list yet", async () => {
    const { ApiError } = await import("@/lib/api");
    vi.mocked(getCategoryMarket).mockRejectedValue(new ApiError(404, "No best-seller readings for this category yet"));
    const { container } = render(<CategoryMarket token="t" path="kitchen" Row={Row} />);
    await vi.waitFor(() => expect(getCategoryMarket).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).toBe("");
  });
});
