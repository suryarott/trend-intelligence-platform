import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getChartCategories: vi.fn(), getCategoryTrending: vi.fn(), getCategoryMarket: vi.fn() };
});

import { ApiError, getCategoryMarket, getCategoryTrending, getChartCategories, type ChartCategory, type TrendingItem } from "@/lib/api";
import { CategoryTrending, filterCategories, pageText, sortItems, velocityText } from "@/components/CategoryTrending";

const category = (path: string, label: string): ChartCategory => ({ path, label, latest_on: "2026-11-28", readings: 2, has_best_sellers: true, has_new_releases: true, sites: [] });
const categories = [category("kitchen", "Kitchen & Dining"), category("pet-supplies", "Pet Supplies"), category("fashion/1040658", "Men's clothing")];
const item = (over: Partial<TrendingItem>): TrendingItem => ({
  rank: 1, asin: "B000000001", title: "Air Fryer", price: 59.99, currency: "USD", rating: 4.6, reviews: 1200, url: "https://www.amazon.com/dp/B000000001",
  image_url: null, previous_rank: 1, rank_change: 0, places_per_week: 0, reviews_per_day: 3, new_on_chart: false, bought_past_month: null,
  bsr: null, bsr_category: null, bsr_change: null, mrp: null, seller: null, ...over,
});
const items = [
  item({}),
  item({ rank: 2, asin: "B000000002", title: "Knife Set", previous_rank: 20, rank_change: 18, places_per_week: 18, reviews_per_day: 12, bought_past_month: 2000 }),
  item({ rank: 3, asin: "B000000003", title: "Rice Cooker", previous_rank: null, rank_change: null, places_per_week: null, reviews_per_day: null, new_on_chart: true }),
  item({ rank: 4, asin: "B000000004", title: "Kettle", previous_rank: 2, rank_change: -2, places_per_week: -2, reviews_per_day: 1 }),
];

beforeEach(() => {
  vi.mocked(getCategoryMarket).mockRejectedValue(new ApiError(404, "No best-seller readings for this category yet"));
});
afterEach(() => vi.clearAllMocks());

describe("CategoryTrending helpers", () => {
  it("finds a department by any words of its name", () => {
    expect(filterCategories(categories, "kit").map((c) => c.path)).toEqual(["kitchen"]);
    expect(filterCategories(categories, "dining KITCHEN").map((c) => c.path)).toEqual(["kitchen"]);
    expect(filterCategories(categories, "  ")).toHaveLength(3);
    expect(filterCategories(categories, "shoes")).toEqual([]);
  });

  it("sorts by climb with new entries first, and by review pace with missing figures last", () => {
    expect(sortItems(items, "climb").map((i) => i.rank)).toEqual([3, 2, 1, 4]);
    expect(sortItems(items, "reviews").map((i) => i.rank)).toEqual([2, 1, 4, 3]);
    expect(sortItems([...items].reverse(), "rank").map((i) => i.rank)).toEqual([1, 2, 3, 4]);
    expect(sortItems(items, "bought").map((i) => i.rank)).toEqual([2, 1, 3, 4]);
  });

  it("says how fast a product moves", () => {
    expect(velocityText(items[1])).toBe("+18 places a week · +12 reviews a day · 2,000+ bought last month");
    expect(velocityText(items[2])).toBe("new on the chart");
    expect(velocityText(items[3])).toBe("-2 places a week · +1 reviews a day");
    expect(velocityText(item({ places_per_week: null, reviews_per_day: null }))).toBe("");
  });

  it("says what the product page adds: its Best Sellers Rank and how it moved, the MRP above the price, the seller", () => {
    expect(pageText(item({ bsr: 1240, bsr_category: "Kitchen & Dining", bsr_change: 1800, mrp: 89.99, seller: "Amazon.com" })))
      .toBe("Best Sellers Rank #1,240 in Kitchen & Dining (+1,800 in a week) · MRP $89.99 · sold by Amazon.com");
    expect(pageText(item({ bsr: 40, bsr_change: -3, mrp: 59.99 }))).toBe("Best Sellers Rank #40 (-3 in a week)");  // MRP = price: not shown
    expect(pageText(item({}))).toBe("");
  });
});

