import type React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PricePosition } from "@/lib/api";

// jsdom has no layout, so recharts would warn about a zero-size chart. The chart's own drawing is not what is tested here.
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  AreaChart: ({ data }: { data: unknown[] }) => <div data-testid="history-chart" data-points={data.length} />,
  Area: () => null,
  Tooltip: () => null,
  XAxis: () => null,
  YAxis: () => null,
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getPricePosition: vi.fn(), startPriceTracking: vi.fn(), stopPriceTracking: vi.fn() };
});

import { ApiError, getPricePosition, startPriceTracking, stopPriceTracking } from "@/lib/api";
import { PricePositionCard } from "@/components/PricePositionCard";

const get = vi.mocked(getPricePosition);
const start = vi.mocked(startPriceTracking);
const stop = vi.mocked(stopPriceTracking);

const base: PricePosition = {
  state: "not_tracked", country: "US", currency: "USD", keyword: "kashmir willow cricket bat", message: null,
  tracked: false, tracked_count: 2, tracked_limit: 60, checked_at: null, market: null, own: null, own_note: null,
  closest_matches: [], cheapest_offers: [], history: [], change_30d: null, change_90d: null,
};

const band = { currency: "USD", offers_total: 55, offers_used: 40, excluded_outliers: 3, sellers: 23, min: 28.35, p25: 45.71, median: 59.99, p75: 70.9, max: 149.99, cheapest_seller: "shop.kibisports.com", confidence: "high" as const };

const ready: PricePosition = {
  ...base, state: "ready", tracked: true, checked_at: new Date().toISOString(), market: band,
  own: { price: 65.39, index: 1.09, cheaper_than_pct: 40, position: "typical", gap_to_cheapest: 37.04 },
  closest_matches: [
    { title: "Premium Kashmir Willow Cricket Bat", price: 65.39, currency: "USD", seller: "A2 Cricket", url: "https://example.com/a2", match: 1 },
    { title: "Sneaky Offer", price: 31.99, currency: "USD", seller: "Evil Shop", url: "javascript:alert(1)", match: 0.6 },
  ],
  cheapest_offers: [{ title: "DSC BLU 11 Kashmir Willow Cricket Bat", price: 28.35, currency: "USD", seller: "shop.kibisports.com", url: "https://example.com/dsc" }],
  history: [{ at: "2026-09-01T00:00:00Z", median: 55, offers_used: 38 }, { at: "2026-09-08T00:00:00Z", median: 59.99, offers_used: 40 }],
  change_30d: { pct: 9.1, since: "2026-09-01" },
};

function show(data: PricePosition, role = "client_admin") {
  get.mockResolvedValue(data);
  return render(<PricePositionCard token="tok" productId="p-1" role={role} />);
}

