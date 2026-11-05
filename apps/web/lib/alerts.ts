/** The Alert Rules screen's rules, in the shape the API's evaluator reads (apps/api/app/tasks/alerts.py::_rule_matches and
 *  app/tasks/demand_sensing.py), and a plain-words description of any saved rule. Until 2026-10-06 the screen saved
 *  {category, min_opportunity}, a shape the evaluator never read, so a rule made there could never fire. */

export type AlertTrigger = "opportunity" | "demand_event" | "price_event" | "rank_event";

export const PRICE_KINDS = [
  "undercut", "market_moved", "cheapest_gone", "market_lost", "competitor_out_of_stock", "competitor_discount",
  "competitor_price_drop", "competitor_back_in_stock", "new_competitor_product",
] as const;
export type PriceKind = (typeof PRICE_KINDS)[number];
export const PRICE_KIND_LABEL: Record<PriceKind, string> = {
  undercut: "A competitor undercuts my price",
  market_moved: "The typical price moves",
  cheapest_gone: "The cheapest competitor disappears",
  market_lost: "The market can no longer be read",
  competitor_out_of_stock: "A competitor runs out of stock",
  competitor_discount: "A competitor discounts its offer",
  competitor_price_drop: "A competitor store cuts a matching product's price by 10% or more",
  competitor_back_in_stock: "A competitor store has a matching product back in stock",
  new_competitor_product: "A competitor store adds a product like mine",
};
/** The smallest gap and move that raise a price change at all (apps/api/app/price_events.py): a rule can ask for more, never less. */
export const MIN_UNDERCUT_PCT = 5;
export const MIN_MOVE_PCT = 10;
/** The smallest Amazon rank move (places) kept as a rank event at all (apps/api/app/rank_tracking.py MIN_MOVE). */
export const MIN_RANK_MOVE = 3;

export interface RuleOptions {
  minOpportunity: number;
  category: string;
  priceKinds?: PriceKind[];
  undercutPct?: number;
  movePct?: number;
  rankMove?: number;
}

export function buildRuleJson(trigger: AlertTrigger, opts: RuleOptions): Record<string, unknown> {
  if (trigger === "demand_event") return { metric: "demand_event" };
  if (trigger === "rank_event") return { metric: "rank_event", move: Math.max(MIN_RANK_MOVE, Number(opts.rankMove ?? 5) || MIN_RANK_MOVE) };
  if (trigger === "price_event") {
    const kinds = (opts.priceKinds ?? [...PRICE_KINDS]).filter((k) => PRICE_KINDS.includes(k));
    return {
      metric: "price_event",
      ...(kinds.length > 0 && kinds.length < PRICE_KINDS.length ? { kinds } : {}),
      undercut_pct: Math.max(MIN_UNDERCUT_PCT, Number(opts.undercutPct ?? MIN_UNDERCUT_PCT) || MIN_UNDERCUT_PCT),
      market_moved_pct: Math.max(MIN_MOVE_PCT, Number(opts.movePct ?? MIN_MOVE_PCT) || MIN_MOVE_PCT),
    };
  }
  const category = opts.category.trim();
  return { metric: "opportunity", operator: ">=", threshold: opts.minOpportunity, ...(category ? { category } : {}) };
}

export function describeRule(rule: Record<string, unknown>): string {
  const category = typeof rule.category === "string" && rule.category.trim() ? ` in ${rule.category.trim()}` : "";
  if (rule.metric === "demand_event") return "A product of mine has a demand signal: selling faster, searches rising or a trend accelerating";
  if (rule.metric === "rank_event") {
    return `My Amazon ranks move: ${Number(rule.move) || MIN_RANK_MOVE}+ places, into or out of the top 10, or out of the results`;
  }
  if (rule.metric === "price_event") {
    const kinds = Array.isArray(rule.kinds) ? (rule.kinds as string[]).filter((k): k is PriceKind => (PRICE_KINDS as readonly string[]).includes(k)) : [...PRICE_KINDS];
    const parts = (kinds.length > 0 ? kinds : [...PRICE_KINDS]).map((k) => {
      if (k === "undercut") return `a competitor is at least ${Number(rule.undercut_pct) || MIN_UNDERCUT_PCT}% below my price`;
      if (k === "market_moved") return `the typical price moves by at least ${Number(rule.market_moved_pct) || MIN_MOVE_PCT}%`;
      return PRICE_KIND_LABEL[k].replace(/^The /, "the ").replace(/^A /, "a ");
    });
    return `For a product I follow: ${parts.join("; ")}`;
  }
  if (rule.metric === "action") return `A trend${category} is marked ${String(rule.equals ?? "").replace(/_/g, " ")}`;
  if (rule.metric === "opportunity" || "min_opportunity" in rule) {
    const threshold = rule.metric === "opportunity" ? rule.threshold : rule.min_opportunity;
    const atLeast = rule.metric !== "opportunity" || rule.operator === ">=";
    return `A trend${category} has an opportunity score ${atLeast ? "of at least" : "above"} ${String(threshold)}`;
  }
  return "Custom rule";
}
