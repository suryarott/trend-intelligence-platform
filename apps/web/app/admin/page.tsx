"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { KPICard } from "@/components/KPICard";
import { useRequireSession } from "@/lib/session";
import { ApiError, AdminOverview, getAdminOverview } from "@/lib/api";
import {
  Settings,
  Layers,
  ShieldAlert,
  Building2,
  Sliders,
  Activity,
  ArrowRight,
  Radio,
} from "lucide-react";

export default function AdminOverviewPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });

  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const data = await getAdminOverview(session.accessToken);
      setOverview(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load platform overview.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!ready || !session) return;
    loadOverview();
  }, [ready, session, loadOverview]);

  if (!ready) return null;

  const signalSparkline = overview?.signal_volume_last_7d.map((d) => d.count);

  return (
    <AppShell>
      <div className="space-y-8 animate-fade-in pb-12">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Settings className="h-3.5 w-3.5" />
              <span>PLATFORM ADMINISTRATION CONSOLE</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Platform Administration
            </h1>
            <p className="text-xs text-white/50">
              System health, multi-tenant organizations, scoring algorithms, and autonomous ingestion controls.
            </p>
          </div>
        </div>

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {/* Admin KPI Quick Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {loading ? (
            Array.from({ length: 4 }).map((_, idx) => (
              <GlassCard key={idx} className="p-5 h-[132px] animate-pulse">
                <div className="h-3 w-24 rounded bg-white/[0.06] mb-3" />
                <div className="h-7 w-16 rounded bg-white/[0.08]" />
              </GlassCard>
            ))
          ) : (
            <>
              <KPICard
                title="Active Clients"
                href="/admin/clients"
                value={overview ? overview.active_clients : "—"}
                subtitle="Organizations currently active"
                icon={<Building2 className="h-5 w-5 text-indigo-400" />}
              />
              <KPICard
                title="Trends Tracked"
                href="/admin/trends"
                value={overview ? overview.trends_tracked : "—"}
                subtitle={overview ? `${overview.trends_multi_source} from 2+ sources · signal volume, last 7 days` : "Signal volume, last 7 days"}
                sparklineData={signalSparkline && signalSparkline.length > 1 ? signalSparkline : undefined}
                icon={<Layers className="h-5 w-5 text-teal-400" />}
              />
              <KPICard
                title="Jobs Failing"
                href="/admin/monitoring"
                value={overview ? overview.jobs_failing : "—"}
                subtitle={overview && overview.jobs_failing > 0 ? "Needs attention" : "All jobs healthy"}
                icon={<ShieldAlert className={`h-5 w-5 ${overview && overview.jobs_failing > 0 ? "text-rose-400" : "text-emerald-400"}`} />}
              />
              <KPICard
                title="Avg Score Latency"
                href="/admin/monitoring"
                value={overview && overview.avg_score_latency_seconds !== null ? `${overview.avg_score_latency_seconds.toFixed(2)}s` : "—"}
                subtitle="Trend relevance scoring"
                icon={<Activity className="h-5 w-5 text-emerald-400" />}
              />
            </>
          )}
        </div>

        {/* Navigation Cards Grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          <GlassCard hoverEffect className="p-6 flex flex-col justify-between space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="p-3 rounded-xl bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
                  <Building2 className="h-6 w-6" />
                </div>
                <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-300">
                  Tenants
                </span>
              </div>
              <h3 className="font-bold text-base text-white">Organizations</h3>
              <p className="text-xs text-white/60">
                Review client workspaces, onboarding health, and suspend or reactivate tenant access.
              </p>
            </div>
            <Link
              href="/admin/clients"
              className="flex items-center gap-1.5 text-xs text-indigo-400 font-medium hover:text-indigo-300 pt-2 border-t border-white/[0.06]"
            >
              <span>Manage Organizations</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </GlassCard>

          <GlassCard hoverEffect className="p-6 flex flex-col justify-between space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="p-3 rounded-xl bg-teal-500/10 text-teal-400 border border-teal-500/20">
                  <Radio className="h-6 w-6" />
                </div>
                <span className="text-[10px] font-mono font-bold px-2 py-0.5 rounded bg-teal-500/20 text-teal-300">
                  Ingestion
                </span>
              </div>
              <h3 className="font-bold text-base text-white">Ingestion Sources</h3>
              <p className="text-xs text-white/60">
                Enable, disable, and retry external signal harvesters and monitor failure rates.
              </p>
            </div>
            <Link
              href="/admin/sources"
              className="flex items-center gap-1.5 text-xs text-teal-400 font-medium hover:text-teal-300 pt-2 border-t border-white/[0.06]"
            >
              <span>Manage Sources</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </GlassCard>

          <GlassCard hoverEffect className="p-6 flex flex-col justify-between space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="p-3 rounded-xl bg-cyan-500/10 text-cyan-400 border border-cyan-500/20">
                  <Sliders className="h-6 w-6" />
                </div>
              </div>
              <h3 className="font-bold text-base text-white">Scoring Rules Simulator</h3>
              <p className="text-xs text-white/60">
                Adjust multi-factor scoring weights for velocity, sentiment, volume, and margin thresholds.
              </p>
            </div>
            <Link
              href="/admin/scoring-rules"
              className="flex items-center gap-1.5 text-xs text-cyan-400 font-medium hover:text-cyan-300 pt-2 border-t border-white/[0.06]"
            >
              <span>Simulate Scoring Weights</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </GlassCard>

          <GlassCard hoverEffect className="p-6 flex flex-col justify-between space-y-4">
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="p-3 rounded-xl bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                  <Activity className="h-6 w-6" />
                </div>
              </div>
              <h3 className="font-bold text-base text-white">Queue Telemetry & Logs</h3>
              <p className="text-xs text-white/60">
                Celery job status, error logs, retry failed jobs, and view immutable audit events.
              </p>
            </div>
            <Link
              href="/admin/monitoring"
              className="flex items-center gap-1.5 text-xs text-emerald-400 font-medium hover:text-emerald-300 pt-2 border-t border-white/[0.06]"
            >
              <span>Open Queue Telemetry</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </GlassCard>
        </div>
      </div>
    </AppShell>
  );
}