describe("CategoryTrending", () => {
  it("searches the departments, shows one department's chart with velocity, and offers it for exploring", async () => {
    vi.mocked(getChartCategories).mockResolvedValue(categories);
    vi.mocked(getCategoryTrending).mockResolvedValue({ path: "kitchen", label: "Kitchen & Dining", captured_on: "2026-11-28", previous_on: "2026-11-21",
      best_sellers: items, new_releases: [item({ asin: "B00000000N", title: "Smart Mug" })], new_releases_on: "2026-11-28", new_releases_previous_on: "2026-11-20" });
    const onExplore = vi.fn().mockResolvedValue(undefined);
    render(<CategoryTrending token="t" onExplore={onExplore} />);
    await screen.findByRole("button", { name: "Pet Supplies" });
    fireEvent.change(screen.getByLabelText("Search categories"), { target: { value: "kitchen" } });
    expect(screen.queryByRole("button", { name: "Pet Supplies" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Kitchen & Dining" }));

    const chart = await screen.findByRole("list", { name: "Best Sellers" });
    expect(getCategoryTrending).toHaveBeenCalledWith("t", "kitchen");
    expect(within(chart).getByText("+18 places a week · +12 reviews a day · 2,000+ bought last month")).toBeTruthy();
    expect(screen.getByText(/compared with 2026-11-21/)).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "New Releases" })).getByText("Smart Mug")).toBeTruthy();
    expect(screen.getByText("New Releases of 2026-11-28, compared with 2026-11-20")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Fastest climbing" }));
    expect(within(chart).getAllByRole("link").map((a) => a.textContent)).toEqual(["Rice Cooker", "Knife Set", "Air Fryer", "Kettle"]);

    fireEvent.click(screen.getByRole("button", { name: /Explore this category/ }));
    expect(onExplore).toHaveBeenCalledWith("Kitchen & Dining");
  });

  it("says when nothing can be compared yet and hides exploring from viewers", async () => {
    vi.mocked(getChartCategories).mockResolvedValue(categories);
    vi.mocked(getCategoryTrending).mockResolvedValue({ path: "kitchen", label: "Kitchen & Dining", captured_on: "2026-11-28", previous_on: null,
      best_sellers: [item({ previous_rank: null, rank_change: null, places_per_week: null })], new_releases: [], new_releases_on: null, new_releases_previous_on: null });
    render(<CategoryTrending token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Kitchen & Dining" }));
    expect(await screen.findByText(/Movement shows once there is a reading a week older/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Explore this category/ })).toBeNull();
  });

  it("says so when no chart has been read in the market", async () => {
    vi.mocked(getChartCategories).mockResolvedValue([]);
    render(<CategoryTrending token="t" />);
    expect(await screen.findByText("No category charts have been read in your market yet.")).toBeTruthy();
  });

  it("shows a department only another site lists with its market analysis and no Amazon chart call", async () => {
    vi.mocked(getChartCategories).mockResolvedValue([{ ...category("headphones", "Headphones"), has_best_sellers: false, has_new_releases: false, sites: ["bestbuy"] }]);
    vi.mocked(getCategoryMarket).mockResolvedValue({ path: "headphones", label: "Headphones", findings: [], sites: [{
      marketplace: "bestbuy", name: "Best Buy", captured_on: "2026-12-05", previous_on: null, products: 1, currency: "USD", price_low: 99, price_median: 99,
      price_high: 99, rating_median: 4.5, ratings_median: 800, discounted_share: null, discount_median_pct: null, new_entrants: null,
      items: [item({ asin: "6505727", title: "Wireless Earbuds", previous_rank: null, rank_change: null, places_per_week: null })] }] });
    render(<CategoryTrending token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Headphones" }));
    expect(within(await screen.findByRole("list", { name: "Best Buy best sellers" })).getByText("Wireless Earbuds")).toBeTruthy();
    expect(getCategoryTrending).not.toHaveBeenCalled();
    expect(getCategoryMarket).toHaveBeenCalledWith("t", "headphones");
  });
});
