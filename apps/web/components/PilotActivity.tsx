"use client";

import React, { useEffect, useState } from "react";
import { Activity } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { AdminPilotActivity, getPilotActivity } from "@/lib/api";
import { formatRelativeTime, plural } from "@/lib/utils";

function firstValue(minutes: number | null): string {
  if (minutes === null) return "no analysis finished";
  if (minutes < 90) return `${Math.round(minutes)} min`;
  if (minutes < 60 * 48) return `${(minutes / 60).toFixed(1)} h`;
  return `${Math.round(minutes / 1440)} days`;
}

/** What each client did in the window: the opportunity targets above need opportunities, and while the market has few of those this is the
 *  measure of whether a partner is using the product. Counted from the records their actions already leave; nothing is tracked. */
export function PilotActivity({ token, days }: { token: string; days: number }) {
  const [data, setData] = useState<AdminPilotActivity | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
    getPilotActivity(token, days).then(setData).catch(() => setFailed(true));
  }, [token, days]);

  if (failed) return <GlassCard className="p-5 text-sm text-rose-300">Could not load what the clients did.</GlassCard>;
  if (!data) return null;
  return (
    <GlassCard className="p-0" aria-label="What each client did">
      <div className="flex items-center gap-2 p-5 pb-3 text-xs font-mono text-teal-300">
        <Activity className="h-3.5 w-3.5" />
        <span>WHAT EACH CLIENT DID, LAST {data.window_days} DAYS</span>
      </div>
      {data.organizations.length === 0 ? (
        <p className="px-5 pb-5 text-sm text-white/50">No client organizations yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm text-white/80">
            <thead>
              <tr className="text-[11px] font-mono uppercase tracking-wider text-white/40">
                <th className="px-4 py-2 font-medium">Client</th>
                <th className="px-4 py-2 font-medium">Products</th>
                <th className="px-4 py-2 font-medium">First analysis</th>
                <th className="px-4 py-2 font-medium">Analyses</th>
                <th className="px-4 py-2 font-medium">Prices followed</th>
                <th className="px-4 py-2 font-medium">Changes found</th>
                <th className="px-4 py-2 font-medium">Things they did</th>
                <th className="px-4 py-2 font-medium">Last seen doing something</th>
              </tr>
            </thead>
            <tbody>
              {data.organizations.map((o) => (
                <tr key={o.organization_id} className="border-t border-white/[0.06]">
                  <td className="px-4 py-3 font-semibold text-white">{o.organization_name}</td>
                  <td className="px-4 py-3 font-mono">{o.products}</td>
                  <td className="px-4 py-3 text-xs">{firstValue(o.first_value_minutes)}</td>
                  <td className="px-4 py-3 font-mono">{o.analysis_runs}</td>
                  <td className="px-4 py-3 font-mono">{o.followed_prices}</td>
                  <td className="px-4 py-3 text-xs">
                    {plural(o.price_changes, "price change")}, {plural(o.demand_signals, "demand signal")}
                  </td>
                  <td className="px-4 py-3 font-mono">{o.actions}</td>
                  <td className="px-4 py-3 text-[11px] font-mono text-white/50">{o.last_activity_at ? formatRelativeTime(o.last_activity_at) : "never"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="px-5 py-4 text-[11px] text-white/40 border-t border-white/[0.06]">
        “Things they did” counts a product followed, a price change or demand signal acknowledged, a buy-list line overridden, a research report run and an opportunity
        rated. “First analysis” is the time from the client being created to their first finished analysis. Logging in or looking at a page leaves no record, so a client who
        only reads shows as quiet here: ask them.
      </p>
    </GlassCard>
  );
}
