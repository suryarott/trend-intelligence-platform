import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, getSearchTerms: vi.fn() };
});

import { getSearchTerms, type RankTip } from "@/lib/api";
import { SearchTermsBox, Suggestions, TIPS_SHOWN } from "@/components/RankTips";

afterEach(() => { vi.clearAllMocks(); });

const tip = (i: number, over: Partial<RankTip> = {}): RankTip => ({
  kind: "google_quick_win", surface: "google", phrase: `phrase ${i}`, priority: 2, volume: 100, text: `Tip number ${i}`, ...over,
});

describe("suggestions", () => {
  it("shows the first few with their surface, and the rest on demand", () => {
    const tips = [tip(0, { surface: "amazon", kind: "amazon_missing" }), ...Array.from({ length: 6 }, (_, i) => tip(i + 1))];
    render(<Suggestions tips={tips} />);
    expect(screen.getAllByText(/^Tip number/)).toHaveLength(TIPS_SHOWN);
    expect(screen.getByText("Amazon")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all 7" }));
    expect(screen.getAllByText(/^Tip number/)).toHaveLength(7);
    expect(screen.getByText(/not a promise of a place/)).toBeTruthy();
  });

  it("shows nothing without suggestions", () => {
    const { container } = render(<Suggestions tips={[]} />);
    expect(container.textContent).toBe("");
  });
});

describe("backend search terms", () => {
  it("loads on demand and shows the terms with their size", async () => {
    vi.mocked(getSearchTerms).mockResolvedValue({ terms: "thick women", words: ["thick", "women"], bytes: 11, phrases: ["cork mat"] });
    render(<SearchTermsBox token="t" productId="p1" />);
    fireEvent.click(screen.getByRole("button", { name: "Amazon backend search terms" }));
    expect(await screen.findByText("thick women")).toBeTruthy();
    expect(screen.getByText(/11 of 250 bytes/)).toBeTruthy();
    expect(getSearchTerms).toHaveBeenCalledWith("t", "p1");
  });

  it("says when there is nothing to add", async () => {
    vi.mocked(getSearchTerms).mockResolvedValue({ terms: "", words: [], bytes: 0, phrases: [] });
    render(<SearchTermsBox token="t" productId="p1" />);
    fireEvent.click(screen.getByRole("button", { name: "Amazon backend search terms" }));
    expect(await screen.findByText(/No search terms to add/)).toBeTruthy();
  });
});
