import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PipelineRun, ProductInsight } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getLatestPipelineRun: vi.fn(), getPipelineInsights: vi.fn(), getPipelineState: vi.fn(), startPipelineRun: vi.fn() };
});

import { ApiError, getLatestPipelineRun, getPipelineInsights, getPipelineState, startPipelineRun } from "@/lib/api";
import { AdCell, AnalysisPanel } from "@/components/AnalysisPanel";

const latest = vi.mocked(getLatestPipelineRun);
const insights = vi.mocked(getPipelineInsights);
const start = vi.mocked(startPipelineRun);
const state = vi.mocked(getPipelineState);

const step = (key: string, label: string, status: PipelineRun["steps"][number]["status"], detail = "", cost_usd = 0) => ({ key, label, status, detail, cost_usd });

const running: PipelineRun = {
  id: "r1", trigger: "catalog_upload", status: "running", product_count: 3, budget_usd: 3, spent_usd: 0.03, created_at: "2026-10-06T12:00:00Z", finished_at: null, error: null,
  steps: [
    step("products", "Reading your products", "done", "3 products, 3 search phrases, 2 categories"),
    step("history", "Pulling Google search history", "running"),
    step("volume", "Checking search volume", "pending"),
  ],
};
const completed: PipelineRun = {
  ...running, id: "r2", status: "completed", spent_usd: 0.98, finished_at: "2026-10-06T12:04:00Z",
  steps: [
    step("products", "Reading your products", "done", "3 products"),
    step("history", "Pulling Google search history", "done", "3 Google curves read", 0.033),
    step("social", "Measuring social attention", "failed", "Apify budget reached"),
    step("prices", "Checking competitor prices", "skipped", "Competitor price tracking is switched off."),
  ],
};

type Social = NonNullable<ProductInsight["social"]>;
const social = (reach: Partial<Social["reach"]> = {}, momentum: Partial<Social["momentum"]> = {}): Social => ({
  reach: { views_per_day: null, videos: 0, response_rate_pct: null, measured_on: null, rank: null, of: 19, vs_size: null, tiktok_views: null, tiktok_posts: null, instagram_posts: null, ...reach },
  momentum: { growth_pct: {}, primary: null, next_count_on: null, ...momentum },
});

const row = (over: Partial<ProductInsight> = {}): ProductInsight => ({
  product_id: "p1", name: "Yoga Mat", sku: "YM-1", category: "fitness", keyword: "yoga mat",
  market: { score: 72.4, direction: "rising", momentum_4w: 18, yoy: 40, read_as: "Rising", curve: [40, 44, 50, 61] },
  volume: { monthly: 33100, growth_pct: 12.5, read_as: null },
  seasonal: null,
  social: social(
    { views_per_day: 25_000, videos: 5, rank: 4, of: 19, measured_on: "2026-10-07", vs_size: { times: 5.8, phrases: 14 }, tiktok_views: 1_806_805, instagram_posts: 30_020 },
    { growth_pct: { tiktok: 3.24, instagram: 1.1 }, primary: "tiktok" },
  ),
  price: { state: "ready", median: 59.99, currency: "USD", own_price: 65.39, position: "typical" },
  forecast: { state: "ready", basis: "own", weekly: 40.4, weeks_of_history: 30 },
  opportunity: { matched_trends: 2, best_action: "TEST", top_trend: "yoga mat revival" },
  restock: null, ...over,
});

beforeEach(() => {
  latest.mockReset();
  insights.mockReset();
  start.mockReset();
  state.mockReset();
  state.mockResolvedValue({ paused: false });
  insights.mockResolvedValue({ generated_at: "2026-10-06T12:00:00Z", products: [] });
});
afterEach(() => vi.useRealTimers());

