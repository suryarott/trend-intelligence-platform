import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Buyers, Discovery, DiscoveryPhrase, FastSeller } from "@/lib/api";
import { DiscoveryList, growthText } from "@/components/DiscoveryList";

const phrase = (over: Partial<DiscoveryPhrase> = {}): DiscoveryPhrase => ({
  phrase: "yoga mat", kind: "product", products: ["Cork Yoga Mat"],
  searches: [{ query: "best eco friendly yoga mat", growth_pct: 4250, days_seen: 2, new_words: ["eco", "friendly"], in_catalogue: false, shares_words: true }],
  fast_sellers: [], amazon_checked: null, amazon_rating: null, buyers: null,
  ...over,
});
const seller = (over: Partial<FastSeller> = {}): FastSeller => ({
  asin: "B1", title: "Resistance Bands for Working Out", price: 6.39, reviews: 552, bought_past_month: 10000, bought_before: null, url: "https://www.amazon.com/dp/B1", ...over,
});
const buyers = (over: Partial<Buyers> = {}): Buyers => ({
  reading: "Mostly positive", reviews_read: 38, positive_pct: 89, negative_pct: 5, recent_stars: 4.6, praise: ["Soft and comfortable", "Easy to clean"],
  complaints: ["Takes time to fluff"], measured_on: "2026-10-09", url: "https://www.amazon.com/dp/B0759JPRKY", ...over,
});
const data = (over: Partial<Discovery> = {}): Discovery => ({ tracked: 1, phrases: [phrase()], ...over });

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

  it("shows what buyers say with the shares, the reasons, the listing read and the warning that it is about the kind of product", () => {
    render(<DiscoveryList data={data({ phrases: [phrase({ searches: [], buyers: buyers() })] })} />);
    expect(screen.getByText(/What buyers say about this kind of product, read 2026-10-09/)).toBeTruthy();
    expect(screen.getByText("Mostly positive")).toBeTruthy();
    expect(screen.getByText(/89% positive, 5% negative, from 38 recent reviews, averaging 4.6 stars/)).toBeTruthy();
    expect(screen.getByText("Liked: Soft and comfortable, Easy to clean")).toBeTruthy();
    expect(screen.getByText("Complaints: Takes time to fluff")).toBeTruthy();
    expect(screen.getByRole("link", { name: /best-selling listing/ }).getAttribute("href")).toBe("https://www.amazon.com/dp/B0759JPRKY");
    expect(screen.getByText(/describes this kind of product, not yours/)).toBeTruthy();
  });

  it("gives no percentages and no verdict beyond \"Not enough reviews yet\" when too few reviews were counted", () => {
    render(<DiscoveryList data={data({ phrases: [phrase({ buyers: buyers({ reading: "Not enough reviews yet", reviews_read: 12, positive_pct: null, negative_pct: null, praise: [], complaints: [] }) })] })} />);
    expect(screen.getByText("Not enough reviews yet")).toBeTruthy();
    expect(screen.getByText("12 counted so far")).toBeTruthy();
    expect(screen.queryByText(/% positive/)).toBeNull();
    expect(screen.queryByText(/^Liked:/)).toBeNull();
  });

  it("shows the Amazon star rating of the listings only when there is one", () => {
    const { rerender } = render(<DiscoveryList data={data({ phrases: [phrase({ amazon_rating: 4.4 })] })} />);
    expect(screen.getByText("Amazon buyers rate this kind of product 4.4 of 5")).toBeTruthy();
    rerender(<DiscoveryList data={data()} />);
    expect(screen.queryByText(/Amazon buyers rate/)).toBeNull();
    expect(screen.queryByText(/What buyers say/)).toBeNull();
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
