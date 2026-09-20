"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { DataTable, Column } from "@/components/DataTable";
import { AlertTriangle, LineChart } from "lucide-react";
import { AdminDataSufficiencyRow, ApiError, listDataSufficiency } from "@/lib/api";
import { useRequireSession } from "@/lib/session";

/** Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — the Admin panel Sprint
 * 13's data-sufficiency tracking feeds: per org, how many weeks of sales
 * history exist and whether apps/forecasting-engine's forecast_outcomes
 * job has started logging predicted-vs-actual pairs for it. This is a
 * human-in-the-loop signal, not an automated gate (same BR-010 principle
 * as scoring-rule changes) — a Platform Admin looks at this to decide
 * when a pilot org is ready for Sprint 16's model-training step, nothing
 * here auto-advances anything.
 */
export default function AdminDataSufficiencyPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const [rows, setRows] = useState<AdminDataSufficiencyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !session) return;
    listDataSufficiency(session.accessToken)
      .then(setRows)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load data-sufficiency status"))
      .finally(() => setLoading(false));
  }, [ready, session]);

  if (!ready) return null;

  const sufficientCount = rows.filter((r) => r.sufficient).length;
  const trackingActiveCount = rows.filter((r) => r.forecast_outcomes_active).length;

  const columns: Column<AdminDataSufficiencyRow>[] = [
    {
      key: "organization_name",
      header: "Organization",
      sortable: true,
      render: (r) => <span className="font-semibold text-sm text-white">{r.organization_name}</span>,
    },
    {
      key: "weeks_of_history",
      header: "Weeks of History",
      sortable: true,
      render: (r) => <span className="font-mono text-sm text-white/80">{r.weeks_of_history.toFixed(1)}</span>,
    },
    {
      key: "sufficient",
      header: "Sufficient",
      sortable: true,
      render: (r) =>
        r.sufficient ? (
          <StatusBadge label="Sufficient" variant="emerald" />
        ) : (
          <StatusBadge label="Below threshold" variant="neutral" />
        ),
    },
    {
      key: "forecast_outcomes_active",
      header: "Outcome Tracking",
      sortable: true,
      render: (r) =>
        r.forecast_outcomes_active ? (
          <StatusBadge label="Active" variant="teal" pulse />
        ) : (
          <StatusBadge label="Not started" variant="neutral" />
        ),
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <LineChart className="h-3.5 w-3.5" />
            <span>FORECASTING READINESS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Data Sufficiency</h1>
          <p className="text-xs text-white/50">
            Weeks of sales history per org, and whether forecast-outcome tracking has started.
          </p>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
            <AlertTriangle className="h-4 w-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <div className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="h-20 rounded-2xl bg-white/[0.04] animate-pulse" />
              ))}
            </div>
            <div className="h-64 rounded-2xl bg-white/[0.04] animate-pulse" />
          </div>
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <GlassCard className="p-5">
                <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">Organizations</p>
                <p className="mt-1 text-2xl font-extrabold text-white">{rows.length}</p>
              </GlassCard>
              <GlassCard variant="glow" className="p-5">
                <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">Past 8-Week Threshold</p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-400">
                  {sufficientCount} <span className="text-sm font-medium text-white/40">/ {rows.length}</span>
                </p>
              </GlassCard>
              <GlassCard className="p-5">
                <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">Outcome Tracking Active</p>
                <p className="mt-1 text-2xl font-extrabold text-teal-400">
                  {trackingActiveCount} <span className="text-sm font-medium text-white/40">/ {rows.length}</span>
                </p>
              </GlassCard>
            </div>

            <DataTable
              columns={columns}
              data={rows}
              searchable
              searchKey="organization_name"
              searchPlaceholder="Search organizations..."
              pageSize={10}
              emptyMessage="No organizations with sales history yet."
            />

            <GlassCard className="p-4 text-xs text-white/40">
              8 weeks is docs/FORECASTING_ENGINE_PLAN.md §3.2&apos;s own starting threshold — flagged there (§6) as
              an open item pending a real statistical basis, not a number either side of this pipeline treats as
              settled.
            </GlassCard>
          </>
        )}
      </div>
    </AppShell>
  );
}
