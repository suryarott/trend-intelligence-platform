"use client";

import React, { useState } from "react";
import { Loader2 } from "lucide-react";
import { GlassCard } from "./GlassCard";
import { ApiError, BudgetPlan, getBudgetPlan } from "@/lib/api";
import { formatCurrency, plural } from "@/lib/utils";

const num = (v: number) => Math.round(v).toLocaleString("en-US");

/** "I have ₹5L, what should I buy": the Buy List cut down to an amount, most urgent first. Advisory only. */
export function BudgetPlanner({ token }: { token: string }) {
  const [amount, setAmount] = useState("");
  const [plan, setPlan] = useState<BudgetPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const parsed = Number(amount);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setError("Enter an amount above zero.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setPlan(await getBudgetPlan(token, parsed));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not plan this budget.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <GlassCard className="p-4 space-y-3">
      <div>
        <h3 className="text-sm font-semibold text-white">Plan to a budget</h3>
        <p className="text-[11px] text-white/40">
          Enter what you have to spend. The most urgent orders come first; one that does not fit whole is cut to what the budget buys, in
          multiples of the supplier&apos;s minimum order.
        </p>
      </div>
      <form onSubmit={submit} className="flex flex-wrap items-center gap-2 text-xs">
        <label className="flex items-center gap-2 text-white/60">
          Budget
          <input type="number" min={1} step="any" value={amount} onChange={(e) => setAmount(e.target.value)} aria-label="Budget"
            className="w-40 rounded-lg bg-white/[0.04] border border-white/[0.1] px-3 py-1.5 text-sm text-white" />
        </label>
        <button type="submit" disabled={busy || amount === ""}
          className="flex items-center gap-2 rounded-lg border border-teal-400/30 px-3 py-1.5 text-teal-200 hover:text-white disabled:opacity-50">
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Plan
        </button>
      </form>
      {error && <p className="text-xs text-rose-400">{error}</p>}
      {plan && <BudgetPlanResult plan={plan} />}
    </GlassCard>
  );
}

/** "Spend ₹4,98,000 of ₹5,00,000. ₹2,000 left. ₹1,20,000 of orders wait." */
export function budgetSummary(plan: BudgetPlan): string {
  const money = (v: number) => formatCurrency(v, plan.currency);
  const { budget, spent, left, deferred_value } = plan.totals;
  const waits = deferred_value > 0 ? ` ${money(deferred_value)} of orders wait.` : "";
  return `Spend ${money(spent)} of ${money(budget)}. ${money(left)} left.${waits}`;
}

function BudgetPlanResult({ plan }: { plan: BudgetPlan }) {
  return (
    <div className="space-y-2 text-xs">
      <p className="font-medium text-white">{budgetSummary(plan)}</p>
      {plan.bought.length === 0 ? (
        <p className="text-white/50">Nothing on the list fits this budget.</p>
      ) : (
        <ul className="divide-y divide-white/[0.05]">
          {plan.bought.map((b) => (
            <li key={b.product_id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <span>
                <span className="text-white">{b.product_name}</span>
                {b.supplier && <span className="text-white/40"> from {b.supplier}</span>}
              </span>
              <span className="text-white/70">
                {num(b.budget_qty)} units{b.cut && <span className="text-amber-300"> (of {num(b.order_qty)})</span>}: {formatCurrency(b.budget_value, plan.currency)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {plan.deferred.length > 0 && (
        <p className="text-white/50">Waits for the next budget: {plan.deferred.map((d) => d.product_name).join(", ")}.</p>
      )}
      {plan.unpriced.length > 0 && (
        <p className="text-amber-300">
          {plural(plan.unpriced.length, "order")} with no unit cost could not be planned: {plan.unpriced.map((u) => u.product_name).join(", ")}. Add their costs to include them.
        </p>
      )}
    </div>
  );
}
