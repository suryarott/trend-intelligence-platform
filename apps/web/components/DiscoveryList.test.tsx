import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Discovery, DiscoveryPhrase } from "@/lib/api";
import { DiscoveryList, growthText } from "@/components/DiscoveryList";

const phrase = (over: Partial<DiscoveryPhrase> = {}): DiscoveryPhrase => ({
  phrase: "yoga mat", kind: "product", products: ["Cork Yoga Mat"],
  searches: [{ query: "best eco friendly yoga mat", growth_pct: 4250, first_seen: "2026-10-05", days_seen: 2, new_words: ["eco", "friendly"], in_catalogue: false, shares_words: true }],
  ...over,
});
const data = (over: Partial<Discovery> = {}): Discovery => ({ since: "2026-09-24", tracked: 1, phrases: [phrase()], ...over });

describe("DiscoveryList", () => {
  it("shows each phrase with the products behind it, the search, what it adds, Google's growth and the days seen", () => {
    render(<DiscoveryList data={data()} />);
    expect(screen.getByText("yoga mat")).toBeTruthy();
    expect(screen.getByText("Cork Yoga Mat")).toBeTruthy();
    expect(screen.getByText("best eco friendly yoga mat")).toBeTruthy();
    expect(screen.getByText(/adds “eco friendly”/)).toBeTruthy();
    expect(screen.getByText("+4,250%")).toBeTruthy();
    expect(screen.getByText("seen 2 days")).toBeTruthy();
    expect(screen.queryByText(/already say this/)).toBeNull();
    expect(screen.queryByText(/usually a brand or store/)).toBeNull();
  });

  it("says when the client's own products already use the added words, and labels a market idea as not theirs", () => {
    const own = phrase().searches[0];
    render(<DiscoveryList data={data({ tracked: 2, phrases: [
      phrase({ searches: [{ ...own, in_catalogue: true, days_seen: 1 }] }),
      phrase({ phrase: "creatine", kind: "idea", products: ["Creatine"], searches: [{ ...own, query: "creatine gummies", new_words: ["gummie"] }] }),
    ] })} />);
    expect(screen.getByText(/your products under this phrase already say this/)).toBeTruthy();
    expect(screen.getByText("seen 1 day")).toBeTruthy();
    expect(screen.getByText("market idea, not in your catalogue")).toBeTruthy();
  });

  it("marks a search that shares no word with the phrase as usually a brand or store", () => {
    const own = phrase().searches[0];
    render(<DiscoveryList data={data({ phrases: [phrase({ searches: [{ ...own, query: "petco", new_words: ["petco"], shares_words: false }] })] })} />);
    expect(screen.getByText(/usually a brand or store/)).toBeTruthy();
  });

  it("shows a breakout as 5,000%+ rather than a made-up number", () => {
    expect(growthText(5000)).toBe("5,000%+");
    expect(growthText(18750)).toBe("5,000%+");
    expect(growthText(130)).toBe("+130%");
  });

  it("explains an empty page: no products yet, or nothing rising yet, and counts phrases still waiting", () => {
    const { rerender } = render(<DiscoveryList data={data({ tracked: 0, phrases: [] })} />);
    expect(screen.getByText(/Add products to your catalogue/)).toBeTruthy();
    rerender(<DiscoveryList data={data({ tracked: 3, phrases: [] })} />);
    expect(screen.getByText(/Nothing rising yet under your 3 product phrases/)).toBeTruthy();
    rerender(<DiscoveryList data={data({ tracked: 4 })} />);
    expect(screen.getByText(/3 phrases with nothing rising/)).toBeTruthy();
  });
});
