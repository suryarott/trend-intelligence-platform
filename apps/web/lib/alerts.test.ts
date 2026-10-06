import { describe, expect, it } from "vitest";
import { buildRuleJson, describeRule } from "@/lib/alerts";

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
