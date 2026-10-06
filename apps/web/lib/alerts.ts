/** The Alert Rules screen's rules, in the shape the API's evaluator reads (apps/api/app/tasks/alerts.py::_rule_matches and
 *  app/tasks/demand_sensing.py), and a plain-words description of any saved rule. Until 2026-10-06 the screen saved
 *  {category, min_opportunity}, a shape the evaluator never read, so a rule made there could never fire. */

export type AlertTrigger = "opportunity" | "demand_event";

export function buildRuleJson(trigger: AlertTrigger, opts: { minOpportunity: number; category: string }): Record<string, unknown> {
  if (trigger === "demand_event") return { metric: "demand_event" };
  const category = opts.category.trim();
  return { metric: "opportunity", operator: ">=", threshold: opts.minOpportunity, ...(category ? { category } : {}) };
}

export function describeRule(rule: Record<string, unknown>): string {
  const category = typeof rule.category === "string" && rule.category.trim() ? ` in ${rule.category.trim()}` : "";
  if (rule.metric === "demand_event") return "A product of mine has a demand signal: selling faster, searches rising or a trend accelerating";
  if (rule.metric === "action") return `A trend${category} is marked ${String(rule.equals ?? "").replace(/_/g, " ")}`;
  if (rule.metric === "opportunity" || "min_opportunity" in rule) {
    const threshold = rule.metric === "opportunity" ? rule.threshold : rule.min_opportunity;
    const atLeast = rule.metric !== "opportunity" || rule.operator === ">=";
    return `A trend${category} has an opportunity score ${atLeast ? "of at least" : "above"} ${String(threshold)}`;
  }
  return "Custom rule";
}
