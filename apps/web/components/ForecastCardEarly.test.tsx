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

import { ApiError, addStockout, dismissStockoutSuggestion, getProductForecast } from "@/lib/api";
import { ForecastCard } from "@/components/ForecastCard";

const get = vi.mocked(getProductForecast);
const add = vi.mocked(addStockout);
const dismiss = vi.mocked(dismissStockoutSuggestion);

const base: ProductForecast = {
  product_id: "p1", state: "ready", weeks_of_history: 30, min_weeks: 12, weeks_needed: null, age_days: 3, data_through: "2026-10-04",
  method: "holt", baseline_weekly: 80,
  forecast: [{ week_start: "2026-10-05", units: 84, low: 60, high: 110 }],
  history: [{ week_start: "2026-09-28", units: 82, clean: 82 }],
  accuracy: null, quality: null, trend_adjustment: null, restock: null, typed_weekly_rate: null, stockouts: [],
  early: null, lookalikes: [], stockout_suggestions: [],
};

function show(data: Partial<ProductForecast>, role = "client_admin") {
  get.mockResolvedValue({ ...base, ...data });
  return render(<ForecastCard token="t" productId="p1" role={role} />);
}

afterEach(() => vi.clearAllMocks());

const earlyRead: NonNullable<ProductForecast["early"]> = {
  method: "early read", basis: "early", baseline_weekly: 50, weeks_used: 6,
  forecast: [{ week_start: "2026-10-12", units: 50, low: 38, high: 66 }, { week_start: "2026-10-19", units: 50, low: 37, high: 67 }],
  history: [{ week_start: "2026-09-21", units: 48, clean: 48 }, { week_start: "2026-09-28", units: 52, clean: 52 }],
};
const tooNew: Partial<ProductForecast> = { state: "insufficient", weeks_of_history: 8, weeks_needed: 4, forecast: [], history: [], baseline_weekly: null, accuracy: null };

describe("the early read for a product too new to forecast", () => {
  it("gives a rough look ahead, says it is rough, and says it does not change the restock", async () => {
    show({ ...tooNew, early: earlyRead });
    expect(await screen.findByText("Early read")).toBeTruthy();
    expect(screen.getByText("Rough: too few weeks to check")).toBeTruthy();
    expect(screen.getByText(/Going on its last 6 weeks, we would guess about/).textContent).toContain("50 a week, most likely between 38 and 66");
    expect(screen.getByText(/It does not change your restock quantity/)).toBeTruthy();
    expect(screen.getByText(/8 of 12 weeks/)).toBeTruthy(); // the proper forecast is still 4 weeks away
    expect(screen.queryByText("Products like it in your catalog")).toBeNull(); // no similar products: no empty heading
    expect(screen.getByTestId("forecast-chart").getAttribute("data-points")).toBe("4"); // 2 weeks sold + 2 ahead
  });

  it("shows the client's similar products with what they sell, as a sense check", async () => {
    show({ ...tooNew, early: earlyRead, lookalikes: [{ product_id: "p9", name: "Cricket bat", similarity: 0.9, weekly: 79.6, weeks_of_history: 30 }] });
    expect(await screen.findByText("Products like it in your catalog")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Cricket bat" }).getAttribute("href")).toBe("/products/p9");
    expect(screen.getByText(/sells about 80 a week/)).toBeTruthy();
  });

  it("shows no early read block when there is none (too few weeks)", async () => {
    show({ ...tooNew, weeks_of_history: 2, weeks_needed: 10, early: null });
    await screen.findByText(/2 of 12 weeks/);
    expect(screen.queryByText("Early read")).toBeNull();
  });
});

describe("suggested out-of-stock periods", () => {
  const suggestion = { start_date: "2026-08-03", end_date: "2026-08-17", days: 15, normal_per_week: 70, reason: "No sales for 15 days in a product that normally sells about 70 a week, and sales came back after." };

  it("offers a stretch the data suggests, and confirming it enters it as an out-of-stock period", async () => {
    show({ stockout_suggestions: [suggestion] });
    expect(await screen.findByText("Looks like it was out of stock")).toBeTruthy();
    expect(screen.getByText(/No sales for 15 days/)).toBeTruthy();
    add.mockResolvedValue({ id: "s9", start_date: suggestion.start_date, end_date: suggestion.end_date, note: null });
    fireEvent.click(screen.getByRole("button", { name: "Yes, it was out of stock" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("t", "p1", { start_date: "2026-08-03", end_date: "2026-08-17", note: "Confirmed from a suggestion" }));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2)); // the forecast is reloaded with the period put back to normal
    expect(dismiss).not.toHaveBeenCalled();
  });

  it("saying no dismisses it so it is not suggested again, without entering a stockout", async () => {
    show({ stockout_suggestions: [suggestion] });
    dismiss.mockResolvedValue({ dismissed: true });
    fireEvent.click(await screen.findByRole("button", { name: "No" }));
    await waitFor(() => expect(dismiss).toHaveBeenCalledWith("t", "p1", { start_date: "2026-08-03", end_date: "2026-08-17" }));
    expect(add).not.toHaveBeenCalled();
  });

  it("shows a viewer the suggestion but not the buttons", async () => {
    show({ stockout_suggestions: [suggestion] }, "viewer");
    expect(await screen.findByText("Looks like it was out of stock")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Yes, it was out of stock" })).toBeNull();
    expect(screen.queryByRole("button", { name: "No" })).toBeNull();
  });

  it("shows nothing about suggestions when there are none, and copes with an older API that does not send the field", async () => {
    show({ stockout_suggestions: undefined as unknown as [] });
    await screen.findByText(/We expect about/);
    expect(screen.queryByText("Looks like it was out of stock")).toBeNull();
  });

  it("shows why an answer could not be saved", async () => {
    show({ stockout_suggestions: [suggestion] });
    add.mockRejectedValue(new ApiError(500, "Could not reach the server."));
    fireEvent.click(await screen.findByRole("button", { name: "Yes, it was out of stock" }));
    expect(await screen.findByText("Could not reach the server.")).toBeTruthy();
  });
});
