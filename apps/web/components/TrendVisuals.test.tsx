import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { barWidth, growthLabel, moodLine, moodOf, SearchCurve, SellerCard, SummaryTiles } from "@/components/TrendVisuals";
import { BREAKOUT_PCT, emergingGroups } from "@/lib/emerging";

describe("the words for a product's search change", () => {
  it("call 5% or more a move, less steady, and never read a trend into too few searches", () => {
    expect(moodOf(12, false)).toBe("rising");
    expect(moodOf(-6, false)).toBe("falling");
    expect(moodOf(4.9, false)).toBe("steady");
    expect(moodOf(40, true)).toBe("low");
    expect(moodOf(null, false)).toBe("none");
    expect(moodLine("rising", 12.4)).toBe("Searches up 12%");
    expect(moodLine("falling", -6)).toBe("Searches down 6%");
    expect(moodLine("steady", 1)).toBe("Searches holding steady");
    expect(moodLine("low", 40)).toBe("Too few searches to call a trend");
  });
});

describe("growth bars", () => {
  it("are in proportion to the biggest, keep a sliver for a small riser, and show Google's exact figure", () => {
    expect(barWidth(22500, 22500)).toBe(100);
    expect(barWidth(9550, 22500)).toBe(42);
    expect(barWidth(10, 22500)).toBe(4);
    expect(barWidth(0, 100)).toBe(0);
    expect(growthLabel(22500)).toBe("+22,500%");
    expect(growthLabel(BREAKOUT_PCT)).toBe("Breakout"); // Google gave no figure
  });
});

describe("the pictures", () => {
  it("draw the search curve with its newest point, or say there is none", () => {
    const { container } = render(<SearchCurve curve={[20, 30, 25, 40, 60, 55]} mood="rising" title="Search momentum 61/100" />);
    expect(container.querySelectorAll("polyline")).toHaveLength(2);
    expect(screen.getByRole("img", { name: "Search momentum 61/100" })).toBeTruthy();
    render(<SearchCurve curve={[]} mood="none" />);
    expect(screen.getByText("No search curve yet")).toBeTruthy();
  });

  it("count rising, steady and falling products", () => {
    render(<SummaryTiles rising={1} steady={2} falling={5} />);
    expect(screen.getByText("Falling").previousSibling?.textContent).toBe("5");
  });

  it("show an Amazon listing's units bought a month, earlier against now", () => {
    render(<SellerCard item={{ key: "a", title: "Orthopedic Dog Bed", source: "Amazon", related: "Dog Bed", evidence: "", url: "https://www.amazon.com/dp/B0X", before: 6000, after: 7000 }} />);
    expect(screen.getByText("6,000")).toBeTruthy();
    expect(screen.getByText("7,000")).toBeTruthy();
    expect(screen.getByText(/\+17% bought a month/)).toBeTruthy();
  });
});

describe("emerging groups", () => {
  it("keep each source apart with the numbers the pictures need", () => {
    const groups = emergingGroups({
      rising: [{ name: "fresh flow dog bowl", value: 19300, product: "Slow Feeder" }, { name: "dog lick mat", value: 0, product: "Slow Feeder" }],
      phrases: [{ phrase: "dog bed", products: ["Dog Bed"], searches: [], fast_sellers: [{ asin: "B0X", title: "Dog Sofa", bought_past_month: 7000, bought_before: 6000, url: "u", image_url: "https://img/x.jpg" }] }],
      products: [{ name: "Cable", keyword: "usb c cable", social: { momentum: { growth_pct: { tiktok: 4.9 } } } }],
      countryLabel: "United States", home: true,
    });
    expect(groups.google.map((g) => g.growth)).toEqual([19300, BREAKOUT_PCT]);
    expect(groups.amazon[0]).toMatchObject({ before: 6000, after: 7000, image: "https://img/x.jpg" });
    expect(groups.social[0]).toMatchObject({ source: "TikTok", growth: 4.9 });
  });
});
