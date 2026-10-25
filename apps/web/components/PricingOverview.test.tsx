import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PriceEvent, PricingOverview as Overview, PricingRow } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getPricingOverview: vi.fn(), listPriceEvents: vi.fn(), acknowledgePriceEvent: vi.fn(), downloadPricingCsv: vi.fn(), startPriceTracking: vi.fn() };
});

import { ApiError, acknowledgePriceEvent, downloadPricingCsv, getPricingOverview, listPriceEvents, startPriceTracking } from "@/lib/api";
import { PricingOverview, cheaperThan } from "@/components/PricingOverview";

const overview = vi.mocked(getPricingOverview);
const events = vi.mocked(listPriceEvents);
const ack = vi.mocked(acknowledgePriceEvent);
const csv = vi.mocked(downloadPricingCsv);
const follow = vi.mocked(startPriceTracking);

const row = (over: Partial<PricingRow> = {}): PricingRow => ({
  product_id: "p1", name: "Premium Cricket Bat", sku: "SKU-1", keyword: "cricket bat", own_price: 100, currency: "USD", state: "ready", message: null,
  checked_at: new Date().toISOString(), low: 50, p25: 80, median: 120, p75: 160, high: 300, index: 0.833, position: "typical", cheaper_than_pct: 63,
  own_note: null, confidence: "high", offers_used: 40, sellers: 15, cheapest_seller: "Bolt Cricket", cheapest_price: 50, change_30d_pct: -4.5, new_events: 0, ...over,
});
const data = (over: Partial<Overview> = {}): Overview => ({
  available: true, country: "US", currency: "USD", message: null, tracked: 1, tracked_limit: 60, not_followed: 0, rows: [row()], ...over,
});
const event = (over: Partial<PriceEvent> = {}): PriceEvent => ({
  id: "e1", product_id: "p1", product_name: "Premium Cricket Bat", kind: "undercut", headline: "Bolt Cricket lists a similar product at $88.00, 12% below your $100.00.",
  details: {}, created_at: new Date().toISOString(), acknowledged: false, ...over,
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("PricingOverview", () => {
  it("shows each followed product against the market: your price, where you sit, the typical price and range, the 30-day move, the cheapest offer and what it rests on", async () => {
    overview.mockResolvedValue(data());
    events.mockResolvedValue([]);
    render(<PricingOverview token="t" role="client_admin" />);
    expect(await screen.findByRole("link", { name: "Premium Cricket Bat" })).toBeTruthy();
    expect(screen.getByText("SKU-1")).toBeTruthy();
    expect(screen.getByText("$100.00")).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("Within the typical range")).toBeTruthy(); // the filter menu offers the same words
    expect(screen.getByText("cheaper than 63% of the offers")).toBeTruthy();
    expect(screen.getByText("$120.00")).toBeTruthy();
    expect(screen.getByText("$80.00 to $160.00")).toBeTruthy();
    expect(screen.getByText("-4.5%")).toBeTruthy();
    expect(screen.getByText("Bolt Cricket")).toBeTruthy();
    expect(screen.getByText(/40 offers from 15 sellers/)).toBeTruthy();
    expect(screen.getByText("high confidence")).toBeTruthy();
    expect(screen.getByText(/never changes a price/)).toBeTruthy();
    expect(screen.queryByText("What changed")).toBeNull();
  });

  it("writes the two ends of the scale in words instead of 0% and 100%", async () => {
    expect(cheaperThan(0)).toBe("dearer than every offer");
    expect(cheaperThan(100)).toBe("cheaper than every offer");
    expect(cheaperThan(1)).toBe("cheaper than 1% of the offers");
    overview.mockResolvedValue(data({ tracked: 2, rows: [row({ product_id: "a", name: "Dearest", cheaper_than_pct: 0 }), row({ product_id: "b", name: "Cheapest", cheaper_than_pct: 100 })] }));
    events.mockResolvedValue([]);
    render(<PricingOverview token="t" role="client_admin" />);
    expect(await screen.findByText("dearer than every offer")).toBeTruthy();
    expect(screen.getByText("cheaper than every offer")).toBeTruthy();
  });

  it("says why a row has no comparison instead of showing empty cells", async () => {
    overview.mockResolvedValue(
      data({
        tracked: 4,
        rows: [
          row({ product_id: "w", name: "Waiting Bat", state: "waiting", message: "Reading the market. This takes about a minute.", position: null }),
          row({ product_id: "f", name: "Failed Bat", state: "failed", message: "DataForSEO said no", position: null }),
          row({ product_id: "i", name: "Thin Bat", state: "insufficient", message: "Only 2 priced offers found, not enough to compare.", position: null }),
          row({ product_id: "n", name: "No Price Bat", own_price: null, own_note: "no_price", position: null, index: null, cheaper_than_pct: null }),
        ],
      }),
    );
    events.mockResolvedValue([]);
    render(<PricingOverview token="t" role="client_admin" />);
    expect(await screen.findByText("Reading the market. This takes about a minute.")).toBeTruthy();
    expect(screen.getByText("DataForSEO said no")).toBeTruthy();
    expect(screen.getByText("Only 2 priced offers found, not enough to compare.")).toBeTruthy();
    expect(screen.getByText("Add a price")).toBeTruthy();
  });

  it("flags products with changes you have not seen and lists what changed, which an editor can acknowledge", async () => {
    overview.mockResolvedValue(data({ rows: [row({ new_events: 2 })] }));
    events.mockResolvedValueOnce([event()]);
    events.mockResolvedValueOnce([]);
    ack.mockResolvedValue(undefined);
    render(<PricingOverview token="t" role="client_manager" />);
    expect(await screen.findByText("2 new")).toBeTruthy();
    const panel = screen.getByText("What changed").closest("div")!.parentElement!;
    expect(within(panel).getByText(/Bolt Cricket lists a similar product at \$88.00, 12% below your \$100.00./)).toBeTruthy();
    expect(within(panel).getByText(/Undercut ·/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Got it" }));
    await waitFor(() => expect(ack).toHaveBeenCalledWith("t", "e1"));
    await waitFor(() => expect(screen.queryByText("What changed")).toBeNull());
  });

  it("gives a viewer the changes but no button to acknowledge them", async () => {
    overview.mockResolvedValue(data());
    events.mockResolvedValue([event()]);
    render(<PricingOverview token="t" role="viewer" />);
    expect(await screen.findByText("What changed")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Got it" })).toBeNull();
  });

  it("asks the server for the chosen filter and order, and downloads the spreadsheet", async () => {
    overview.mockResolvedValue(data());
    events.mockResolvedValue([]);
    csv.mockResolvedValue(undefined);
    render(<PricingOverview token="t" role="client_admin" />);
    await screen.findByRole("link", { name: "Premium Cricket Bat" });
    expect(overview).toHaveBeenLastCalledWith("t", { position: undefined, sort: "gap" });
    fireEvent.change(screen.getByLabelText("Show"), { target: { value: "high" } });
    await waitFor(() => expect(overview).toHaveBeenLastCalledWith("t", { position: "high", sort: "gap" }));
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "change" } });
    await waitFor(() => expect(overview).toHaveBeenLastCalledWith("t", { position: "high", sort: "change" }));
    fireEvent.click(screen.getByRole("button", { name: /Download spreadsheet/ }));
    await waitFor(() => expect(csv).toHaveBeenCalledWith("t"));
  });

  it("says so when a filter matches nothing, when no product is followed yet and when the market is not available", async () => {
    events.mockResolvedValue([]);
    overview.mockResolvedValue(data({ rows: [] }));
    const { rerender } = render(<PricingOverview token="t" role="client_admin" />);
    expect(await screen.findByText(/No followed product is listed/)).toBeTruthy();
    const seven = Array.from({ length: 7 }, (_, i) => ({ product_id: `p${i}`, name: `Product ${i}` }));
    overview.mockResolvedValue(data({ tracked: 0, not_followed: 7, not_followed_products: seven, rows: [] }));
    rerender(<PricingOverview token="u" role="client_admin" />);
    expect(await screen.findByText("You are not following prices for any product yet.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Follow all 7 products" })).toBeTruthy();
    overview.mockResolvedValue(data({ available: false, message: "Price comparison isn't available for FR yet.", rows: [] }));
    rerender(<PricingOverview token="v" role="client_admin" />);
    expect(await screen.findByText("Price comparison isn't available for FR yet.")).toBeTruthy();
  });

  it("follows the products not followed yet, no more than the limit allows, and stops when the server refuses", async () => {
    events.mockResolvedValue([]);
    const five = Array.from({ length: 5 }, (_, i) => ({ product_id: `p${i}`, name: `Product ${i}` }));
    overview.mockResolvedValue(data({ tracked: 57, tracked_limit: 60, not_followed: 5, not_followed_products: five }));
    follow.mockResolvedValue(undefined as never);
    render(<PricingOverview token="t" role="client_admin" />);
    fireEvent.click(await screen.findByRole("button", { name: "Follow 3 products" })); // 60 - 57 places left
    expect(await screen.findByText(/Started following 3 products/)).toBeTruthy();
    expect(follow.mock.calls.map((c) => c[1])).toEqual(["p0", "p1", "p2"]);

    follow.mockReset();
    follow.mockResolvedValueOnce(undefined as never).mockRejectedValueOnce(new ApiError(409, "You follow the most products you can."));
    fireEvent.click(screen.getByRole("button", { name: "Follow 3 products" }));
    expect(await screen.findByText(/Started following 1 products\. 1 could not be added\. You follow the most products you can\./)).toBeTruthy();
    expect(follow).toHaveBeenCalledTimes(2);
  });

  it("does not offer to follow products to a viewer", async () => {
    events.mockResolvedValue([]);
    overview.mockResolvedValue(data({ tracked: 0, not_followed: 2, not_followed_products: [{ product_id: "p1", name: "A" }, { product_id: "p2", name: "B" }], rows: [] }));
    render(<PricingOverview token="t" role="viewer" />);
    expect(await screen.findByText("You are not following prices for any product yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Follow all/ })).toBeNull();
  });

  it("shows the server's error when the prices cannot be loaded", async () => {
    overview.mockRejectedValue(new ApiError(500, "boom"));
    events.mockResolvedValue([]);
    render(<PricingOverview token="t" role="client_admin" />);
    expect(await screen.findByText("boom")).toBeTruthy();
  });

  it("re-reads every 6 seconds while a product is waiting for its first market reading, and stops once none is", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const waiting = row({ product_id: "w", name: "Waiting Bat", state: "waiting", message: "Reading the market.", checked_at: null, position: null });
      overview.mockResolvedValueOnce(data({ rows: [waiting] })).mockResolvedValueOnce(data({ rows: [waiting] })).mockResolvedValue(data());
      events.mockResolvedValue([]);
      render(<PricingOverview token="t" role="client_admin" />);
      expect(await screen.findByText("Reading Google Shopping market prices")).toBeTruthy();
      expect(screen.getByText("In progress")).toBeTruthy();
      expect(overview).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(6000);
      expect(overview).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(6000);
      expect(overview).toHaveBeenCalledTimes(3); // this answer has no waiting row
      await waitFor(() => expect(screen.queryByText("Reading Google Shopping market prices")).toBeNull());
      await vi.advanceTimersByTimeAsync(30000);
      expect(overview).toHaveBeenCalledTimes(3); // nothing waiting: no more re-reads
    } finally {
      vi.useRealTimers();
    }
  });

  it("re-reads at once when Refresh now is pressed", async () => {
    overview.mockResolvedValue(data({ rows: [row({ state: "waiting", message: "Reading the market.", position: null })] }));
    events.mockResolvedValue([]);
    render(<PricingOverview token="t" role="client_admin" />);
    await screen.findByText("Reading Google Shopping market prices");
    const calls = overview.mock.calls.length;
    fireEvent.click(screen.getAllByRole("button", { name: /Refresh/ })[0]);
    await waitFor(() => expect(overview.mock.calls.length).toBe(calls + 1));
  });
});
