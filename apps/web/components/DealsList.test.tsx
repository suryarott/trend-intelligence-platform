import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getDeals: vi.fn() };
});

import { getDeals, type Deal, type Deals, type OutsideDeal } from "@/lib/api";
import { dealLine, DealsList } from "@/components/DealsList";

const deal = (over: Partial<Deal> = {}): Deal => ({
  source: "google_shopping", kind: "marked_down", seller: "Best Buy", title: "Anker MagGo Charger", url: "https://google.com/x", price: 33.99, was_price: 40,
  deal_price: 33.99, pct: 15, label: null, currency: "USD", lasting: false, seen_on: "2026-10-14", ...over,
});

const outside = (over: Partial<OutsideDeal> = {}): OutsideDeal => ({
  ...deal({ source: "best_sellers", kind: "price_cut", seller: null, title: "Chart kettle", url: "https://www.amazon.com/dp/C1", price: 30, was_price: 40, deal_price: 30, pct: 25 }),
  asin: "C1", where: "Kitchen Best Sellers", demand: "Up 16 places to #4 on the Kitchen chart", rising: true, ...over,
});

const deals = (over: Partial<Deals> = {}): Deals => ({
  currency: "USD", followed: 3, amazon_checked: 5, ideas_checked: 2, charts_checked: 1,
  outside: [outside(), outside({ source: "amazon", kind: "save", asin: "I1", title: "Air fryer", url: "https://www.amazon.com/dp/I1", price: 50, was_price: null, deal_price: 40,
    pct: 20, label: "Save 20%", where: "Amazon results for “air fryer”", demand: "2,000+ bought last month", rising: false })],
  products: [{ product_id: "p1", name: "MagSafe Charger", own_price: 39.99, action: "New since the last check. Wait for the next check before reacting.",
    deals: [deal({ source: "amazon", kind: "coupon", seller: null, title: "Desk charger", url: "https://www.amazon.com/dp/A1", price: 36, was_price: null, deal_price: 27,
      pct: 25, label: "You pay $27 with coupon", lasting: true }), deal()] }],
  ...over,
});

afterEach(() => vi.clearAllMocks());

describe("the deal line", () => {
  it("says what each kind of deal is", () => {
    expect(dealLine(deal())).toBe("$33.99, was $40.00 (15% off)");
    expect(dealLine(deal({ kind: "price_cut", price: 30, was_price: 40, pct: 25 }))).toBe("$30.00, down from $40.00 at the last check (25% off)");
    expect(dealLine(deal({ kind: "coupon", price: 36, deal_price: 27, pct: 25, label: "You pay $27 with coupon" }))).toBe("$36.00 → $27.00 with “You pay $27 with coupon” (25% off)");
    expect(dealLine(deal({ kind: "prime", deal_price: null, pct: null, label: "Exclusive Prime price" }))).toBe("$33.99 · “Exclusive Prime price”");
    expect(dealLine(deal({ currency: "GBP" }))).toBe("£33.99, was £40.00 (15% off)");
    expect(dealLine(deal({ currency: "AUD" }))).toBe("A$33.99, was A$40.00 (15% off)");
    expect(dealLine(deal({ kind: "save", price: 249.99, deal_price: 249.99, pct: 7, label: "Save 7%" }))).toBe("$249.99 · “Save 7%” (7% off)"); // already in the price
  });
});

describe("DealsList", () => {
  it("shows each product with its price, what to do, and every deal with its source, seller and link", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals());
    render(<DealsList token="t" />);
    expect(await screen.findByText("MagSafe Charger")).toBeTruthy();
    expect(screen.getByText("Your price $39.99")).toBeTruthy();
    expect(screen.getByText("New since the last check. Wait for the next check before reacting.")).toBeTruthy();
    expect(screen.getByText(/Checked: 3 followed products on Google Shopping, 5 on Amazon\./)).toBeTruthy();
    expect(screen.getAllByText("Amazon")).toHaveLength(2); // one deal on the product, one outside the catalog
    expect(screen.getByText("Google Shopping")).toBeTruthy();
    expect(screen.getByText("two checks in a row")).toBeTruthy(); // only the lasting Amazon coupon
    expect(screen.getByText("Amazon listing · seen 2026-10-14")).toBeTruthy();
    expect(screen.getByText("Best Buy · seen 2026-10-14")).toBeTruthy();
    expect(screen.getByText("$33.99, was $40.00 (15% off)")).toBeTruthy();
    expect(screen.getByText("Desk charger").closest("a")?.getAttribute("href")).toBe("https://www.amazon.com/dp/A1");
    expect(getDeals).toHaveBeenCalledWith("t");
  });

  it("lists deals outside the catalog with their demand, where they come from and only the rising ones marked", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals());
    render(<DealsList token="t" />);
    expect(await screen.findByText("Deals driving demand outside your catalog")).toBeTruthy();
    expect(screen.getByText(/Checked: 2 market ideas, 1 chart\./)).toBeTruthy();
    expect(screen.getByText("Up 16 places to #4 on the Kitchen chart")).toBeTruthy();
    expect(screen.getByText("$30.00, down from $40.00 at the last check (25% off)")).toBeTruthy();
    expect(screen.getByText("Kitchen Best Sellers")).toBeTruthy();
    expect(screen.getByText("2,000+ bought last month")).toBeTruthy();
    expect(screen.getByText("$50.00 → $40.00 with “Save 20%” (20% off)")).toBeTruthy();
    expect(screen.getAllByText("demand rising")).toHaveLength(1);
    expect(screen.getByText("Air fryer").closest("a")?.getAttribute("href")).toBe("https://www.amazon.com/dp/I1");
  });

  it("explains an empty outside list: nothing on a deal, or no ideas and industries yet", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals({ outside: [] }));
    const { unmount } = render(<DealsList token="t" />);
    expect(await screen.findByText(/No deals with demand behind them right now/)).toBeTruthy();
    unmount();
    vi.mocked(getDeals).mockResolvedValue(deals({ outside: [], ideas_checked: 0, charts_checked: 0 }));
    render(<DealsList token="t" />);
    expect(await screen.findByText(/add market ideas on Product Opportunities/)).toBeTruthy();
  });

  it("explains an empty list: nothing on a deal, or nothing followed yet", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals({ products: [] }));
    const { unmount } = render(<DealsList token="t" />);
    expect(await screen.findByText(/No competitor deals right now/)).toBeTruthy();
    unmount();
    vi.mocked(getDeals).mockResolvedValue(deals({ products: [], followed: 0, amazon_checked: 0 }));
    render(<DealsList token="t" />);
    expect(await screen.findByText(/follow your products on the Pricing screen/)).toBeTruthy();
  });

  it("says when its own price is unknown and when loading fails", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals({ products: [{ ...deals().products[0], own_price: null }] }));
    const { unmount } = render(<DealsList token="t" />);
    expect(await screen.findByText("No price of yours")).toBeTruthy();
    unmount();
    vi.mocked(getDeals).mockRejectedValue(new Error("boom"));
    render(<DealsList token="t" />);
    await waitFor(() => expect(screen.getByText("Could not load the deals.")).toBeTruthy());
  });
});
