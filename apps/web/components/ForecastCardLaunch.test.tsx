import type React from "react";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ProductForecast } from "@/lib/api";

// jsdom has no layout, so recharts would warn about a zero-size chart. The chart's own drawing is not what is tested here.
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ComposedChart: ({ data }: { data: unknown[] }) => <div data-testid="forecast-chart" data-points={data.length} />,
  Area: () => null,
  Line: () => null,
  Tooltip: () => null,
  XAxis: () => null,
  YAxis: () => null,
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getProductForecast: vi.fn() };
});

import { getProductForecast } from "@/lib/api";
import { ForecastCard } from "@/components/ForecastCard";

const get = vi.mocked(getProductForecast);

const noSales: ProductForecast = {
  product_id: "p1", state: "insufficient", weeks_of_history: 0, min_weeks: 12, weeks_needed: 12, age_days: null, data_through: null,
  method: null, baseline_weekly: null, forecast: [], history: [], accuracy: null, quality: null, trend_adjustment: null, restock: null,
  typed_weekly_rate: null, stockouts: [], early: null, lookalikes: [], stockout_suggestions: [],
};

const launch: NonNullable<ProductForecast["launch"]> = {
  method: "launch look-alikes", basis: "launch", launch_date: "2099-01-05",
  forecast: [
    { week_start: "2099-01-05", week_of_launch: 1, units: 40, low: 20, high: 80 },
    { week_start: "2099-01-12", week_of_launch: 2, units: 45, low: 22, high: 90 },
  ],
  total: { units: 85, low: 42, high: 170, weeks: 2 },
  analogs: [
    { product_id: "a1", name: "Kurta A", similarity: 0.9, launch_date: "2026-03-02", launch_source: "given" },
    { product_id: "a2", name: "Kurta B", similarity: 0.8, launch_date: "2026-05-11", launch_source: "first_sale" },
  ],
};

function show(data: Partial<ProductForecast>) {
  get.mockResolvedValue({ ...noSales, ...data });
  return render(<ForecastCard token="t" productId="p1" role="client_admin" />);
}

afterEach(() => vi.clearAllMocks());

describe("the launch forecast for a product with no sales of its own yet", () => {
  it("says what similar launches sold in the same weeks, from which products, and that it is rough", async () => {
    show({ launch });
    expect(await screen.findByText("Launch forecast")).toBeTruthy();
    expect(screen.getByText("Rough: from similar launches")).toBeTruthy();
    expect(screen.getByText(/Launches Jan 5\. In weeks 1 to 2 after their own launch/).textContent).toContain("about 85 in all, between 42 and 170");
    expect(screen.getByRole("link", { name: "Kurta A" }).getAttribute("href")).toBe("/products/a1");
    expect(screen.getByText(/launched Mar 2/)).toBeTruthy();
    expect(screen.getByText(/first sold May 11/)).toBeTruthy();
    expect(screen.getByText(/It does not change your restock quantity/)).toBeTruthy();
    expect(screen.getByTestId("forecast-chart").getAttribute("data-points")).toBe("2");
    expect(screen.queryByText(/Give it a launch date/)).toBeNull();
  });

  it("tells the client how to get one when there is neither a launch forecast nor an early read", async () => {
    show({ launch: null });
    expect(await screen.findByText(/Give it a launch date, and your past products theirs/)).toBeTruthy();
    expect(screen.queryByText("Launch forecast")).toBeNull();
  });
});
