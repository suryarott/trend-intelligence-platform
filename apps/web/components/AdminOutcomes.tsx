"use client";

import React, { useEffect, useState } from "react";
import { GlassCard } from "./GlassCard";
import { AdminOutcomes as AdminOutcomesData, ApiError, getAdminOutcomes } from "@/lib/api";
import { plural } from "@/lib/utils";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);

/** How the forecasts and restock recommendations have done across all clients, from the outcome ledger: pooled, per client, and
 *  split by forecast-code version and scoring-rules version, so a change (such as publishing rules v3.1) can be judged on real
 *  outcomes. Definitions: apps/api/app/outcomes.py and app/routers/admin_outcomes.py. */
export function AdminOutcomes({ token }: { token: string }) {
  const [data, setData] = useState<AdminOutcomesData | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getAdminOutcomes(token)
      .then(setData)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load the outcomes report."));
  }, [token]);

  if (error) return <GlassCard className="p-4 text-xs text-rose-300">{error}</GlassCard>;
  if (!data) return <div className="h-40 rounded-2xl bg-white/[0.04] animate-pulse" />;

  const f = data.forecasts;
  const r = data.recommendations;
  const nothing = f.scored_weeks === 0 && r.scored === 0;

  return (
    <GlassCard className="p-5 space-y-4">
      <div>
        <p className="text-sm font-semibold text-white">Forecast and recommendation outcomes</p>
        <p className="text-xs text-white/50">
          What we actually said each Monday, scored once the weeks have passed (last {data.window_weeks} weeks for forecasts, a year for recommendations). Never revised.
        </p>
      </div>

      {nothing ? (
        <p className="text-xs text-white/50">
          Nothing scored yet. Forecast weeks score about two weeks after the first Monday run; restock recommendations once the days their order had to cover are over
          (about three months).
        </p>
      ) : (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div>
              <span className="block text-white/30">Forecast weeks scored</span>
              <span className="text-lg font-bold text-white">{f.scored_weeks.toLocaleString("en-US")}</span>
            </div>
            <div>
              <span className="block text-white/30">Typical miss (plain average)</span>
              <span className="text-lg font-bold text-white">
                {pct(f.wmape)} <span className="text-sm font-medium text-white/40">({pct(f.naive_wmape)})</span>
              </span>
            </div>
            <div>
              <span className="block text-white/30">Range held (target {pct(f.range_target)})</span>
              <span className="text-lg font-bold text-white">{pct(f.range_coverage)}</span>
            </div>
            <div>
              <span className="block text-white/30">Recommendations about right</span>
              <span className="text-lg font-bold text-white">
                {pct(r.pct_right)} <span className="text-sm font-medium text-white/40">of {plural(r.scored - r.unclear, "judged", "judged")}</span>
              </span>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wider text-white/40">
                  <th className="py-2 font-medium">Organization</th>
                  <th className="py-2 font-medium text-right">Weeks scored</th>
                  <th className="py-2 font-medium text-right">Typical miss</th>
                  <th className="py-2 font-medium text-right">Plain average</th>
                  <th className="py-2 font-medium text-right">Range held</th>
                  <th className="py-2 font-medium text-right">Recs scored</th>
                  <th className="py-2 font-medium text-right">About right</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05] text-white/80">
                {data.organizations.map((o) => (
                  <tr key={o.organization_id}>
                    <td className="py-2">{o.organization_name}</td>
                    <td className="py-2 text-right tabular-nums">{o.forecast_weeks_scored}</td>
                    <td className="py-2 text-right tabular-nums">{pct(o.wmape)}</td>
                    <td className="py-2 text-right tabular-nums">{pct(o.naive_wmape)}</td>
                    <td className="py-2 text-right tabular-nums">{pct(o.range_coverage)}</td>
                    <td className="py-2 text-right tabular-nums">{o.recommendations_scored}</td>
                    <td className="py-2 text-right tabular-nums">{pct(o.pct_right)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="grid gap-4 md:grid-cols-2 text-xs text-white/70">
            <div className="space-y-1">
              <p className="font-semibold text-white">By forecast code version</p>
              {data.by_engine_version.map((v) => (
                <p key={v.engine_version}>
                  {v.engine_version}: typical miss {pct(v.wmape)} against {pct(v.naive_wmape)} for the plain average, range held {pct(v.range_coverage)} ({v.scored} weeks)
                </p>
              ))}
            </div>
            <div className="space-y-1">
              <p className="font-semibold text-white">By scoring rules version</p>
              {data.by_rules_version.length === 0 && <p className="text-white/40">No recommendations scored yet.</p>}
              {data.by_rules_version.map((v) => (
                <p key={v.rules_version}>
                  {v.rules_version}: {pct(v.pct_right)} about right ({v.scored} scored), short {v.units_short.toLocaleString("en-US")} units, over {v.units_over.toLocaleString("en-US")}
                </p>
              ))}
              <p className="text-[11px] text-white/40">Compare v3 with v3.1 here before publishing v3.1.</p>
            </div>
          </div>
        </>
      )}
    </GlassCard>
  );
}
