"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { DataTable, Column } from "@/components/DataTable";
import { BatchAlerts } from "@/components/BatchAlerts";
import { PriceDataTile } from "@/components/PriceDataTile";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { Server, RotateCw, AlertCircle, ShieldCheck } from "lucide-react";
import { useRequireSession } from "@/lib/session";
import {
  ApiError,
  AdminJobStatus,
  AdminLogEntry,
  AdminAuditLog,
  listAdminJobs,
  listAdminLogs,
  listAuditLogs,
  retryAdminJob,
} from "@/lib/api";
import { formatRelativeTime, formatAction } from "@/lib/utils";

// job_runs is shared across services (apps/api and apps/forecasting-engine
// both write into it), and job_name alone doesn't say which service produced
// a row. This is a fixed, hand-maintained list rather than a naming
// convention inference.
const FORECASTING_JOB_NAMES = new Set([
  "category_popularity_rollup",
  "demand_signal_computation",
  "forecast_outcomes_tracking",
  "product_keyword_refresh",
]);
function serviceFor(jobName: string): string {
  return FORECASTING_JOB_NAMES.has(jobName) ? "forecasting-engine" : "api";
}

function jobStatusVariant(status: string | null): StatusVariant {
  if (status === "failed") return "rose";
  if (status === "running") return "amber";
  if (status === "ok" || status === "success") return "emerald";
  return "neutral";
}