beforeEach(() => {
  get.mockReset();
  start.mockReset();
  stop.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("not followed yet", () => {
  it("offers an editor the button, and clicking it starts following and shows the waiting state", async () => {
    start.mockResolvedValue({ ...base, state: "waiting", tracked: true, message: null });
    show(base);
    const button = await screen.findByRole("button", { name: /Follow market prices/ });
    expect(screen.getByText(/2 of 60 products followed/)).toBeTruthy();
    await userEvent.click(button);
    expect(start).toHaveBeenCalledWith("tok", "p-1");
    expect(await screen.findByText(/Reading the market/)).toBeTruthy();
  });

  it("does not offer a viewer the button", async () => {
    show(base, "client_viewer");
    expect(await screen.findByText(/Ask an admin or manager/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Follow market prices/ })).toBeNull();
  });

  it("shows the API's reason when following is refused (for example the product limit)", async () => {
    start.mockRejectedValue(new ApiError(409, "You can follow prices for up to 60 products."));
    show(base);
    await userEvent.click(await screen.findByRole("button", { name: /Follow market prices/ }));
    expect(await screen.findByText("You can follow prices for up to 60 products.")).toBeTruthy();
  });
});

describe("a finished reading", () => {
  it("states where the price sits, with the evidence behind it", async () => {
    show(ready);
    expect(await screen.findByText("Typical range")).toBeTruthy(); // the position badge
    expect(screen.getByText("High confidence")).toBeTruthy();
    expect(screen.getByText(/inside the typical range/)).toBeTruthy();
    expect(screen.getByText(/Based on 40 similar offers from 23 sellers/)).toBeTruthy();
    expect(screen.getByText(/3 extreme prices left out/)).toBeTruthy();
    expect(screen.getByText("1.09× the median")).toBeTruthy();
    expect(screen.getByText("+9.1% / n/a")).toBeTruthy(); // 30-day change, no 90-day history yet
    expect(screen.getAllByText("$65.39").length).toBeGreaterThan(0);
    expect(screen.getByText("100% match")).toBeTruthy();
  });

  it("lists the closest matches and the cheapest offers", async () => {
    show(ready);
    expect(await screen.findByText("Closest matches to your product")).toBeTruthy();
    expect(screen.getByText("Cheapest offers")).toBeTruthy();
    expect(screen.getByText("DSC BLU 11 Kashmir Willow Cricket Bat")).toBeTruthy();
  });

  it("only links to https offers and never to a javascript: address", async () => {
    show(ready);
    await screen.findByText("Sneaky Offer");
    const hrefs = screen.getAllByLabelText("Open the offer").map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["https://example.com/a2", "https://example.com/dsc"]); // the javascript: row has no link
    expect(screen.getAllByLabelText("Open the offer").every((a) => a.getAttribute("rel")?.includes("noopener"))).toBe(true);
  });

  it("says so when the prices are in a different currency, and shows no comparison", async () => {
    show({ ...ready, own: null, own_note: "currency_mismatch", currency: "GBP" });
    expect(await screen.findByText(/Prices are never converted/)).toBeTruthy();
    expect(screen.queryByText("Typical range")).toBeNull();
  });

  it("asks for a price when the product has none", async () => {
    show({ ...ready, own: null, own_note: "no_price" });
    expect(await screen.findByText(/Add a price to this product/)).toBeTruthy();
  });

  it("marks a price under the typical range as the low end and over it as the high end", async () => {
    const { unmount } = show({ ...ready, own: { ...ready.own!, position: "low" } });
    expect(await screen.findByText("Low end of the market")).toBeTruthy();
    expect(screen.getByText(/below the typical range/)).toBeTruthy();
    unmount();
    show({ ...ready, own: { ...ready.own!, position: "high" } });
    expect(await screen.findByText("High end of the market")).toBeTruthy();
  });

  it("draws the history chart from two readings on, and says it is still building with one", async () => {
    const { unmount } = show(ready);
    expect((await screen.findByTestId("history-chart")).getAttribute("data-points")).toBe("2");
    unmount();
    show({ ...ready, history: [ready.history[0]], change_30d: null });
    expect(await screen.findByText(/Not enough history yet/)).toBeTruthy();
    expect(screen.queryByTestId("history-chart")).toBeNull();
  });
});

describe("the other states", () => {
  it("explains a market that is not available yet", async () => {
    show({ ...base, state: "unavailable", message: "Price comparison isn't available for FR yet." });
    expect(await screen.findByText(/isn't available for FR yet/)).toBeTruthy();
  });

  it("reports too few offers instead of a made-up comparison", async () => {
    show({ ...base, state: "insufficient", tracked: true, message: "Only 2 priced offers found for this product, not enough to compare." });
    expect(await screen.findByText(/Only 2 priced offers found/)).toBeTruthy();
    expect(screen.queryByText(/Based on/)).toBeNull();
  });

  it("shows a failed search with the reason and says it is retried", async () => {
    show({ ...base, state: "failed", tracked: true, message: "40501: Invalid Field." });
    expect(await screen.findByText(/40501: Invalid Field\. It is retried automatically/)).toBeTruthy();
  });

  it("shows an error when the comparison cannot be loaded", async () => {
    get.mockRejectedValue(new ApiError(500, "Internal error"));
    render(<PricePositionCard token="tok" productId="p-1" role="client_admin" />);
    expect(await screen.findByText("Internal error")).toBeTruthy();
  });
});

describe("while waiting and when stopping", () => {
  it("checks again every 8 seconds until the reading arrives", async () => {
    vi.useFakeTimers();
    get.mockResolvedValueOnce({ ...base, state: "waiting", tracked: true }).mockResolvedValue(ready);
    render(<PricePositionCard token="tok" productId="p-1" role="client_admin" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText(/Reading the market/)).toBeTruthy();
    expect(get).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
    });
    expect(get).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Typical range")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(get).toHaveBeenCalledTimes(2); // the reading is in: no more polling
  });

  it("lets an editor stop following, then shows the not-followed state again", async () => {
    stop.mockResolvedValue(undefined);
    show(ready);
    const stopButton = await screen.findByRole("button", { name: /Stop following/ });
    get.mockResolvedValue(base);
    fireEvent.click(stopButton);
    await waitFor(() => expect(stop).toHaveBeenCalledWith("tok", "p-1"));
    expect(await screen.findByRole("button", { name: /Follow market prices/ })).toBeTruthy();
  });

  it("does not offer a viewer the stop button", async () => {
    show(ready, "client_viewer");
    await screen.findByText("Typical range");
    expect(screen.queryByRole("button", { name: /Stop following/ })).toBeNull();
  });
});
