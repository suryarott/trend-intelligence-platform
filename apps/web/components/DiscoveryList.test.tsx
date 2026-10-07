import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Discovery, DiscoveryPhrase, FastSeller } from "@/lib/api";
import { DiscoveryList, growthText } from "@/components/DiscoveryList";

const phrase = (over: Partial<DiscoveryPhrase> = {}): DiscoveryPhrase => ({
  phrase: "yoga mat", kind: "product", products: ["Cork Yoga Mat"],
  searches: [{ query: "best eco friendly yoga mat", growth_pct: 4250, first_seen: "2026-10-05", days_seen: 2, new_words: ["eco", "friendly"], in_catalogue: false, shares_words: true }],
  fast_sellers: [], amazon_checked: null,
  ...over,
});
const seller = (over: Partial<FastSeller> = {}): FastSeller => ({
  asin: "B1", title: "Resistance Bands for Working Out", price: 6.39, reviews: 552, bought_past_month: 10000, bought_before: null, url: "https://www.amazon.com/dp/B1", ...over,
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

  it("lists the Amazon fast sellers with their sales, reviews, price and a link, and says what the figure is and when it was read", () => {
    render(<DiscoveryList data={data({ phrases: [phrase({ searches: [], amazon_checked: "2026-10-07", fast_sellers: [seller(), seller({ asin: "B2", title: "Band Set", bought_past_month: 4000, bought_before: 1000, reviews: 1, price: null })] })] })} />);
    expect(screen.getByText(/Selling fast on Amazon US, read 2026-10-07/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Resistance Bands for Working Out" }).getAttribute("href")).toBe("https://www.amazon.com/dp/B1");
    expect(screen.getByText("10,000 bought last month")).toBeTruthy();
    expect(screen.getByText("552 reviews")).toBeTruthy();
    expect(screen.getByText("$6.39")).toBeTruthy();
    expect(screen.getByText("4,000 bought last month (1,000 a week ago)")).toBeTruthy(); // the earlier figure, when there is one
    expect(screen.getByText("1 review")).toBeTruthy();
    expect(screen.getByText(/Amazon’s own rounded count/)).toBeTruthy();
    expect(screen.queryByText(/^adds/)).toBeNull(); // no rising searches here
  });

  it("shows neither block for a phrase that has no fast sellers", () => {
    render(<DiscoveryList data={data()} />);
    expect(screen.queryByText(/Selling fast on Amazon/)).toBeNull();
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
    expect(screen.getByText(/Nothing rising or selling fast yet under your 3 product phrases/)).toBeTruthy();
    rerender(<DiscoveryList data={data({ tracked: 4 })} />);
    expect(screen.getByText(/3 phrases with nothing rising/)).toBeTruthy();
  });
});
