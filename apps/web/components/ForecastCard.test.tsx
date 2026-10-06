import type React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  return { ...actual, getProductForecast: vi.fn(), addStockout: vi.fn(), deleteStockout: vi.fn(), dismissStockoutSuggestion: vi.fn() };
});

import { ApiError, addStockout, deleteStockout, getProductForecast } from "@/lib/api";
import { ForecastCard, accuracySentence } from "@/components/ForecastCard";

const get = vi.mocked(getProductForecast);
const add = vi.mocked(addStockout);
const del = vi.mocked(deleteStockout);

const base: ProductForecast = {
  product_id: "p1", state: "ready", weeks_of_history: 30, min_weeks: 12, weeks_needed: null, age_days: 3, data_through: "2026-10-04",
  method: "holt", baseline_weekly: 80,
  forecast: [{ week_start: "2026-10-05", units: 84, low: 60, high: 110 }, { week_start: "2026-10-12", units: 86, low: 61, high: 114 }],
  history: [{ week_start: "2026-09-21", units: 78, clean: 78 }, { week_start: "2026-09-28", units: 82, clean: 82 }],
  accuracy: { wmape: 0.12, mape: 0.14, bias_pct: 5, naive_wmape: 0.2, improvement_pct: 40, test_weeks: 8, forecasts_checked: 8 },
  quality: { stockout_weeks_adjusted: 2, promo_weeks_adjusted: 1, promo_uplift_pct: 35, returned_units: 12 },
  trend_adjustment: { multiplier: 1.2, trend_name: "Whey protein isolate", trend_driven: true },
  restock: { rate_source: "sales", weekly_rate: 96, recommended_qty: 500, risk_level: "WARNING" },
  typed_weekly_rate: 50, stockouts: [], early: null, lookalikes: [], stockout_suggestions: [],
};

function show(data: Partial<ProductForecast>, role = "client_admin") {
  get.mockResolvedValue({ ...base, ...data });
  return render(<ForecastCard token="t" productId="p1" role={role} />);
}

afterEach(() => vi.clearAllMocks());

describe("accuracySentence", () => {
  it("says how far off it was, and which way it leans only when that is noticeable", () => {
    expect(accuracySentence(base.accuracy!)).toBe("On the last 8 weeks, which it had not seen, it was typically off by 12%. It tends to forecast too high by about 5%.");
    expect(accuracySentence({ ...base.accuracy!, bias_pct: 1 })).not.toMatch(/tends to/);
    expect(accuracySentence({ ...base.accuracy!, bias_pct: -8 })).toMatch(/too low by about 8%/);
  });

  it("does not invent a figure when nothing could be measured", () => {
    expect(accuracySentence({ ...base.accuracy!, wmape: null })).toMatch(/Too little has sold/);
  });
});

