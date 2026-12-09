import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getPage1: vi.fn(), addListingChange: vi.fn(), removeListingChange: vi.fn() };
});

import { addListingChange, ApiError, getPage1, type Page1Report, type RankPoint } from "@/lib/api";
import { changeEffect, Page1Panel } from "@/components/Page1Panel";
import { HistoryChart } from "@/components/RankTracker";

afterEach(() => { vi.clearAllMocks(); });

const points: RankPoint[] = [
  { captured_on: "2026-11-01", rank: 34, depth: 54, organic: true },
  { captured_on: "2026-11-08", rank: 20, depth: 54, organic: true },
  { captured_on: "2026-11-15", rank: 12, depth: 54, organic: true },
];

const report: Page1Report = {
  phrase: "cork yoga mat", captured_on: "2026-11-15", rank: 34, depth: 54, on_page1: false, page1_listings: 16, score: 40,
  checks: [
    { key: "title", label: "Search words in the title", yours: null, page1: 1, met: false, weight: 40, action: "Add “non slip” to the title: 8 of the top 10 titles use “non slip”" },
    { key: "price", label: "Price", yours: 20, page1: 21.5, met: true, weight: 20, action: null },
  ],
  context: ["8 sponsored slots on this search: page 1 here likely needs ads (Sponsored Products) as well as SEO."],
  note: null,
};

describe("how the rank moved after a listing change", () => {
  it("compares the last read before the change with the newest after it, once there are two reads after", () => {
    expect(changeEffect(points, "2026-11-02")).toBe("Before: #34 (2026-11-01) → now #12 (2026-11-15) · up 22.");
    expect(changeEffect(points, "2026-11-10")).toBe("Waiting for 2 reads after the change (1 so far).");
    expect(changeEffect([{ ...points[0], rank: null }, ...points.slice(1)], "2026-11-02")).toBe("Before: not in the top 54 (2026-11-01) → now #12 (2026-11-15).");
  });

  it("marks the change on the history chart", () => {
    render(<HistoryChart points={points} changes={[{ id: "c1", product_id: "p1", changed_on: "2026-11-02", what: "title", note: null }]} />);
    expect(screen.getAllByTestId("change-mark")).toHaveLength(1);
    expect(screen.getByText(/amber line: a listing change you marked/)).toBeTruthy();
  });
});

describe("the page-1 panel", () => {
  it("shows what page 1 shares, the actions and the caveat, and marks a change", async () => {
    vi.mocked(getPage1).mockResolvedValue(report);
    vi.mocked(addListingChange).mockRejectedValueOnce(new ApiError(422, "Mark a change on the day it was made, not a future day."));
    const onChanged = vi.fn();
    render(<Page1Panel token="t" productId="p1" phrase="cork yoga mat" points={points} changes={[]} onChanged={onChanged} />);
    expect(await screen.findByText(/Page-1 readiness 40\/100/)).toBeTruthy();
    expect(screen.getByText(/Add “non slip” to the title/)).toBeTruthy();
    expect(screen.getByText(/needs ads/)).toBeTruthy();
    expect(screen.getByText(/not a promise of a place/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("What changed"), { target: { value: "price" } });
    fireEvent.click(screen.getByRole("button", { name: "Mark change" }));
    expect(await screen.findByText(/not a future day/)).toBeTruthy();
    vi.mocked(addListingChange).mockResolvedValueOnce({ id: "c1", product_id: "p1", changed_on: "2026-11-15", what: "price", note: null });
    fireEvent.click(screen.getByRole("button", { name: "Mark change" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(addListingChange).toHaveBeenLastCalledWith("t", "p1", expect.any(String), "price", "");
  });

  it("says when the phrase has not been read", async () => {
    vi.mocked(getPage1).mockResolvedValue({ ...report, captured_on: null, checks: [], context: [], score: null, note: "This phrase has not been read yet." });
    render(<Page1Panel token="t" productId="p1" phrase="new" points={[]} changes={[]} onChanged={vi.fn()} />);
    expect(await screen.findByText("This phrase has not been read yet.")).toBeTruthy();
  });
});