export default function AdminMonitoringPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });

  const [jobs, setJobs] = useState<AdminJobStatus[]>([]);
  const [logs, setLogs] = useState<AdminLogEntry[]>([]);
  const [auditLogs, setAuditLogs] = useState<AdminAuditLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingJob, setPendingJob] = useState<string | null>(null);

  const refresh = useCallback(
    async (token: string) => {
      const [jobRows, logRows, auditRows] = await Promise.all([
        listAdminJobs(token),
        listAdminLogs(token),
        listAuditLogs(token),
      ]);
      setJobs(jobRows);
      setLogs(logRows);
      setAuditLogs(auditRows);
    },
    [],
  );

  useEffect(() => {
    if (!ready || !session) return;
    setLoading(true);
    setError(null);
    refresh(session.accessToken)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load job status."))
      .finally(() => setLoading(false));
  }, [ready, session, refresh]);

  if (!ready) return null;

  async function handleRetry(jobName: string) {
    if (!session) return;
    setPendingJob(jobName);
    setError(null);
    try {
      await retryAdminJob(session.accessToken, jobName);
      // The dispatched job runs asynchronously on the real worker — give it
      // a moment before refreshing rather than showing stale status.
      await new Promise((r) => setTimeout(r, 1500));
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dispatch retry.");
    } finally {
      setPendingJob(null);
    }
  }

  const columns: Column<AdminJobStatus>[] = [
    {
      key: "job_name",
      header: "Job",
      sortable: true,
      render: (j) => <span className="font-mono text-xs font-semibold text-white">{j.job_name}</span>,
    },
    {
      key: "service",
      header: "Service",
      render: (j) => (
        <span className="text-xs font-mono px-2 py-0.5 rounded bg-white/[0.04] text-white/70">
          {serviceFor(j.job_name)}
        </span>
      ),
    },
    {
      key: "started_at",
      header: "Last Run",
      sortable: true,
      render: (j) => <span className="font-mono text-xs text-white/50">{formatRelativeTime(j.started_at)}</span>,
    },
    {
      key: "expected",
      header: "Runs",
      render: (j) => (
        <span className="font-mono text-xs text-white/50">
          {j.expected ?? "on demand"}
          {j.overdue && <span className="ml-2 rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-200">overdue</span>}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      sortable: true,
      render: (j) => <StatusBadge label={j.status ? j.status.toUpperCase() : "—"} variant={jobStatusVariant(j.status)} />,
    },
    {
      key: "duration_seconds",
      header: "Duration",
      sortable: true,
      render: (j) => (
        <span className="font-mono text-xs text-white/80">
          {j.duration_seconds !== null ? `${j.duration_seconds.toFixed(1)}s` : "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      render: (j) => (
        <button
          onClick={(e) => {
            e.stopPropagation();
            handleRetry(j.job_name);
          }}
          disabled={pendingJob === j.job_name}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/[0.04] border border-white/[0.08] text-white/80 hover:bg-white/[0.08] hover:text-white text-xs font-semibold transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
        >
          <RotateCw className={`h-3.5 w-3.5 ${pendingJob === j.job_name ? "animate-spin" : ""}`} />
          <span>{pendingJob === j.job_name ? "Retrying..." : "Retry"}</span>
        </button>
      ),
    },
  ];

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Server className="h-3.5 w-3.5" />
            <span>DISTRIBUTED TASK BROKER</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
            Queue Telemetry & Monitoring
          </h1>
          <p className="text-xs text-white/50">
            Job execution status across apps/api and apps/forecasting-engine, recent failures, and the immutable
            admin audit trail.
          </p>
        </div>

        {session && <BatchAlerts token={session.accessToken} />}
        {session && <PriceDataTile token={session.accessToken} />}

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {loading ? (
          <GlassCard className="p-8 animate-pulse">
            <div className="space-y-3">
              {Array.from({ length: 4 }).map((_, idx) => (
                <div key={idx} className="h-10 rounded-lg bg-white/[0.04]" />
              ))}
            </div>
          </GlassCard>
        ) : (
          <DataTable columns={columns} data={jobs} searchPlaceholder="Search jobs..." searchKey="job_name" emptyMessage="No jobs have run yet." />
        )}

        {/* Error log panel */}
        <GlassCard className="p-6 space-y-4">
          <div className="flex items-center gap-2 text-xs font-mono text-rose-400">
            <AlertCircle className="h-3.5 w-3.5" />
            <span>ERROR PANEL</span>
          </div>
          {loading ? (
            <div className="space-y-2 animate-pulse">
              <div className="h-12 rounded-lg bg-white/[0.04]" />
              <div className="h-12 rounded-lg bg-white/[0.04]" />
            </div>
          ) : logs.length === 0 ? (
            <p className="text-sm text-white/40">No failed runs recorded.</p>
          ) : (
            <ul className="space-y-3">
              {logs.map((l) => (
                <li key={l.id} className="text-xs border-b border-white/[0.06] pb-3 last:border-0 last:pb-0">
                  <p className="font-medium text-white/80">
                    <span className="font-mono">{l.job_name}</span>
                    <span className="text-white/40"> — {formatRelativeTime(l.started_at)}</span>
                  </p>
                  <pre className="mt-1.5 max-h-32 overflow-y-auto whitespace-pre-wrap rounded-lg bg-black/30 border border-white/[0.06] p-2.5 text-rose-300/90 font-mono text-[11px]">
                    {l.error_message ?? "(no error message recorded)"}
                  </pre>
                </li>
              ))}
            </ul>
          )}
        </GlassCard>

        {/* Read-only audit log panel */}
        <GlassCard className="p-6 space-y-4">
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>AUDIT LOG</span>
          </div>
          <p className="text-xs text-white/40 -mt-2">
            Logged immutably — read-only here on purpose; no edit or delete action exists for this table.
          </p>
          {loading ? (
            <div className="space-y-2 animate-pulse">
              <div className="h-8 rounded-lg bg-white/[0.04]" />
              <div className="h-8 rounded-lg bg-white/[0.04]" />
              <div className="h-8 rounded-lg bg-white/[0.04]" />
            </div>
          ) : auditLogs.length === 0 ? (
            <p className="text-sm text-white/40">No admin actions recorded yet.</p>
          ) : (
            <ul className="space-y-1.5 max-h-96 overflow-y-auto">
              {auditLogs.map((a) => (
                <li
                  key={a.id}
                  className="flex items-center justify-between gap-4 text-xs py-1.5 border-b border-white/[0.04] last:border-0"
                >
                  <span className="truncate">
                    <span className="font-medium text-white/80">{formatAction(a.action)}</span>
                    <span className="text-white/40"> — {a.entity_type}</span>
                    {a.details_json && Object.keys(a.details_json).length > 0 && (
                      <span className="text-white/30 font-mono">
                        {" "}
                        ({Object.entries(a.details_json).map(([k, v]) => `${k}=${v}`).join(", ")})
                      </span>
                    )}
                  </span>
                  <span className="shrink-0 text-white/40 font-mono">{formatRelativeTime(a.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </GlassCard>
      </div>
    </AppShell>
  );
}
