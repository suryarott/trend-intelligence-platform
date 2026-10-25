import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ForecastScorecard, RecommendationScorecard, Scorecard } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getScorecard: vi.fn() };
});

import { ApiError, getScorecard } from "@/lib/api";
import { ScorecardPanel, coverageSentence, forecastSentence, recommendationSentence, upliftSentence } from "@/components/BuyList";

const get = vi.mocked(getScorecard);

const forecasts = (over: Partial<ForecastScorecard> = {}): ForecastScorecard => ({
  scored_weeks: 24, products: 3, wmape: 0.12, naive_wmape: 0.2, improvement_pct: 40, bias_pct: -5, range_coverage: 0.78, range_target: 0.8,
  by_weeks_ahead: [
    { weeks_ahead: 1, scored: 12, wmape: 0.09, naive_wmape: 0.15, range_coverage: 0.8 },
    { weeks_ahead: 2, scored: 12, wmape: 0.15, naive_wmape: 0.25, range_coverage: 0.76 },
  ],
  by_method: [{ method: "trend", scored: 20, wmape: 0.11, naive_wmape: 0.2, range_coverage: 0.8 }, { method: "early read", scored: 4, wmape: 0.3, naive_wmape: 0.3, range_coverage: 0.7 }],
  over_time: [], ...over,
});

const recs = (over: Partial<RecommendationScorecard> = {}): RecommendationScorecard => ({
  scored: 10, right_sized: 6, too_little: 1, too_much: 2, unclear: 1, pct_right: 0.667, units_over: 420, units_short: 60,
  by_rate_source: [{ rate_source: "sales", scored: 6, right_sized: 5, pct_right: 0.83 }, { rate_source: "typed", scored: 4, right_sized: 1, pct_right: 0.33 }],
  by_trend_driven: [], ...over,
});

const none = { forecast_weeks: 36, first_forecast_week_to_score: "2026-10-12", recommendations: 12, next_recommendation_verdict_on: "2027-01-04" };
const card = (over: Partial<Scorecard> = {}): Scorecard => ({ forecasts: forecasts(), recommendations: recs(), waiting: { ...none }, warnings: [], ...over });

afterEach(() => vi.clearAllMocks());

describe("the sentences", () => {
  it("says how far off the forecasts were and how that compares with a plain average", () => {
    expect(forecastSentence(forecasts())).toBe("Typically off by 12% across 24 product-weeks (3 products). A plain average of the last 4 weeks was off by 20%, so ours is 40% better.");
    expect(forecastSentence(forecasts({ improvement_pct: 0, scored_weeks: 1, products: 1 }))).toBe(
      "Typically off by 12% across 1 product-week (1 product). A plain average of the last 4 weeks was off by 20%; ours is no better so far.",
    );
  });

  it("says whether the likely range is as reliable as it claims", () => {
    expect(coverageSentence(forecasts({ range_coverage: 0.8 }))).toBe("The likely range held the real week 80% of the time; it should hold about 80%.");
    expect(coverageSentence(forecasts({ range_coverage: 0.6 }))).toMatch(/It is too tight\.$/);
    expect(coverageSentence(forecasts({ range_coverage: 0.97 }))).toMatch(/It is wider than it needs to be\.$/);
    expect(coverageSentence(forecasts({ range_coverage: 0.74 }))).not.toMatch(/too tight|wider/); // within a tolerance either way
    expect(coverageSentence(forecasts({ range_coverage: null }))).toBe("");
  });

  it("counts the recommendations that could be judged and says why the others could not", () => {
    expect(recommendationSentence(recs())).toBe(
      "Of 9 recommendations that could be judged, 67% were about right (within 20% of what was needed). Too little: 1. Too much: 2. 1 product ran out during the period, so it could not be judged.",
    );
    expect(recommendationSentence(recs({ unclear: 3, scored: 10 }))).toMatch(/3 products ran out during the period, so they could not be judged\.$/);
    expect(recommendationSentence(recs({ unclear: 0 }))).not.toMatch(/ran out/);
  });
});