describe("AnalysisPanel", () => {
  it("tells the client when the analysis is paused by the platform and does not offer to start it, even with no run yet", async () => {
    latest.mockResolvedValue(null);
    state.mockResolvedValue({ paused: true });
    const { rerender } = render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    expect(await screen.findByText(/analysis is paused by the platform for now/)).toBeTruthy();
    expect(screen.getByText(/Your products are saved/)).toBeTruthy();
    rerender(<AnalysisPanel token="tok" role="client_admin" productCount={0} />);
    expect(screen.queryByText(/paused by the platform/)).toBeNull(); // no products, nothing to be paused about
  });

  it("disables Analyse again while paused and shows nothing when it is not", async () => {
    latest.mockResolvedValue(completed);
    state.mockResolvedValue({ paused: true });
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    const button = await screen.findByRole("button", { name: /analyse again/i });
    await screen.findByText(/paused by the platform for now/);
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(button.getAttribute("title")).toBe("The analysis is paused by the platform");
  });

  it("shows no banner when the analysis is on", async () => {
    latest.mockResolvedValue(completed);
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    await screen.findByRole("button", { name: /analyse again/i });
    expect(screen.queryByText(/paused by the platform/)).toBeNull();
  });

  it("shows each step of a running analysis with its detail and cost", async () => {
    latest.mockResolvedValue(running);
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    expect(await screen.findByText("Analysing your products…")).toBeTruthy();
    expect(screen.getByText("3 products, 3 search phrases, 2 categories")).toBeTruthy();
    expect(screen.getByLabelText("running")).toBeTruthy();
    expect(screen.getByLabelText("waiting")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /analyse again/i })).toBeNull();
  });

  it("polls while running, then shows the summary and reloads what it found", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    latest.mockResolvedValueOnce(running).mockResolvedValue(completed);
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    await screen.findByText("Analysing your products…");
    insights.mockClear();
    insights.mockResolvedValue({ generated_at: "x", products: [row()] });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(await screen.findByText("Analysis complete")).toBeTruthy();
    expect(screen.getByText(/used \$0\.98 of the \$3\.00 budget · 1 step had problems/)).toBeTruthy();
    await waitFor(() => expect(insights).toHaveBeenCalled());
    expect(await screen.findByText("Yoga Mat")).toBeTruthy();
  });

  it("keeps the step list behind Details once finished, and marks failed and skipped steps", async () => {
    latest.mockResolvedValue(completed);
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    await screen.findByText("Analysis complete");
    expect(screen.queryByText("3 Google curves read")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /details/i }));
    expect(screen.getByText("3 Google curves read")).toBeTruthy();
    expect(screen.getByText("$0.033")).toBeTruthy();
    expect(screen.getByLabelText("failed")).toBeTruthy();
    expect(screen.getByLabelText("skipped")).toBeTruthy();
  });

  it("puts each product's market, volume, social buzz, price, forecast and trends in one row", async () => {
    latest.mockResolvedValue(completed);
    insights.mockResolvedValue({
      generated_at: "x",
      products: [
        row(),
        row({ product_id: "p2", name: "Mystery Box", keyword: null, market: null, volume: null, price: null,
          social: social(),
          forecast: { state: "insufficient", basis: null, weekly: null, weeks_of_history: 0 },
          opportunity: { matched_trends: 0, best_action: null, top_trend: null } }),
        row({ product_id: "p3", name: "Dog Bed", social: social({ views_per_day: 600, videos: 3, rank: 19, of: 19, measured_on: "2026-10-07" }),
          forecast: { state: "insufficient", basis: "early", weekly: 12.2, weeks_of_history: 6 }, price: { state: "ready", median: 40, currency: "USD", own_price: 80, position: "high" } }),
      ],
    });
    render(<AnalysisPanel token="tok" role="viewer" productCount={3} />);
    const mat = (await screen.findByText("Yoga Mat")).closest("tr") as HTMLElement;
    for (const text of ["72", "33,100", "+13%", "#4", "of 19 tracked", "25K views a day on recent videos", "Oct 7", "1.8M TikTok views · 30K Instagram posts", "5.8× what a topic of its size usually gets", "+3.2% posts a week \\(TikTok\\)", "In line", "median $59.99", "40 units / week", "from your sales", "2 matched", "yoga mat revival"]) {
      expect(within(mat).getByText(new RegExp(text.replace(/[$+.]/g, "\\$&")))).toBeTruthy();
    }
    expect(within(mat).getByLabelText("rising")).toBeTruthy();
    expect(within(mat).getByTitle(/fitted across 14 tracked phrases/)).toBeTruthy(); // says what the comparison is made from
    const empty = screen.getByText("Mystery Box").closest("tr") as HTMLElement;
    for (const text of ["no search phrase", "No recent videos", "Not followed", "Needs sales history", "None yet"]) expect(within(empty).getByText(text)).toBeTruthy();
    const dog = screen.getByText("Dog Bed").closest("tr") as HTMLElement;
    expect(within(dog).getByText(/#19/)).toBeTruthy(); // the slowest of those tracked is ranked, not labelled
    expect(within(dog).queryByText(/usually gets/)).toBeNull(); // no comparison until enough phrases are tracked
    expect(screen.queryByText(/taking off|heating up|steady|quiet/i)).toBeNull(); // no verdict anywhere: the evidence does not support one
    expect(within(dog).getByText("Above market")).toBeTruthy();
    expect(within(dog).getByText(/~12 units \/ week/)).toBeTruthy();
    expect(within(dog).getByText(/early read, 6 weeks of sales/)).toBeTruthy();
  });

  it("shows the seasonal pattern under the searches: the stretch named, the change that held in both years, and what the claim rests on", async () => {
    latest.mockResolvedValue(completed);
    const seasonal = (over: Partial<NonNullable<ProductInsight["seasonal"]>>): ProductInsight["seasonal"] => ({
      signal: "ramp", as_of: "2026-08", stretch: "Sep–Nov", versus: "Jun–Aug", last_year_pct: 120.5, two_years_ago_pct: 54.7, both_years_pct: 54.7, read_as: null, ...over,
    });
    insights.mockResolvedValue({
      generated_at: "x",
      products: [
        row({ seasonal: seasonal({}) }),
        row({ product_id: "p2", name: "Sun Hat", seasonal: seasonal({ signal: "dip", last_year_pct: -61.2, two_years_ago_pct: -40.3, both_years_pct: -40.3 }) }),
        row({ product_id: "p3", name: "Plain Mug", seasonal: seasonal({ signal: "none", last_year_pct: 3, two_years_ago_pct: -8, both_years_pct: null }) }),
        row({ product_id: "p4", name: "Laptop Stand", seasonal: seasonal({ read_as: "laptop stand" }) }),
        row({ product_id: "p5", name: "New Thing", seasonal: null }),
      ],
    });
    render(<AnalysisPanel token="tok" role="viewer" productCount={5} />);
    const mat = (await screen.findByText("Yoga Mat")).closest("tr") as HTMLElement;
    expect(within(mat).getByText("Seasonal ramp ahead")).toBeTruthy();
    expect(within(mat).getByText(/Sep–Nov vs Jun–Aug: up 54%\+ in each of the last two years/)).toBeTruthy(); // the smaller of the two years, rounded down
    expect(within(mat).getByTitle(/about 4 times in 5.*through Aug 2026, not a forecast of your sales/)).toBeTruthy();
    const hat = screen.getByText("Sun Hat").closest("tr") as HTMLElement;
    expect(within(hat).getByText("Seasonal dip ahead")).toBeTruthy();
    expect(within(hat).getByText(/down 40%\+ in each of the last two years/)).toBeTruthy(); // the smaller fall
    expect(within(hat).getByTitle(/more than 9 times in 10/)).toBeTruthy();
    const mug = screen.getByText("Plain Mug").closest("tr") as HTMLElement;
    expect(within(mug).getByText("No strong seasonal pattern")).toBeTruthy();
    expect(within(mug).queryByText(/ramp|dip ahead/)).toBeNull();
    expect(within(screen.getByText("Laptop Stand").closest("tr") as HTMLElement).getByText(/for “laptop stand”/)).toBeTruthy(); // says which phrase it was read for
    const fresh = screen.getByText("New Thing").closest("tr") as HTMLElement;
    expect(within(fresh).queryByText(/seasonal/i)).toBeNull(); // nothing read yet: nothing shown, never a guess
  });

  it("lets editors run the analysis again, and viewers only look", async () => {
    latest.mockResolvedValue(completed);
    start.mockResolvedValue({ ...running, id: "r3" });
    const { unmount } = render(<AnalysisPanel token="tok" role="viewer" productCount={3} />);
    await screen.findByText("Analysis complete");
    expect(screen.queryByRole("button", { name: /analyse again/i })).toBeNull();
    unmount();

    render(<AnalysisPanel token="tok" role="client_manager" productCount={3} />);
    await userEvent.click(await screen.findByRole("button", { name: /analyse again/i }));
    expect(start).toHaveBeenCalledWith("tok");
    expect(await screen.findByText("Analysing your products…")).toBeTruthy();
  });

  it("tells the user when an analysis is already running", async () => {
    latest.mockResolvedValue(completed);
    start.mockRejectedValue(new ApiError(409, "An analysis is already running."));
    render(<AnalysisPanel token="tok" role="client_admin" productCount={3} />);
    await userEvent.click(await screen.findByRole("button", { name: /analyse again/i }));
    expect(await screen.findByText("An analysis is already running.")).toBeTruthy();
  });

  it("shows nothing when there are no products and no analysis", async () => {
    latest.mockResolvedValue(null);
    const { container } = render(<AnalysisPanel token="tok" role="client_admin" productCount={0} />);
    await waitFor(() => expect(latest).toHaveBeenCalled());
    expect(container.innerHTML).toBe("");
  });

  it("says which broader phrase a search volume is for, and when growth can first be measured", async () => {
    latest.mockResolvedValue(completed);
    const future = new Date(Date.now() + 4 * 86_400_000);
    const iso = `${future.getFullYear()}-${String(future.getMonth() + 1).padStart(2, "0")}-${String(future.getDate()).padStart(2, "0")}`;
    insights.mockResolvedValue({
      generated_at: "x",
      products: [
        row({
          name: "Laptop Stand", keyword: "foldable aluminum laptop stand",
          volume: { monthly: 5400, growth_pct: null, read_as: "laptop stand" },
          social: social({ tiktok_posts: 6 }, { next_count_on: iso }),
        }),
        row({
          product_id: "p9", name: "Old Count",
          social: social({}, { next_count_on: "2020-01-01" }),
        }),
      ],
    });
    render(<AnalysisPanel token="tok" role="viewer" productCount={2} />);
    const stand = (await screen.findByText("Laptop Stand")).closest("tr") as HTMLElement;
    expect(within(stand).getByText("5,400")).toBeTruthy();
    expect(within(stand).getByText("for “laptop stand”")).toBeTruthy();
    expect(within(stand).getByText("6 TikTok posts")).toBeTruthy();
    expect(within(stand).getByText(/^growth shows from /)).toBeTruthy();
    const old = screen.getByText("Old Count").closest("tr") as HTMLElement;
    expect(within(old).getByText("next count due: growth shows after it")).toBeTruthy();
  });
});


describe("AdCell", () => {
  it("shows the ad spend action and why, or a dash when nothing is known", () => {
    const { rerender } = render(<AdCell ads={{ action: "pull_back", reasons: ["Google interest down 30% over 4 weeks", "stock runs out before new stock can arrive"] }} />);
    expect(screen.getByText("Pull back")).toBeTruthy();
    expect(screen.getByText("Google interest down 30% over 4 weeks")).toBeTruthy();
    rerender(<AdCell ads={{ action: "scale_up", reasons: ["searches usually rise in November to January"] }} />);
    expect(screen.getByText("Scale up")).toBeTruthy();
    rerender(<AdCell ads={null} />);
    expect(screen.getByText("—")).toBeTruthy();
  });
});
