import { describe, expect, it } from "vitest";
import { MIN_MOVE_PCT, MIN_UNDERCUT_PCT, buildRuleJson, describeRule } from "@/lib/alerts";

describe("buildRuleJson", () => {
  it("saves the shape the API evaluator reads, with the category only when given", () => {
    expect(buildRuleJson("opportunity", { minOpportunity: 70, category: "" })).toEqual({ metric: "opportunity", operator: ">=", threshold: 70 });
    expect(buildRuleJson("opportunity", { minOpportunity: 55, category: "  wellness " })).toEqual({
      metric: "opportunity",
      operator: ">=",
      threshold: 55,
      category: "wellness",
    });
  });

  it("saves a demand-event rule with no score or category, whatever was typed into the other fields", () => {
    expect(buildRuleJson("demand_event", { minOpportunity: 90, category: "wellness" })).toEqual({ metric: "demand_event" });
  });

  it("never saves the old shape the evaluator could not read", () => {
    const rule = buildRuleJson("opportunity", { minOpportunity: 70, category: "" });
    expect("min_opportunity" in rule).toBe(false);
    expect(rule.metric).toBe("opportunity");
  });
});

describe("describeRule", () => {
  it("describes each kind of rule in plain words", () => {
    expect(describeRule({ metric: "opportunity", operator: ">=", threshold: 70 })).toBe("A trend has an opportunity score of at least 70");
    expect(describeRule({ metric: "opportunity", operator: ">", threshold: 80, category: "apparel" })).toBe("A trend in apparel has an opportunity score above 80");
    expect(describeRule({ metric: "action", equals: "ACT_NOW" })).toBe("A trend is marked ACT NOW");
    expect(describeRule({ metric: "demand_event" })).toMatch(/A product of mine has a demand signal/);
  });

  it("still describes a rule saved in the older shape", () => {
    expect(describeRule({ min_opportunity: 65, category: "pets" })).toBe("A trend in pets has an opportunity score of at least 65");
  });

  it("does not guess at a rule it does not know", () => {
    expect(describeRule({ something: 1 })).toBe("Custom rule");
  });
});

describe("price change rules", () => {
  const opts = { minOpportunity: 70, category: "ignored" };

  it("saves every kind by default with the smallest thresholds, and only the chosen kinds when it is a subset", () => {
    expect(buildRuleJson("price_event", opts)).toEqual({ metric: "price_event", undercut_pct: 5, market_moved_pct: 10 });
    expect(buildRuleJson("price_event", { ...opts, priceKinds: ["undercut", "market_lost"] })).toEqual({
      metric: "price_event",
      kinds: ["undercut", "market_lost"],
      undercut_pct: 5,
      market_moved_pct: 10,
    });
  });

  it("lets a rule ask for a bigger gap or move than the built-in minimum, never a smaller one", () => {
    expect(buildRuleJson("price_event", { ...opts, undercutPct: 12, movePct: 25 })).toMatchObject({ undercut_pct: 12, market_moved_pct: 25 });
    expect(buildRuleJson("price_event", { ...opts, undercutPct: 1, movePct: 3 })).toMatchObject({ undercut_pct: MIN_UNDERCUT_PCT, market_moved_pct: MIN_MOVE_PCT });
    expect(buildRuleJson("price_event", { ...opts, undercutPct: Number.NaN, movePct: Number.NaN })).toMatchObject({ undercut_pct: 5, market_moved_pct: 10 });
  });

  it("describes a price rule in plain words, with the thresholds it carries", () => {
    expect(describeRule({ metric: "price_event", undercut_pct: 8, market_moved_pct: 15 })).toBe(
      "For a product I follow: a competitor is at least 8% below my price; the typical price moves by at least 15%; the cheapest competitor disappears; the market can no longer be read; a competitor runs out of stock; a competitor discounts its offer; " +
      "a competitor store cuts a matching product's price by 10% or more; a competitor store has a matching product back in stock; a competitor store adds a product like mine",
    );
    expect(describeRule({ metric: "price_event", kinds: ["cheapest_gone"] })).toBe("For a product I follow: the cheapest competitor disappears");
  });
});

describe("rank alerts", () => {
  it("save the smallest move asked for, never below what the tracker keeps, and read back in plain words", () => {
    expect(buildRuleJson("rank_event", { minOpportunity: 90, category: "x", rankMove: 8 })).toEqual({ metric: "rank_event", move: 8 });
    expect(buildRuleJson("rank_event", { minOpportunity: 90, category: "x", rankMove: 1 })).toEqual({ metric: "rank_event", move: 3 });
    expect(describeRule({ metric: "rank_event", move: 8 })).toBe("My Amazon ranks move: 8+ places, into or out of the top 10, or out of the results");
  });
});