describe("ScorecardPanel", () => {
  it("before anything is scored, says what is saved and when the first results come", async () => {
    get.mockResolvedValue(card({ forecasts: forecasts({ scored_weeks: 0, wmape: null, naive_wmape: null, by_weeks_ahead: [], range_coverage: null }), recommendations: recs({ scored: 0, pct_right: null }) }));
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText(/36 forecast weeks saved and waiting; the first can be scored from Oct 12/)).toBeTruthy();
    expect(screen.getByText(/12 recommendations saved; the first verdict comes on Jan 4/)).toBeTruthy();
  });

  it("shows what has been scored, by how far ahead, and splits sales rates from typed ones", async () => {
    get.mockResolvedValue(card());
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText(/Typically off by 12% across 24 product-weeks/)).toBeTruthy();
    expect(screen.getByText(/The likely range held the real week 78% of the time/)).toBeTruthy();
    expect(screen.getByText(/On the whole it forecast too low by about 5%/)).toBeTruthy();
    expect(screen.getByText("9%")).toBeTruthy(); // one week ahead
    expect(screen.getByText("15%")).toBeTruthy(); // two weeks ahead: less accurate
    expect(screen.getByText(/By method: trend 11% \(20\), early read 30% \(4\)/)).toBeTruthy();
    expect(screen.getByText(/short by 60 units and over by 420 units/)).toBeTruthy();
    expect(screen.getByText(/From your sales: 83% right \(6\) · From the rate you entered: 33% right \(4\)/)).toBeTruthy();
  });

  it("says nothing about bias when it is small", async () => {
    get.mockResolvedValue(card({ forecasts: forecasts({ bias_pct: 1.2 }) }));
    render(<ScorecardPanel token="t" />);
    await screen.findByText(/Typically off by/);
    expect(screen.queryByText(/On the whole it forecast/)).toBeNull();
  });

  it("explains what the scorecard is: kept as given and never revised", async () => {
    get.mockResolvedValue(card());
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText(/exactly as we gave it/)).toBeTruthy();
    expect(screen.getByText(/Nothing here is revised afterwards/)).toBeTruthy();
  });

  it("says whether the warnings came true, and which are still too recent to judge", async () => {
    get.mockResolvedValue(card({ warnings: [
      { kind: "sales_surge", raised: 5, judged: 4, came_true: 3, pct_true: 0.75 },
      { kind: "stockout_risk", raised: 2, judged: 0, came_true: 0, pct_true: null },
      { kind: "overstock_risk", raised: 0, judged: 0, came_true: 0, pct_true: null },
    ] }));
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText("Did the warnings come true?")).toBeTruthy();
    expect(screen.getByText(/3 of 4 came true \(75%\), 1 still too recent/)).toBeTruthy();
    expect(screen.getByText(/2 warnings, too recent to judge yet/)).toBeTruthy();
    expect(screen.queryByText(/Too much stock/)).toBeNull();  // never raised: not listed
  });

  it("says whether the trend uplift came true, beside the routine orders as a yardstick", async () => {
    expect(upliftSentence({ trend_driven: true, orders: 6, predicted_lift_pct: 32, actual_lift_pct: 18.4 })).toBe(
      "Trend-driven orders (6): we expected +32%; sales came in +18% against the rate.",
    );
    expect(upliftSentence({ trend_driven: false, orders: 9, predicted_lift_pct: 0, actual_lift_pct: -4.6 })).toBe(
      "Routine orders (9): sales came in -5% against the rate we used.",
    );
    expect(upliftSentence({ trend_driven: true, orders: 0, predicted_lift_pct: null, actual_lift_pct: null })).toBeNull();
    get.mockResolvedValue(card({ recommendations: recs({ uplift_check: [{ trend_driven: true, orders: 6, predicted_lift_pct: 32, actual_lift_pct: 18.4 }] }) }));
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText("Did the trend uplift come true?")).toBeTruthy();
  });

  it("says nothing about the uplift before any order can be compared", async () => {
    get.mockResolvedValue(card({ recommendations: recs({ uplift_check: [{ trend_driven: true, orders: 0, predicted_lift_pct: null, actual_lift_pct: null }] }) }));
    render(<ScorecardPanel token="t" />);
    await screen.findByText(/Scorecard: what we actually said/);
    expect(screen.queryByText("Did the trend uplift come true?")).toBeNull();
  });

  it("says nothing about warnings when none were raised", async () => {
    get.mockResolvedValue(card());
    render(<ScorecardPanel token="t" />);
    await screen.findByText(/Scorecard: what we actually said/);
    expect(screen.queryByText("Did the warnings come true?")).toBeNull();
  });

  it("shows why the scorecard could not be loaded", async () => {
    get.mockRejectedValue(new ApiError(500, "Internal error"));
    render(<ScorecardPanel token="t" />);
    expect(await screen.findByText("Internal error")).toBeTruthy();
  });
});
