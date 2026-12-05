import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveData, LiveListing } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getProductLiveData: vi.fn() };
});

import { getProductLiveData } from "@/lib/api";
import { byMarketplace, LiveMarketplaceCard, POLL_MS } from "@/components/LiveMarketplaceCard";

const get = vi.mocked(getProductLiveData);

const row = (over: Partial<LiveListing>): LiveListing => ({
  marketplace: "amazon", rank: 1, title: "Orthopedic Dog Bed", brand: null, price: 39.99, mrp: null, currency: "USD", rating: 4.5,
  rating_count: 812, in_stock: true, url: "https://www.amazon.com/dp/B0ABC12345", image_url: null, ...over,
});

const data = (over: Partial<LiveData>): LiveData => ({
  phrase: "dog bed", market: "US", status: "ready", captured_on: "2026-12-04", job_status: "done", job_error: null, listings: [], ...over,
});

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("byMarketplace", () => {
  it("keeps each marketplace's first five, in the order sent", () => {
    const rows = [...Array.from({ length: 7 }, (_, i) => row({ rank: i + 1 })), row({ marketplace: "walmart", rank: 1 })];
    expect(byMarketplace(rows).map(([m, r]) => [m, r.length])).toEqual([["amazon", 5], ["walmart", 1]]);
  });
});

describe("LiveMarketplaceCard", () => {
  it("polls while collecting, then shows the results", async () => {
    get.mockResolvedValueOnce(data({ status: "collecting", job_status: "sent" }))
      .mockResolvedValueOnce(data({ listings: [row({}), row({ marketplace: "walmart", rank: 2, title: "Calming Dog Bed", price: 23.99 })] }));
    render(<LiveMarketplaceCard token="t" productId="p1" />);
    expect(await screen.findByText(/Collecting live marketplace data/)).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
    expect(await screen.findByText("Calming Dog Bed")).toBeTruthy();
    expect(screen.getByText("Walmart")).toBeTruthy();
    expect(screen.getByText("$23.99")).toBeTruthy();
    expect(screen.queryByText(/Collecting/)).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    });
    expect(get).toHaveBeenCalledTimes(2); // stops polling once ready
  });

  it("shows rupees on an India product and says when the live read failed", async () => {
    get.mockResolvedValueOnce(data({ market: "IN", status: "failed", listings: [] }));
    const { unmount } = render(<LiveMarketplaceCard token="t" productId="p1" />);
    expect(await screen.findByText(/did not work this time/)).toBeTruthy();
    unmount();
    get.mockResolvedValueOnce(data({ market: "IN", listings: [row({ marketplace: "flipkart", price: 1299, currency: "INR" })] }));
    render(<LiveMarketplaceCard token="t" productId="p2" />);
    expect((await screen.findByText(/1,299/)).textContent).toMatch(/₹/);
  });

  it("shows nothing when there is no live read and no stored result", async () => {
    get.mockResolvedValueOnce(data({ status: "none", job_status: null }));
    const { container } = render(<LiveMarketplaceCard token="t" productId="p1" />);
    await act(async () => {
      await vi.runOnlyPendingTimersAsync();
    });
    expect(container.textContent).toBe("");
  });
});
