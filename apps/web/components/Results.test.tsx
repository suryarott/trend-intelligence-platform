import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { MonthlyResult } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getMonthlyResults: vi.fn() };
});

import { ApiError, getMonthlyResults } from "@/lib/api";
import { ResultsPanel, monthLabel, monthSentence, warningDetail } from "@/components/Results";

const get = vi.mocked(getMonthlyResults);

const month = (over: Partial<MonthlyResult> = {}): MonthlyResult => ({
  month: "2026-10", stockout_warnings: 4, stockout_warnings_judged: 3, stockouts_avoided: 3, ran_out: 0,
  overstock_warnings: 3, overstock_warnings_judged: 3, dead_stock_reduced: 2, dead_stock_value: 1240, dead_stock_unvalued: 0, ...over,
});

afterEach(() => vi.clearAllMocks());

describe("monthLabel", () => {
  it("names the month", () => {
    expect(monthLabel("2026-10")).toBe("October 2026");
    expect(monthLabel("2027-01")).toBe("January 2027");
  });

  it("refuses anything else", () => {
    expect(() => monthLabel("October")).toThrow();
  });
});

describe("monthSentence", () => {
  it("says stockouts avoided and the extra stock sold down at cost", () => {
    expect(monthSentence(month(), "USD")).toBe("October 2026: 3 stockouts avoided, $1,240.00 of extra stock sold down.");
  });

  it("names the products without a unit cost beside the value", () => {
    expect(monthSentence(month({ stockouts_avoided: 1, dead_stock_unvalued: 1 }), "USD"))
      .toBe("October 2026: 1 stockout avoided, $1,240.00 of extra stock sold down (1 more product without a unit cost).");
  });

  it("counts products when none had a unit cost", () => {
    expect(monthSentence(month({ stockouts_avoided: 0, dead_stock_value: null, dead_stock_unvalued: 2 }), "USD"))
      .toBe("October 2026: extra stock sold down on 2 products.");
  });

  it("says when nothing can be judged yet, and when nothing came of it", () => {
    const none = { stockouts_avoided: 0, dead_stock_reduced: 0, dead_stock_value: null };
    expect(monthSentence(month({ ...none, stockout_warnings_judged: 0, overstock_warnings_judged: 0 }), "USD")).toBe("October 2026: too recent to judge yet.");
    expect(monthSentence(month(none), "USD")).toBe("October 2026: no stockouts avoided or extra stock sold down.");
  });
});

describe("warningDetail", () => {
  it("says how each kind came out and how many are waiting", () => {
    expect(warningDetail(month({ stockouts_avoided: 1, ran_out: 2 }))).toEqual([
      "Running out: 4 warnings, 1 avoided with an order, 2 ran out, 1 too recent to judge.",
      "Too much stock: 3 warnings, 2 sold down without a new order.",
    ]);
  });

  it("leaves out a kind that was never raised", () => {
    expect(warningDetail(month({ overstock_warnings: 0, overstock_warnings_judged: 0, dead_stock_reduced: 0 }))).toHaveLength(1);
  });
});

describe("ResultsPanel", () => {
  it("lists each month's line", async () => {
    get.mockResolvedValue({ currency: "USD", months: [month(), month({ month: "2026-09", stockouts_avoided: 1, dead_stock_reduced: 0 })] });
    render(<ResultsPanel token="t" />);
    expect(await screen.findByText("October 2026: 3 stockouts avoided, $1,240.00 of extra stock sold down.")).toBeTruthy();
    expect(screen.getByText("September 2026: 1 stockout avoided.")).toBeTruthy();
  });

  it("says so when there is nothing yet", async () => {
    get.mockResolvedValue({ currency: "USD", months: [] });
    render(<ResultsPanel token="t" />);
    expect(await screen.findByText(/No running-out or too-much-stock warnings/)).toBeTruthy();
  });

  it("shows the API's error", async () => {
    get.mockRejectedValue(new ApiError(403, "Not allowed"));
    render(<ResultsPanel token="t" />);
    expect(await screen.findByText("Not allowed")).toBeTruthy();
  });
});
