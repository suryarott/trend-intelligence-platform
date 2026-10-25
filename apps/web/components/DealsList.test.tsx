import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getDeals: vi.fn() };
});

import { getDeals, type Deal, type Deals, type OutsideDeal } from "@/lib/api";
import { belowYou, dealLine, DealsList, ordered, prices } from "@/components/DealsList";

const deal = (over: Partial<Deal> = {}): Deal => ({
  source: "google_shopping", kind: "marked_down", seller: "Best Buy", title: "Anker MagGo Charger", url: "https://google.com/x", price: 33.99, was_price: 40,
  deal_price: 33.99, pct: 15, label: null, currency: "USD", lasting: false, seen_on: "2026-10-14", ...over,
});

const outside = (over: Partial<OutsideDeal> = {}): OutsideDeal => ({
  ...deal({ source: "best_sellers", kind: "price_cut", seller: null, title: "Chart kettle", url: "https://www.amazon.com/dp/C1", price: 30, was_price: 40, deal_price: 30, pct: 25 }),
  asin: "C1", where: "Kitchen Best Sellers", demand: "Up 16 places to #4 on the Kitchen chart", rising: true, category: "Home & Kitchen", ...over,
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

describe("prices and order", () => {
  it("shows what a buyer pays and what it is down from", () => {
    expect(prices(deal())).toEqual({ now: 33.99, before: 40 });
    expect(prices(deal({ kind: "coupon", price: 36, deal_price: 27 }))).toEqual({ now: 27, before: 36 });
    expect(prices(deal({ kind: "save", price: 249.99, deal_price: 249.99 }))).toEqual({ now: 249.99, before: null }); // already in the price
    expect(prices(deal({ kind: "prime", deal_price: null }))).toEqual({ now: 33.99, before: null });
  });

  it("counts a deal below your price only in your currency", () => {
    expect(belowYou(deal(), 39.99, "USD")).toBe(true);
    expect(belowYou(deal(), 33.99, "USD")).toBe(false); // the same price is not below
    expect(belowYou(deal(), null, "USD")).toBe(false);
    expect(belowYou(deal({ currency: "GBP" }), 39.99, "USD")).toBe(false);
  });

  it("puts deals below your price first, cheapest first, then the rest deepest first", () => {
    const d = (price: number, pct: number) => deal({ price, deal_price: price, was_price: price + 10, pct, title: String(price) });
    const product = { product_id: "p", name: "P", own_price: 30, action: "", deals: [d(40, 50), d(25, 5), d(35, 60), d(20, 10)] };
    expect(ordered(product, "USD").map((x) => x.price)).toEqual([20, 25, 35, 40]);
  });
});

describe("DealsList", () => {
  it("shows each product as a table: deals below your price first and marked, the rest dimmed, with source, seller, prices and % off", async () => {
    const above = deal({ seller: "Zeera", title: "5-in-1 stand", url: "https://google.com/z", price: 59.99, was_price: 160, deal_price: 59.99, pct: 62.5 });
    vi.mocked(getDeals).mockResolvedValue(deals({ products: [{ ...deals().products[0], deals: [above, ...deals().products[0].deals] }] }));
    const { container } = render(<DealsList token="t" />);
    expect(await screen.findByText("MagSafe Charger")).toBeTruthy();
    expect(screen.getByText("Your price $39.99")).toBeTruthy();
    expect(screen.getByText("2 deals below your price")).toBeTruthy();
    expect(screen.getByText("New since the last check. Wait for the next check before reacting.")).toBeTruthy();
    expect(screen.getByText(/Checked: 3 followed products on Google Shopping, 5 on Amazon\./)).toBeTruthy();
    const rows = [...container.querySelectorAll("tr[data-below]")];
    expect(rows.map((r) => [r.getAttribute("data-below"), r.textContent?.includes("Desk charger") ? "A" : r.textContent?.includes("Anker") ? "B" : "Z"])).toEqual([
      ["true", "A"], ["true", "B"], ["false", "Z"]]); // cheapest below-you deal first; the one above their price last, dimmed
    expect(rows[2].className).toContain("opacity-60");
    expect(screen.getAllByText("Below you")).toHaveLength(2);
    expect(screen.getByText("$27.00")).toBeTruthy(); // the coupon price, with the listed price struck through
    expect(screen.getByText("$36.00").tagName).toBe("S");
    expect(rows.map((r) => r.querySelector("td:nth-child(4)")?.textContent)).toEqual(["-25%", "-15%", "-63%"]);
    expect(screen.getByTitle("$33.99, was $40.00 (15% off)")).toBeTruthy(); // the whole deal in the price cell's tooltip
    expect(screen.getByText("two checks in a row")).toBeTruthy(); // only the lasting Amazon coupon
    expect(screen.getByText("Amazon listing")).toBeTruthy();
    expect(screen.getByText("Best Buy")).toBeTruthy();
    expect(screen.getByText("Desk charger").closest("a")?.getAttribute("href")).toBe("https://www.amazon.com/dp/A1");
    expect(getDeals).toHaveBeenCalledWith("t");
  });

  it("shows each deal's product image, and a placeholder when there is none or it fails to load", async () => {
    const pictured = deal({ image_url: "https://m.media-amazon.com/images/I/61k.jpg", title: "Pictured charger" });
    vi.mocked(getDeals).mockResolvedValue(deals({ outside: [], products: [{ ...deals().products[0], deals: [pictured, deal({ image_url: null, title: "No photo" })] }] }));
    const { container } = render(<DealsList token="t" />);
    await screen.findByText("Pictured charger");
    const img = container.querySelector("img") as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("https://m.media-amazon.com/images/I/61k.jpg");
    expect(img.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(img.className).toContain("object-contain");
    expect(container.querySelectorAll('[role="img"]')).toHaveLength(1); // the placeholder for the deal without a photo (the photo itself is decorative: its title sits beside it)
    fireEvent.error(img);
    expect(container.querySelector("img")).toBeNull(); // a broken link becomes the placeholder too
    expect(container.querySelectorAll('[role="img"]')).toHaveLength(2);
  });

  it("lists deals outside the catalog as picture cards with their price, % off, demand, where they come from and only the rising ones marked", async () => {
    vi.mocked(getDeals).mockResolvedValue(deals({ outside: [outside({ image_url: "https://m.media-amazon.com/images/I/k.jpg" }), deals().outside[1]] }));
    const { container } = render(<DealsList token="t" />);
    expect(await screen.findByText("Deals driving demand outside your catalog")).toBeTruthy();
    expect(screen.getByText(/Checked: 2 market ideas, 1 chart\./)).toBeTruthy();
    const cards = [...container.querySelectorAll("[data-deal]")];
    expect(cards.map((c) => c.getAttribute("data-deal"))).toEqual(["C1", "I1"]); // in the API's order: rising first
    expect(cards[0].querySelector("img")?.getAttribute("src")).toBe("https://m.media-amazon.com/images/I/k.jpg");
    expect(cards[1].querySelector('[role="img"]')).toBeTruthy(); // no photo: the placeholder
    expect(cards.map((c) => c.textContent?.match(/-\d+%/)?.[0])).toEqual(["-25%", "-20%"]);
    expect(screen.getByText("Up 16 places to #4 on the Kitchen chart")).toBeTruthy();
    expect(screen.getByTitle("$30.00, down from $40.00 at the last check (25% off)")).toBeTruthy();
    expect(screen.getByText("Kitchen Best Sellers")).toBeTruthy();
    expect(screen.getByText("2,000+ bought last month")).toBeTruthy();
    expect(screen.getByTitle("$50.00 → $40.00 with “Save 20%” (20% off)")).toBeTruthy();
    expect(screen.getAllByText("rising")).toHaveLength(1);
    expect(screen.getByText("Air fryer").closest("a")?.getAttribute("href")).toBe("https://www.amazon.com/dp/I1");
    expect(screen.queryByRole("group", { name: "Category" })).toBeNull(); // one category: no chips
  });

  it("filters the outside cards by category chip, with counts, and puts deals with no category under Other", async () => {
    const pet = (asin: string) => outside({ asin, title: `Pet ${asin}`, url: `https://www.amazon.com/dp/${asin}`, category: "Pet Supplies" });
    vi.mocked(getDeals).mockResolvedValue(deals({ outside: [pet("P1"), outside(), pet("P2"), outside({ asin: "N1", title: "Orphan", category: null })] }));
    const { container } = render(<DealsList token="t" />);
    await screen.findByText("Deals driving demand outside your catalog");
    const ids = () => [...container.querySelectorAll("[data-deal]")].map((c) => c.getAttribute("data-deal"));
    const chips = [...screen.getByRole("group", { name: "Category" }).querySelectorAll("button")];
    expect(chips.map((b) => b.textContent)).toEqual(["All (4)", "Pet Supplies (2)", "Home & Kitchen (1)", "Other (1)"]); // first-ranked category first
    expect(chips[0].getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(chips[1]);
    expect(ids()).toEqual(["P1", "P2"]);
    expect(chips[1].getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByText("Other (1)"));
    expect(ids()).toEqual(["N1"]);
    fireEvent.click(screen.getByText("All (4)"));
    expect(ids()).toEqual(["P1", "C1", "P2", "N1"]);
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
