import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getRankTracker: vi.fn(), getRankHistory: vi.fn(), trackPhrase: vi.fn(), untrackPhrase: vi.fn(), getRankEvents: vi.fn().mockResolvedValue([]), addCompetitor: vi.fn(), downloadRankCsv: vi.fn(), getListingChanges: vi.fn().mockResolvedValue([]), getPage1: vi.fn().mockReturnValue(new Promise(() => {})) };
});

import { addCompetitor, ApiError, downloadRankCsv, getListingChanges, getPage1, getRankEvents, getRankHistory, getRankTracker, trackPhrase, untrackPhrase, type RankTracker as Tracker, type TrackedRank } from "@/lib/api";
import { changeCell, competitorLine, flipkartCell, HistoryChart, noteFor, rankCell, RankTracker, risingLine } from "@/components/RankTracker";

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

afterEach(() => {
  vi.clearAllMocks();
  vi.mocked(getRankEvents).mockResolvedValue([]);
  vi.mocked(getListingChanges).mockResolvedValue([]);
  vi.mocked(getPage1).mockReturnValue(new Promise(() => {}));
});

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

  it("show a Flipkart place, marking one seen on a single reading and moving only a held one", () => {
    const f = { captured_on: "2026-11-02", rank: 4, depth: 40, held: true, before_on: "2026-10-27", rank_before: 18, change: 14 };
    expect(flipkartCell(f, true)).toBe("#4 ▲14");
    expect(flipkartCell({ ...f, held: false, change: null }, true)).toBe("#4 (1 read)");
    expect(flipkartCell({ ...f, rank: null, change: null }, true)).toBe("Not in top 40");
    expect(flipkartCell(null, true)).toBe("Not read yet");
    expect(flipkartCell(f, false)).toBe("Add FSN");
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
    expect(screen.getByText("page 1")).toBeTruthy(); // #4 is on page 1
    expect(screen.getByText("Not in top 50")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Why not page 1\?/ })).toBeTruthy(); // the phrase it is not found under
    expect(screen.getAllByText("Not read yet")).toHaveLength(2); // the overview label and the phrase's cell
    expect(screen.getByText("9,000")).toBeTruthy();
    expect(screen.getByText(/1 \(\+1 this week\)/)).toBeTruthy();
    expect(screen.getByText(/You track 2 of 50 extra phrases/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: /History/ })[0]);
    await waitFor(() => expect(getRankHistory).toHaveBeenCalledWith("t", "p1", "cork yoga mat"));
    expect(await screen.findByRole("img", { name: "Rank history" })).toBeTruthy();
  });

  it("shows a Google column and the website once the client set it", async () => {
    vi.mocked(getRankTracker).mockResolvedValue(tracker({
      website: "example.com", google_on: true,
      products: [{ ...tracker().products[0], phrases: [ranked({ google: { status: "ranked", captured_on: "2026-11-02", rank: 3, position: 5, url: null, depth: 30,
        before_on: null, rank_before: null, change: null, features: [] } })] }],
    }));
    render(<RankTracker token="t" />);
    expect(await screen.findByRole("columnheader", { name: "Google" })).toBeTruthy();
    expect(screen.getByText("#3")).toBeTruthy();
    expect(screen.getByText("#5 on the page")).toBeTruthy();
    expect(screen.getByText("example.com")).toBeTruthy();
  });

  it("has no Google column without a website", async () => {
    vi.mocked(getRankTracker).mockResolvedValue(tracker());
    render(<RankTracker token="t" />);
    expect(await screen.findByText("Cork Mat")).toBeTruthy();
    expect(screen.queryByRole("columnheader", { name: "Google" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add your website" })).toBeTruthy();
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

describe("phase 2", () => {
  it("shows my ad place, my competitors next to me, the rank changes, and offers the listings above me to follow", async () => {
    const t = tracker();
    t.products[0].competitors = [{ id: "c1", asin: "B0RIVAL001", label: "Rival" }];
    t.products[0].phrases[0] = ranked({
      sponsored_rank: 2, above: [{ asin: "B0OTHER009", title: "Another mat", rank: 2 }],
      competitors: [{ asin: "B0RIVAL001", label: "Rival", rank: 1, change: 1, sponsored_rank: 1 }],
    });
    vi.mocked(getRankTracker).mockResolvedValue(t);
    vi.mocked(getRankEvents).mockResolvedValue([{ id: "e1", product_id: "p1", phrase: "cork yoga mat", kind: "moved_up", captured_on: "2026-11-02",
      headline: "Cork Mat moved up 6 places under “cork yoga mat” on Amazon: #4 (was #10)", notify_status: "sent" }]);
    vi.mocked(getRankHistory).mockResolvedValue([]);
    vi.mocked(addCompetitor).mockResolvedValue({ id: "c2" });
    vi.mocked(downloadRankCsv).mockResolvedValue(undefined);
    render(<RankTracker token="t" />);
    expect(await screen.findByText("ad #2")).toBeTruthy();
    expect(screen.getByText("Rival #1 ▲1 · ad #1")).toBeTruthy();
    expect(screen.getByText(/moved up 6 places/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: /History/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Follow as competitor" }));
    await waitFor(() => expect(addCompetitor).toHaveBeenCalledWith("t", "p1", "B0OTHER009"));
    fireEvent.click(screen.getByRole("button", { name: /Export CSV/ }));
    expect(downloadRankCsv).toHaveBeenCalledWith("t");
  });

  it("words a competitor that is not in the results without a rank 0", () => {
    expect(competitorLine({ asin: "B0RIVAL001", label: null, rank: null, change: null, sponsored_rank: null }, 50)).toBe("B0RIVAL001 not in top 50");
  });
});

describe("phase 3", () => {
  it("explains a phrase without a rank by whether the paid new-phrases option is on", () => {
    const fresh = ranked({ tracked_id: "t9", status: "not_read", rank: null });
    expect(noteFor(fresh, false)).toMatch(/once the paid “new phrases” option is switched on/);
    expect(noteFor(fresh, true)).toMatch(/Waiting for its first Amazon read after you added it/);
    expect(noteFor(ranked({ status: "not_read", rank: null }), false)).toBe("Waiting for its first Amazon read.");
    expect(noteFor(ranked(), false)).toBeNull();
  });

  it("shows the phrases rising around a product and tracks one in a click", async () => {
    vi.mocked(getRankTracker).mockResolvedValue(tracker({ rising: { p1: [
      { phrase: "cork yoga mat thick", source: "google", search_volume: 5000, change_pct: 80 },
      { phrase: "cork yoga mat non slip", source: "amazon", search_volume: null, change_pct: null },
    ] } }));
    vi.mocked(trackPhrase).mockResolvedValue({ id: "t3" });
    render(<RankTracker token="t" />);
    expect(await screen.findByText("+80% · 5,000/mo")).toBeTruthy();
    expect(screen.getByText("Amazon suggests")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Track cork yoga mat thick" }));
    await waitFor(() => expect(trackPhrase).toHaveBeenCalledWith("t", "p1", "cork yoga mat thick"));
    expect(risingLine({ phrase: "x", source: "google", search_volume: null, change_pct: 35.4 })).toBe("+35%");
  });
});
