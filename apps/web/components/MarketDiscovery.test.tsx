import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getUpside: vi.fn(), getDiscoveryCategories: vi.fn(), addDiscoveryCategory: vi.fn(), removeDiscoveryCategory: vi.fn(),
    getChartCategories: vi.fn().mockResolvedValue([]), getCategoryTrending: vi.fn() };
});

import { addDiscoveryCategory, ApiError, getDiscoveryCategories, getUpside, removeDiscoveryCategory, type Upside, type UpsideItem } from "@/lib/api";
import { categoryStatus, MarketDiscovery } from "@/components/MarketDiscovery";
import { marketplacesOf } from "@/components/UpsideList";

const item = (over: Partial<UpsideItem>): UpsideItem => ({
  asin: "B000000001", marketplace: "amazon", title: "Air Fryer 5L", url: "https://www.amazon.com/dp/B000000001", price: 60, chart: null, chart_rank: null,
  chart_change: null, new_on_chart: false, phrase: "air fryer", social_phrase: "air fryer", bought_past_month: 2000, bought_before: null, reviews: 900,
  reviews_per_day: null, social_growth_pct: {}, views_per_day: null, creator_mentions: null, mentioned_by: [], supplier_cost: 18, referral_fee: 9,
  fulfilment_fee: 7.5, unit_margin: 25.5, monthly_upside: 51000, sales_speed: 80, virality: null, returns: 90, score: 65, parts_used: 1, breakdown: [],
  stage: "Steady", stage_reason: "sales and chart place about flat", ...over,
});
const upside: Upside = {
  industries: [], candidates: 3, checks: { checked: 0, rose: 0, held: 0, fell: 0, gone: 0, top_rose_pct: null, bottom_rose_pct: null, enough: false },
  items: [
    item({}),
    item({ asin: "walmart:42", marketplace: "walmart", title: "Walmart Air Fryer", url: "https://www.walmart.com/ip/42", bought_past_month: null, monthly_upside: null }),
    item({ asin: "B000000009", title: "Dog Bed", phrase: "dog bed" }),  // an industry idea: not one of the chosen categories
  ],
};
const categories = { limit: 10, categories: [{ id: "c1", phrase: "air fryer", first_searched_on: "2026-11-20" }, { id: "c2", phrase: "rice cooker", first_searched_on: null }] };

afterEach(() => vi.clearAllMocks());

describe("MarketDiscovery", () => {
  it("lists the chosen categories with their status and shows only what sells under them", async () => {
    vi.mocked(getDiscoveryCategories).mockResolvedValue(categories);
    vi.mocked(getUpside).mockResolvedValue(upside);
    render(<MarketDiscovery token="t" role="client_admin" />);
    expect(await screen.findByText("Air Fryer 5L")).toBeTruthy();
    expect(screen.getByText("Walmart Air Fryer")).toBeTruthy();
    expect(screen.queryByText("Dog Bed")).toBeNull();
    expect(categoryStatus(categories.categories[1])).toMatch(/waiting for the next collection/);
    expect(categoryStatus(categories.categories[0])).toBe("searched since 2026-11-20");
  });

  it("shows the brands running Meta ads for a selected category", async () => {
    const meta = { phrase: "air fryer", country: "US", captured_on: "2026-11-24", ads: 30, reported_total: null, advertisers: 9, new_advertisers: 2, top: [] };
    vi.mocked(getDiscoveryCategories).mockResolvedValue({ ...categories, categories: [{ ...categories.categories[0], meta_ads: meta }, categories.categories[1]] });
    vi.mocked(getUpside).mockResolvedValue(upside);
    render(<MarketDiscovery token="t" role="client_admin" />);
    await screen.findByText("Air Fryer 5L");
    expect(screen.queryByText(/brands advertising “air fryer”/)).toBeNull();  // only for a selected category
    fireEvent.click(screen.getByRole("button", { name: /^air fryer/ }));
    expect(await screen.findByText(/Meta ads: 9 brands advertising “air fryer” on Facebook and Instagram, 2 new this week/)).toBeTruthy();
  });

  it("filters by marketplace", async () => {
    vi.mocked(getDiscoveryCategories).mockResolvedValue(categories);
    vi.mocked(getUpside).mockResolvedValue(upside);
    render(<MarketDiscovery token="t" role="client_admin" />);
    await screen.findByText("Air Fryer 5L");
    fireEvent.click(screen.getByRole("button", { name: "Walmart" }));
    expect(screen.queryByText("Air Fryer 5L")).toBeNull();
    expect(screen.getByText("Walmart Air Fryer")).toBeTruthy();
  });

  it("adds and removes a category, and shows the reason when one is refused", async () => {
    vi.mocked(getDiscoveryCategories).mockResolvedValue({ limit: 10, categories: [] });
    vi.mocked(getUpside).mockResolvedValue(upside);
    vi.mocked(addDiscoveryCategory).mockRejectedValueOnce(new ApiError(409, "“dog bed” is already searched for you"));
    render(<MarketDiscovery token="t" role="client_manager" />);
    const input = await screen.findByLabelText("Product category");
    fireEvent.change(input, { target: { value: "dog bed" } });
    fireEvent.click(screen.getByRole("button", { name: /Add category/ }));
    expect(await screen.findByText("“dog bed” is already searched for you")).toBeTruthy();

    vi.mocked(addDiscoveryCategory).mockResolvedValueOnce({ id: "c3", phrase: "air fryer", first_searched_on: null });
    vi.mocked(getDiscoveryCategories).mockResolvedValue({ limit: 10, categories: [{ id: "c3", phrase: "air fryer", first_searched_on: null }] });
    fireEvent.change(input, { target: { value: "Air Fryer" } });
    fireEvent.click(screen.getByRole("button", { name: /Add category/ }));
    await waitFor(() => expect(addDiscoveryCategory).toHaveBeenCalledWith("t", "Air Fryer"));
    fireEvent.click(await screen.findByRole("button", { name: "Remove air fryer" }));
    await waitFor(() => expect(removeDiscoveryCategory).toHaveBeenCalledWith("t", "c3"));
  });

  it("lets a viewer look but not change the categories", async () => {
    vi.mocked(getDiscoveryCategories).mockResolvedValue(categories);
    vi.mocked(getUpside).mockResolvedValue(upside);
    render(<MarketDiscovery token="t" role="viewer" />);
    await screen.findByText("Air Fryer 5L");
    expect(screen.queryByLabelText("Product category")).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove air fryer" })).toBeNull();
  });
});

describe("marketplacesOf", () => {
  it("lists each marketplace once, Amazon first", () => {
    expect(marketplacesOf([item({ marketplace: "walmart" }), item({}), item({ marketplace: "etsy" }), item({ marketplace: undefined })])).toEqual(["amazon", "etsy", "walmart"]);
  });
});
