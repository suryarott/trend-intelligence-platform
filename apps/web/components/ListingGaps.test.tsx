import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { KeywordGap, ListingGaps as Gaps } from "@/lib/api";
import { ListingGaps } from "@/components/ListingGaps";

const gap = (over: Partial<KeywordGap> = {}): KeywordGap => ({
  term: "straight", missing: ["straight"], sources: ["top_listings"], in_top_listings: 4, search_volume: null, change_pct: null,
  in_description: false, ...over,
});

const gaps: Gaps = {
  product: "Cotton Kurta", asin: null, title: "Cotton Kurta", title_source: "catalogue",
  phrases: [{ phrase: "cotton kurta", tracked: false, captured_on: null, top_listings: 0, covered: [], gaps: [] }],
  flipkart: {
    fsn: "KTAGZ7YQH8XJ2MPA", title: "Cotton Kurta Blue", title_source: "flipkart",
    phrases: [{ phrase: "cotton kurta", tracked: false, captured_on: "2026-12-02", top_listings: 6, covered: ["cotton"], gaps: [gap()] }],
  },
};

describe("missing keywords on Flipkart", () => {
  it("compare the Flipkart title with the top Flipkart listings and draft with a picked term", () => {
    const onDraft = vi.fn();
    render(<ListingGaps gaps={gaps} drafting={false} onDraft={onDraft} />);
    expect(screen.getByText(/No Amazon read for this phrase yet/)).toBeTruthy();
    expect(screen.getByText(/your Flipkart title as a search last showed it/)).toBeTruthy();
    expect(screen.getByText("“Cotton Kurta Blue”")).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/straight/));
    fireEvent.click(screen.getByText(/Draft title with selected \(1\)/));
    expect(onDraft).toHaveBeenCalledWith(["straight"]);
  });

  it("ask for the FSN when there is none", () => {
    render(<ListingGaps gaps={{ ...gaps, flipkart: { ...gaps.flipkart!, fsn: null, title: "Cotton Kurta", title_source: "catalogue" } }}
                        drafting={false} onDraft={() => {}} />);
    expect(screen.getByText(/add your FSN on the product page/)).toBeTruthy();
  });
});
