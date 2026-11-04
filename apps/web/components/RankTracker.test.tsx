import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getRankTracker: vi.fn(), getRankHistory: vi.fn(), trackPhrase: vi.fn(), untrackPhrase: vi.fn() };
});

import { ApiError, getRankHistory, getRankTracker, trackPhrase, untrackPhrase, type RankTracker as Tracker, type TrackedRank } from "@/lib/api";
import { changeCell, HistoryChart, rankCell, RankTracker } from "@/components/RankTracker";

const ranked = (over: Partial<TrackedRank> = {}): TrackedRank => ({
  tracked_id: null, phrase: "cork yoga mat", tag: null, status: "ranked", rank: 4, depth: 50, organic: true, captured_on: "2026-11-02",
  rank_before: 10, before_on: "2026-10-27", change: 6, monthly_searches: 9000, ...over,
});

const tracker = (over: Partial<Tracker> = {}): Tracker => ({
  products: [{
    product_id: "p1", product: "Cork Mat", asin: "B0MINE0001", top10: 1, top50: 1, not_found: 1, not_read: 1, top10_before: 0,
    phrases: [
      ranked(),
      ranked({ tracked_id: "t1", phrase: "yoga block", tag: "core", status: "not_found", rank: null, rank_before: null, change: null, monthly_searches: null }),
      ranked({ tracked_id: "t2", phrase: "brand new phrase", status: "not_read", rank: null, depth: null, captured_on: null, change: null, monthly_searches: null }),
    ],
  }],
  available_phrases: ["cork yoga mat", "yoga block", "yoga strap"], tracked: 2, cap: 50, refresh_days: 6, as_of: "2026-11-02", ...over,
});

afterEach(() => vi.clearAllMocks());

describe("the cells", () => {
  it("never show a missing listing as rank 0 and say why a phrase has no rank", () => {
    expect(rankCell(ranked())).toBe("#4");
    expect(rankCell(ranked({ rank: null, status: "not_found" }))).toBe("Not in top 50");
    expect(rankCell(ranked({ status: "not_read" }))).toBe("Not read yet");
    expect(rankCell(ranked({ status: "no_asin" }))).toBe("No ASIN");
    expect(changeCell(ranked())).toBe("▲ 6");
    expect(changeCell(ranked({ change: -3 }))).toBe("▼ 3");
    expect(changeCell(ranked({ change: 0 }))).toBe("same");
    expect(changeCell(ranked({ change: null }))).toBe("—");
  });

  it("draws a gap where the listing was not in the results", () => {
    const { container } = render(<HistoryChart points={[
      { captured_on: "2026-10-20", rank: 12, depth: 54, organic: false }, { captured_on: "2026-10-27", rank: null, depth: 50, organic: true },
      { captured_on: "2026-11-02", rank: 4, depth: 50, organic: true },
    ]} />);
    expect(container.querySelectorAll("path")).toHaveLength(2); // two separate stretches, not one line through the gap
    expect(container.querySelectorAll("circle")).toHaveLength(2);
    expect(screen.getByText(/not in the results that day/)).toBeTruthy();
  });
});

describe("the page", () => {
  it("shows each product's overview and phrases, and the history on demand", async () => {
    vi.mocked(getRankTracker).mockResolvedValue(tracker());
    vi.mocked(getRankHistory).mockResolvedValue([{ captured_on: "2026-11-02", rank: 4, depth: 50, organic: true }]);
    render(<RankTracker token="t" />);
    expect(await screen.findByText("Cork Mat")).toBeTruthy();
    expect(screen.getByText("#4")).toBeTruthy();
    expect(screen.getByText("▲ 6")).toBeTruthy();
    expect(screen.getByText("Not in top 50")).toBeTruthy();
    expect(screen.getAllByText("Not read yet")).toHaveLength(2); // the overview label and the phrase's cell
    expect(screen.getByText("9,000")).toBeTruthy();
    expect(screen.getByText(/1 \(\+1 this week\)/)).toBeTruthy();
    expect(screen.getByText(/You track 2 of 50 extra phrases/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: /History/ })[0]);
    await waitFor(() => expect(getRankHistory).toHaveBeenCalledWith("t", "p1", "cork yoga mat"));
    expect(await screen.findByRole("img", { name: "Rank history" })).toBeTruthy();
  });

  it("adds and removes a tracked phrase, and shows the server's reason when adding is refused", async () => {
    vi.mocked(getRankTracker).mockResolvedValue(tracker());
    vi.mocked(trackPhrase).mockRejectedValueOnce(new ApiError(409, "You track 50 phrases already: remove one to add another."));
    vi.mocked(untrackPhrase).mockResolvedValue(undefined);
    render(<RankTracker token="t" />);
    fireEvent.change(await screen.findByLabelText("Phrase to track for Cork Mat"), { target: { value: "yoga strap" } });
    fireEvent.click(screen.getByRole("button", { name: /Track/ }));
    expect(await screen.findByText(/You track 50 phrases already/)).toBeTruthy();
    expect(trackPhrase).toHaveBeenCalledWith("t", "p1", "yoga strap", "");

    fireEvent.click(screen.getByRole("button", { name: "Stop tracking yoga block" }));
    await waitFor(() => expect(untrackPhrase).toHaveBeenCalledWith("t", "t1"));
    expect(screen.queryByRole("button", { name: "Stop tracking cork yoga mat" })).toBeNull(); // the product's own phrase stays
  });
});
