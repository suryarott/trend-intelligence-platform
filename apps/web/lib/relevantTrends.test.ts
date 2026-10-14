import { describe, expect, it } from "vitest";
import { noAdditionsNote, splitRelevantTrends } from "@/lib/relevantTrends";

const trend = (name: string, sells: string[], ideas: string[], strength: number | null = 50) => ({
  trend_name: name, matched_catalog_products: sells, suggested_products: ideas, trend_strength: strength,
});

describe("splitRelevantTrends", () => {
  it("puts a trend that matches something sold AND an idea in additions, only something sold in catalog, only an idea in ideas", () => {
    const both = trend("Badminton Equipment Demand", ["Badminton"], ["Pickleball paddles"]);
    const sold = trend("Yoga Mat Demand", ["Yoga Mat"], []);
    const idea = trend("Pickleball Paddle Demand", [], ["Pickleball paddles"]);
    const neither = trend("Orphan", [], []);
    const { additions, catalog, ideas } = splitRelevantTrends([both, sold, idea, neither]);
    expect(additions).toEqual([both]);
    expect(catalog).toEqual([sold]);
    expect(ideas).toEqual([idea]);
  });

  it("ranks the ideas by demand, strongest first, and does not reorder the other lists", () => {
    const weak = trend("Cycling lights", [], ["Cycling accessories"], 30);
    const strong = trend("Hiking gear", [], ["Hiking backpack"], 80);
    const middle = trend("Camping tents", [], ["Camping tent"], 55);
    const noScore = trend("Coolers", [], ["Cooler and picnic gear"], null);
    expect(splitRelevantTrends([weak, strong, noScore, middle]).ideas.map((i) => i.trend_name)).toEqual(["Hiking gear", "Camping tents", "Cycling lights", "Coolers"]);
    const a = trend("A", ["x"], [], 10);
    const b = trend("B", ["y"], [], 90);
    expect(splitRelevantTrends([a, b]).catalog.map((i) => i.trend_name)).toEqual(["A", "B"]);
  });

  it("treats missing lists as empty, and does not change what it is given", () => {
    const items = [{ trend_strength: 10 }, { matched_catalog_products: null, suggested_products: null }];
    expect(splitRelevantTrends(items)).toEqual({ additions: [], catalog: [], ideas: [] });
    const input = [trend("B", [], ["b"], 10), trend("A", [], ["a"], 90)];
    splitRelevantTrends(input);
    expect(input.map((i) => i.trend_name)).toEqual(["B", "A"]);
  });
});

describe("noAdditionsNote", () => {
  it("points to the ideas below only when there are some", () => {
    expect(noAdditionsNote(3)).toContain("ideas below");
    expect(noAdditionsNote(0)).not.toContain("below");
    expect(noAdditionsNote(0)).toContain("No additions yet");
  });
});
