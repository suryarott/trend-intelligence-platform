"use client";

import React, { useEffect, useState } from "react";
import { GlassCard } from "./GlassCard";
import { ApiError, MonthlyResult, MonthlyResults, getMonthlyResults } from "@/lib/api";
import { formatCurrency, plural } from "@/lib/utils";

/** "2026-10" → "October 2026". */
export function monthLabel(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) throw new Error(`Not a YYYY-MM month: ${month}`);
  return new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 1)).toLocaleString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** "$1,240.00 of extra stock sold down" or, with no unit cost on any of them, "extra stock sold down on 3 products". */
function deadStockPhrase(m: MonthlyResult, currency: string): string {
  if (m.dead_stock_value === null) return `extra stock sold down on ${plural(m.dead_stock_reduced, "product")}`;
  const unvalued = m.dead_stock_unvalued > 0 ? ` (${plural(m.dead_stock_unvalued, "more product")} without a unit cost)` : "";
  return `${formatCurrency(m.dead_stock_value, currency)} of extra stock sold down${unvalued}`;
}

/** The month's summary line: "October 2026: 3 stockouts avoided, $1,240.00 of extra stock sold down." */
export function monthSentence(m: MonthlyResult, currency: string): string {
  const parts: string[] = [];
  if (m.stockouts_avoided > 0) parts.push(plural(m.stockouts_avoided, "stockout") + " avoided");
  if (m.dead_stock_reduced > 0) parts.push(deadStockPhrase(m, currency));
  if (parts.length > 0) return `${monthLabel(m.month)}: ${parts.join(", ")}.`;
  if (m.stockout_warnings_judged + m.overstock_warnings_judged === 0) return `${monthLabel(m.month)}: too recent to judge yet.`;
  return `${monthLabel(m.month)}: no stockouts avoided or extra stock sold down.`;
}

/** How the month's warnings came out: "Running out: 4 warnings, 1 avoided with an order, 1 ran out, 2 too recent to judge." */
export function warningDetail(m: MonthlyResult): string[] {
  const lines: string[] = [];
  if (m.stockout_warnings > 0) {
    const waiting = m.stockout_warnings - m.stockout_warnings_judged;
    lines.push(`Running out: ${plural(m.stockout_warnings, "warning")}, ${m.stockouts_avoided} avoided with an order, ${m.ran_out} ran out` +
      (waiting > 0 ? `, ${waiting} too recent to judge.` : "."));
  }
  if (m.overstock_warnings > 0) {
    const waiting = m.overstock_warnings - m.overstock_warnings_judged;
    lines.push(`Too much stock: ${plural(m.overstock_warnings, "warning")}, ${m.dead_stock_reduced} sold down without a new order` +
      (waiting > 0 ? `, ${waiting} too recent to judge.` : "."));
  }
  return lines;
}

/** Month by month, what the running-out and too-much-stock warnings were worth. Read-only. */
export function ResultsPanel({ token }: { token: string }) {
  const [data, setData] = useState<MonthlyResults | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getMonthlyResults(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load your results."));
  }, [token]);

  if (error) return <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;

  return (
    <GlassCard variant="glow" className="p-5 space-y-3">
      <p className="text-sm font-semibold text-white">Month by month</p>
      <p className="text-xs text-white/50">
        A stockout counts as avoided when we warned a product would run out, you placed an order within its lead time, and it did not run out. Extra stock
        counts as sold down when we warned of too much stock, no new order was placed, and at least half the extra sold. Each warning counts in the month it
        was raised, once the result is known.
      </p>
      {data.months.length === 0 ? (
        <p className="text-xs text-white/50">No running-out or too-much-stock warnings in the last six months yet.</p>
      ) : (
        <ul className="space-y-3">
          {data.months.map((m) => (
            <li key={m.month} className="rounded-xl bg-white/[0.03] border border-white/[0.06] p-4 space-y-1">
              <p className="text-sm text-white/90">{monthSentence(m, data.currency)}</p>
              {warningDetail(m).map((line) => (
                <p key={line} className="text-xs text-white/50">{line}</p>
              ))}
            </li>
          ))}
        </ul>
      )}
    </GlassCard>
  );
}
