"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { AccuracyRecordCard } from "@/components/AccuracyRecordCard";
import { StatusBadge } from "@/components/StatusBadge";
import { DataTable, Column } from "@/components/DataTable";
import { AdminOutcomes } from "@/components/AdminOutcomes";
import { PilotActivity } from "@/components/PilotActivity";
import { AlertTriangle, Target } from "lucide-react";
import { AdminPilotMetrics, AdminPilotMetricsRow, ApiError, getPilotMetrics } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { share } from "@/lib/utils";

const WINDOWS = [7, 14, 30, 90];


function TargetBadge({ met }: { met: boolean | null }) {
  if (met === null) return <StatusBadge label="No data" variant="neutral" />;
  return met ? <StatusBadge label="On target" variant="emerald" /> : <StatusBadge label="Below target" variant="amber" />;
}

/** The pilot's two success targets, per client org (docs/PILOT_RUNBOOK.md):
 * Precision@10 from clients' accurate/inaccurate ratings on their top-10
 * opportunities, and adoption (share of surfaced opportunities acted on).
 * Definitions live in apps/api/app/routers/admin_pilot_metrics.py.
 */
export default function AdminPilotMetricsPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const [days, setDays] = useState(14);
  const [report, setReport] = useState<AdminPilotMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !session) return;
    setLoading(true);
    setError(null);
    getPilotMetrics(session.accessToken, days)
      .then(setReport)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load pilot metrics"))
      .finally(() => setLoading(false));
  }, [ready, session, days]);

  if (!ready) return null;

  const rows = report?.organizations ?? [];
  const withRatings = rows.filter((r) => r.precision_at_10 !== null);
  const withSurfaced = rows.filter((r) => r.adoption_rate !== null);

  const columns: Column<AdminPilotMetricsRow>[] = [
    {
      key: "organization_name",
      header: "Organization",
      sortable: true,
      render: (r) => <span className="font-semibold text-sm text-white">{r.organization_name}</span>,
    },
    {
      key: "precision_at_10",
      header: "Precision@10",
      sortable: true,
      render: (r) => (
        <div className="flex items-center gap-2">
          <span className="font-mono text-sm text-white/80">{share(r.precision_at_10)}</span>
          <span className="text-[11px] text-white/40">
            {r.top10_accurate}/{r.top10_rated} rated
          </span>
        </div>
      ),
    },
    {
      key: "meets_precision_target",
      header: "Precision target",
      render: (r) => <TargetBadge met={r.meets_precision_target} />,
    },
    {
      key: "adoption_rate",
      header: "Adoption",
      sortable: true,
      render: (r) => (
        <div className="flex items-center gap-2">
          <span className="font-mono text-sm text-white/80">{share(r.adoption_rate)}</span>
          <span className="text-[11px] text-white/40">
            {r.acted}/{r.surfaced} acted
          </span>
        </div>
      ),
    },
    {
      key: "meets_adoption_target",
      header: "Adoption target",
      render: (r) => <TargetBadge met={r.meets_adoption_target} />,
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Target className="h-3.5 w-3.5" />
              <span>PILOT SUCCESS</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">Pilot Metrics</h1>
            <p className="text-xs text-white/50">
              Precision@10 from client ratings, and adoption of surfaced opportunities, per organization.
            </p>
          </div>
          <div className="flex gap-1 rounded-xl border border-white/[0.08] bg-white/[0.02] p-1">
            {WINDOWS.map((w) => (
              <button
                key={w}
                onClick={() => setDays(w)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  days === w ? "bg-teal-500/20 text-teal-300" : "text-white/50 hover:text-white"
                }`}
              >
                {w}d
              </button>
            ))}
          </div>
        </div>

        {session && <AccuracyRecordCard token={session.accessToken} />}

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
            <AlertTriangle className="h-4 w-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading || !report ? (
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
                <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">
                  Precision@10 on target (≥{share(report.precision_target)})
                </p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-400">
                  {withRatings.filter((r) => r.meets_precision_target).length}{" "}
                  <span className="text-sm font-medium text-white/40">/ {withRatings.length} with ratings</span>
                </p>
              </GlassCard>
              <GlassCard className="p-5">
                <p className="text-[11px] font-mono uppercase tracking-wider text-white/40">
                  Adoption on target (≥{share(report.adoption_target)})
                </p>
                <p className="mt-1 text-2xl font-extrabold text-teal-400">
                  {withSurfaced.filter((r) => r.meets_adoption_target).length}{" "}
                  <span className="text-sm font-medium text-white/40">/ {withSurfaced.length} with opportunities</span>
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
              emptyMessage="No client organizations yet."
            />

            {session && <PilotActivity token={session.accessToken} days={days} />}

            {session && <AdminOutcomes token={session.accessToken} />}

            <GlassCard className="p-4 text-xs text-white/40 space-y-1">
              <p>
                Window: opportunities surfaced in the last {report.window_days} days. Top 10 is ranked by Opportunity
                score the way the dashboard ranks it, and still includes items the client has since acted on or
                dismissed.
              </p>
              <p>
                Precision counts only rated items, so check the &quot;rated&quot; count: 2 of 2 is thin evidence.
                Ratings come from the accurate/inaccurate buttons on each opportunity.
              </p>
            </GlassCard>
          </>
        )}
      </div>
    </AppShell>
  );
}
