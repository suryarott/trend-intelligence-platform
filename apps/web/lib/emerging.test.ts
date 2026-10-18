import { describe, expect, it } from "vitest";
import { emergingItems } from "@/lib/emerging";

const seller = (asin: string, now: number, before: number | null) => ({ asin, title: `Listing ${asin}`, bought_past_month: now, bought_before: before, url: `https://www.amazon.com/dp/${asin}` });
const product = (name: string, keyword: string, growth: Record<string, number>) => ({ name, keyword, social: { momentum: { growth_pct: growth } } });

describe("emergingItems", () => {
  const rising = [{ name: "dog bed for large dogs", value: 130, product: "Dog Bed" }, { name: "calming dog bed", value: 0, product: "Dog Bed" }, { name: "cooling dog bed", value: 400, product: "Dog Bed" }];
  const phrases = [{ phrase: "dog bed", products: ["Dog Bed"], fast_sellers: [seller("A", 4000, 1000), seller("B", 3000, 3000), seller("C", 2000, null), seller("D", 1500, 1000)] }];
  const products = [product("Dog Bed", "dog bed", { tiktok: 12.5, instagram: -2 }), product("Lamp", "desk lamp", { instagram: 3 }), product("Mug", "mug", {})];

  it("mixes every source, each strongest first, taking turns", () => {
    const items = emergingItems({ rising, phrases, products, countryLabel: "United States", home: true });
    expect(items.map((i) => `${i.source}:${i.title}`)).toEqual([
      "Google:cooling dog bed", "Amazon:Listing A", "TikTok:dog bed",
      "Google:dog bed for large dogs", "Amazon:Listing D", "Instagram:desk lamp",
      "Google:calming dog bed",
    ]);
  });

  it("gives each item one line of evidence, and leaves out what did not grow", () => {
    const items = emergingItems({ rising, phrases, products, countryLabel: "Canada", home: true });
    const by = (title: string) => items.find((i) => i.title === title)!;
    expect(by("cooling dog bed").evidence).toBe("Google Trends, Canada: searches up 400% on the earlier period");
    expect(by("calming dog bed").evidence).toBe("Google Trends, Canada: a breakout search (over 5,000%)");
    expect(by("Listing A").evidence).toBe("Amazon US: 4,000 bought last month, up from 1,000 at least 5 days earlier");
    expect(by("Listing A").url).toBe("https://www.amazon.com/dp/A");
    expect(by("dog bed").evidence).toBe("TikTok: posts under its hashtag up 12.5% in a week");
    expect(items.some((i) => i.title === "Listing B" || i.title === "Listing C")).toBe(false); // same sales, or nothing to compare with
    expect(items.some((i) => i.source === "Instagram" && i.related === "Dog Bed")).toBe(false); // fell
  });

  it("shows Amazon only where its data is for (the US)", () => {
    expect(emergingItems({ rising: [], phrases, products: [], countryLabel: "India", home: false })).toEqual([]);
  });

  it("adds the rising searches under the client's phrases (US only), without brands, catalogue words or repeats", () => {
    const search = (query: string, growth: number, over = {}) => ({ query, growth_pct: growth, days_seen: 3, new_words: ["x"], in_catalogue: false, shares_words: true, ...over });
    const withSearches = [{ phrase: "dog bed", products: ["Dog Bed"], fast_sellers: [], searches: [
      search("orthopedic dog bed", 250), search("dog bed xl", 5000), search("acme dog bed", 900, { shares_words: false }),
      search("dog bed washable", 400, { in_catalogue: true }), search("dog bed cover", 100, { new_words: [] }), search("Dog Bed Orthopedic", 50),
    ] }];
    const titles = (us: boolean, rising = [] as { name: string; value: number; product: string }[]) =>
      emergingItems({ rising, phrases: withSearches, products: [], countryLabel: "United States", home: us }).map((i) => i.title);
    expect(titles(true)).toEqual(["dog bed xl", "orthopedic dog bed", "Dog Bed Orthopedic"]);
    expect(titles(true, [{ name: "orthopedic dog bed", value: 120, product: "Dog Bed" }])).toEqual(["orthopedic dog bed", "dog bed xl", "Dog Bed Orthopedic"]); // listed once
    expect(titles(false)).toEqual([]);
    const [xl] = emergingItems({ rising: [], phrases: withSearches, products: [], countryLabel: "United States", home: true });
    expect(xl.evidence).toBe("Google, United States: a breakout search (over 5,000%), seen on 3 recent days");
    expect(xl.related).toBe("Dog Bed");
  });
});
