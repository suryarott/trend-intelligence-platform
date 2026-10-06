import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AdminOutcomes as AdminOutcomesData } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getAdminOutcomes: vi.fn() };
});

import { ApiError, getAdminOutcomes } from "@/lib/api";
import { AdminOutcomes } from "@/components/AdminOutcomes";

const get = vi.mocked(getAdminOutcomes);

const empty: AdminOutcomesData = {
  window_weeks: 26,
  forecasts: { scored_weeks: 0, products: 0, wmape: null, naive_wmape: null, improvement_pct: 0, bias_pct: null, range_coverage: null, range_target: 0.8, by_weeks_ahead: [], by_method: [], over_time: [] },
  recommendations: { scored: 0, right_sized: 0, too_little: 0, too_much: 0, unclear: 0, pct_right: null, units_over: 0, units_short: 0, by_rate_source: [], by_trend_driven: [] },
  by_engine_version: [], by_rules_version: [], organizations: [{ organization_id: "o1", organization_name: "Alpha Sports", forecast_weeks_scored: 0, wmape: null, naive_wmape: null, improvement_pct: 0, range_coverage: null, recommendations_scored: 0, pct_right: null }],
};

const filled: AdminOutcomesData = {
  ...empty,
  forecasts: { ...empty.forecasts, scored_weeks: 120, products: 8, wmape: 0.14, naive_wmape: 0.21, improvement_pct: 33, range_coverage: 0.81 },
  recommendations: { ...empty.recommendations, scored: 21, right_sized: 12, too_little: 3, too_much: 4, unclear: 2, pct_right: 0.63 },
  by_engine_version: [{ engine_version: "df-1", scored: 120, wmape: 0.14, naive_wmape: 0.21, range_coverage: 0.81 }],
  by_rules_version: [{ rules_version: "v3", scored: 15, pct_right: 0.6, units_over: 900, units_short: 150 }, { rules_version: "v3.1", scored: 6, pct_right: 0.75, units_over: 200, units_short: 40 }],
  organizations: [{ organization_id: "o1", organization_name: "Alpha Sports", forecast_weeks_scored: 80, wmape: 0.12, naive_wmape: 0.2, improvement_pct: 40, range_coverage: 0.8, recommendations_scored: 14, pct_right: 0.64 }],
};

afterEach(() => vi.clearAllMocks());

describe("AdminOutcomes", () => {
  it("says plainly that nothing has been scored yet, and when to expect results", async () => {
    get.mockResolvedValue(empty);
    render(<AdminOutcomes token="t" />);
    expect(await screen.findByText(/Nothing scored yet/)).toBeTruthy();
    expect(screen.getByText(/about three months/)).toBeTruthy();
    expect(screen.queryByText("By forecast code version")).toBeNull();
  });

  it("shows the pooled figures, each client and the versions to compare before publishing a rules change", async () => {
    get.mockResolvedValue(filled);
    render(<AdminOutcomes token="t" />);
    expect(await screen.findByText("120")).toBeTruthy(); // forecast weeks scored
    expect(screen.getByText("Alpha Sports")).toBeTruthy();
    expect(screen.getByText(/df-1: typical miss 14% against 21% for the plain average, range held 81% \(120 weeks\)/)).toBeTruthy();
    expect(screen.getByText(/v3: 60% about right \(15 scored\), short 150 units, over 900/)).toBeTruthy();
    expect(screen.getByText(/v3.1: 75% about right \(6 scored\), short 40 units, over 200/)).toBeTruthy();
    expect(screen.getByText(/Compare v3 with v3.1 here before publishing v3.1/)).toBeTruthy();
  });

  it("shows why the report could not be loaded", async () => {
    get.mockRejectedValue(new ApiError(403, "Forbidden"));
    render(<AdminOutcomes token="t" />);
    expect(await screen.findByText("Forbidden")).toBeTruthy();
  });
});