describe("ForecastCard", () => {
  it("shows the weekly expectation with its range, the method, and the trend push", async () => {
    show({});
    expect((await screen.findByText(/We expect about/)).textContent).toContain("84 a week");
    expect(screen.getByText(/range 60 to 110/)).toBeTruthy();
    expect(screen.getByText("Method: holt")).toBeTruthy();
    expect(screen.getByText("×1.20")).toBeTruthy();
    expect(screen.getByText("Whey protein isolate")).toBeTruthy();
    expect(screen.getAllByText("96 / wk").length).toBe(2); // 80 x 1.2 with the trend, and the same number the restock uses
    expect(screen.getByText("from your sales")).toBeTruthy();
    expect(screen.getByTestId("forecast-chart").getAttribute("data-points")).toBe("4"); // 2 weeks of history + 2 ahead
  });

  it("reports how it did against a plain average and what was cleaned out of the history", async () => {
    show({});
    expect(await screen.findByText("40% better than a plain average")).toBeTruthy();
    expect(screen.getByText(/A plain average of the last 4 weeks was off by 20%/)).toBeTruthy();
    expect(screen.getByText(/2 weeks out of stock were put back/)).toBeTruthy();
    expect(screen.getByText(/a promotion week sold about 35% more than normal/)).toBeTruthy();
    expect(screen.getByText(/12 returned units taken off the demand/)).toBeTruthy();
  });

  it("words a single stockout week, promotion week and returned unit in the singular", async () => {
    show({ quality: { stockout_weeks_adjusted: 1, promo_weeks_adjusted: 1, promo_uplift_pct: null, returned_units: 1 } });
    expect(await screen.findByText(/1 week out of stock was put back/)).toBeTruthy();
    expect(screen.getByText(/1 promotion week was set apart from the normal rate\./)).toBeTruthy();
    expect(screen.getByText(/1 returned unit taken off the demand/)).toBeTruthy();
  });

  it("says plainly when no trend is moving the number and when the rate is the one the client typed", async () => {
    show({ trend_adjustment: { multiplier: 1, trend_name: null, trend_driven: false }, restock: { rate_source: "typed", weekly_rate: 50, recommended_qty: 200, risk_level: "OK" } });
    expect(await screen.findByText("none")).toBeTruthy();
    expect(screen.getByText("no trend is moving it")).toBeTruthy();
    expect(screen.getByText(/the rate you entered \(50\)/)).toBeTruthy();
  });

  it("does not claim a win over the plain average when there was none", async () => {
    show({ accuracy: { ...base.accuracy!, improvement_pct: 0 } });
    expect(await screen.findByText("As good as a plain average")).toBeTruthy();
  });

  it("shows progress, not a forecast, when there are too few weeks", async () => {
    show({ state: "insufficient", weeks_of_history: 5, weeks_needed: 7, forecast: [], history: [], baseline_weekly: null, accuracy: null });
    expect((await screen.findByText(/5 of 12 weeks/)).textContent).toContain("7 more weeks");
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("5");
    expect(screen.queryByText(/We expect about/)).toBeNull();
    expect(screen.getByRole("link", { name: /Upload your sales history/ }).getAttribute("href")).toBe("/sales");
  });

  it("refuses to forecast from sales that stopped long ago", async () => {
    show({ state: "stale", age_days: 120, data_through: "2026-06-07", forecast: [], baseline_weekly: null });
    expect(await screen.findByText(/120 days ago/)).toBeTruthy();
    expect(screen.queryByText(/We expect about/)).toBeNull();
  });

  it("shows the reason when the forecast cannot be loaded", async () => {
    get.mockRejectedValue(new ApiError(404, "Product not found"));
    render(<ForecastCard token="t" productId="p1" role="client_admin" />);
    expect(await screen.findByText("Product not found")).toBeTruthy();
  });
});

describe("out-of-stock periods", () => {
  it("lists them, and lets an editor add one and then reloads the forecast", async () => {
    show({ stockouts: [{ id: "s1", start_date: "2026-08-03", end_date: "2026-08-10", note: "supplier delay" }] });
    expect(await screen.findByText(/supplier delay/)).toBeTruthy();
    add.mockResolvedValue({ id: "s2", start_date: "2026-09-01", end_date: null, note: null });
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-09-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Add period" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("t", "p1", { start_date: "2026-09-01", end_date: null, note: null }));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it("removes a period", async () => {
    show({ stockouts: [{ id: "s1", start_date: "2026-08-03", end_date: null, note: null }] });
    del.mockResolvedValue(undefined);
    expect(await screen.findByText(/still out of stock/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove this period" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("t", "p1", "s1"));
  });

  it("gives a viewer the list but no way to change it", async () => {
    show({ stockouts: [{ id: "s1", start_date: "2026-08-03", end_date: "2026-08-10", note: null }] }, "viewer");
    expect(await screen.findByText(/Aug 3 to Aug 10/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add period" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove this period" })).toBeNull();
  });

  it("shows why a period was refused", async () => {
    show({});
    add.mockRejectedValue(new ApiError(422, "The end date is before the start date."));
    fireEvent.change(await screen.findByLabelText("From"), { target: { value: "2026-09-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Add period" }));
    expect(await screen.findByText("The end date is before the start date.")).toBeTruthy();
  });
});
