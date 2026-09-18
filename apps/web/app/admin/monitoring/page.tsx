"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AdminNav } from "@/components/AdminNav";
import { AdminAuditLog, AdminJobStatus, AdminLogEntry, listAdminJobs, listAdminLogs, listAuditLogs, retryAdminJob } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { buttonSecondary, card } from "@/lib/styles";

const ADMIN_ROLES = new Set(["super_admin", "platform_admin"]);
const STATUS_COLOR: Record<string, string> = {
  ok: "bg-green-100 text-green-800",
  failed: "bg-red-100 text-red-800",
  running: "bg-amber-100 text-amber-800",
};

// Sprint 14 — job_runs is shared across services (apps/api's own
// app/jobs.py::track_job() and apps/forecasting-engine's near-duplicate
// both write into it), so a job_name alone doesn't say which service it
// came from. This is a fixed, hand-maintained list rather than a job_name
// prefix convention — there isn't one — same "no clever inference"
// choice as everywhere else a mapping like this exists in this codebase.
const FORECASTING_JOB_NAMES = new Set(["category_popularity_rollup", "demand_signal_computation", "forecast_outcomes_tracking"]);
function serviceFor(jobName: string): string {
  return FORECASTING_JOB_NAMES.has(jobName) ? "forecasting-engine" : "api";
}

/** §27.23 Admin Monitoring — "Job | Last Run | Status | Duration |
 * Actions", [Retry][Logs], "ERROR panel: stack trace excerpt".
 *
 * Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — also shows
 * apps/forecasting-engine's own job runs, distinguished by the Service
 * column below; no other change needed here since both services write
 * into the same job_runs table (GET /admin/jobs already returns one row
 * per job_name regardless of which service produced it). */
export default function AdminMonitoringPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [jobs, setJobs] = useState<AdminJobStatus[]>([]);
  const [logs, setLogs] = useState<AdminLogEntry[]>([]);
  const [auditLogs, setAuditLogs] = useState<AdminAuditLog[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingJob, setPendingJob] = useState<string | null>(null);

  async function refresh(token: string) {
    const [jobRows, logRows, auditRows] = await Promise.all([listAdminJobs(token), listAdminLogs(token), listAuditLogs(token)]);
    setJobs(jobRows);
    setLogs(logRows);
    setAuditLogs(auditRows);
  }

  useEffect(() => {
    const s = getSession();
    if (!s || !ADMIN_ROLES.has(s.role)) {
      router.push("/admin/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load job status"))
      .finally(() => setLoading(false));
  }, [router]);

  async function handleRetry(jobName: string) {
    if (!session) return;
    setPendingJob(jobName);
    setError(null);
    try {
      await retryAdminJob(session.accessToken, jobName);
      // The dispatched job runs asynchronously on the real worker — give
      // it a moment before refreshing rather than showing stale status.
      await new Promise((r) => setTimeout(r, 1500));
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to dispatch retry");
    } finally {
      setPendingJob(null);
    }
  }

  if (!session) return null;

  return (
    <main>
      <AdminNav />
      <div className="mx-auto max-w-4xl px-6 py-10">
        <h1 className="text-2xl font-semibold">Jobs &amp; Logs</h1>

        {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

        <div className="mt-6 overflow-x-auto rounded-lg border border-neutral-200 bg-white">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="border-b border-neutral-200 bg-neutral-50 text-neutral-500">
              <tr>
                <th className="px-4 py-2 font-medium">Job</th>
                <th className="px-4 py-2 font-medium">Service</th>
                <th className="px-4 py-2 font-medium">Last Run</th>
                <th className="px-4 py-2 font-medium">Status</th>
                <th className="px-4 py-2 font-medium">Duration</th>
                <th className="px-4 py-2 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={6} className="px-4 py-6 text-center text-neutral-400">
                    Loading...
                  </td>
                </tr>
              ) : jobs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-6 text-center text-neutral-500">
                    No jobs have run yet.
                  </td>
                </tr>
              ) : (
                jobs.map((j) => (
                  <tr key={j.job_name} className="border-b border-neutral-100 last:border-0">
                    <td className="px-4 py-2 font-medium">{j.job_name}</td>
                    <td className="px-4 py-2 text-neutral-500">{serviceFor(j.job_name)}</td>
                    <td className="px-4 py-2 text-neutral-600">
                      {j.started_at ? new Date(j.started_at).toLocaleString() : "—"}
                    </td>
                    <td className="px-4 py-2">
                      <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLOR[j.status ?? ""] ?? "bg-neutral-100"}`}>
                        {j.status === "failed" ? "FAILED !" : j.status?.toUpperCase() ?? "—"}
                      </span>
                    </td>
                    <td className="px-4 py-2 text-neutral-600">
                      {j.duration_seconds !== null ? `${j.duration_seconds.toFixed(1)}s` : "—"}
                    </td>
                    <td className="px-4 py-2">
                      <button
                        className={buttonSecondary}
                        disabled={pendingJob === j.job_name}
                        onClick={() => handleRetry(j.job_name)}
                      >
                        {pendingJob === j.job_name ? "Retrying..." : "Retry"}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className={`${card} mt-6`}>
          <p className="text-sm font-medium text-neutral-700">Error panel</p>
          {logs.length === 0 ? (
            <p className="mt-2 text-sm text-neutral-500">No failed runs recorded.</p>
          ) : (
            <ul className="mt-2 space-y-3">
              {logs.map((l) => (
                <li key={l.id} className="text-xs">
                  <p className="font-medium text-neutral-700">
                    {l.job_name} — {new Date(l.started_at).toLocaleString()}
                  </p>
                  <pre className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap rounded bg-neutral-50 p-2 text-neutral-600">
                    {l.error_message ?? "(no error message recorded)"}
                  </pre>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className={`${card} mt-6`}>
          <p className="text-sm font-medium text-neutral-700">Audit log</p>
          <p className="mt-0.5 text-xs text-neutral-400">
            §37 &quot;logged immutably&quot; — read-only here on purpose; no edit/delete action exists for this table.
          </p>
          {auditLogs.length === 0 ? (
            <p className="mt-2 text-sm text-neutral-500">No admin actions recorded yet.</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {auditLogs.map((a) => (
                <li key={a.id} className="flex items-center justify-between text-xs">
                  <span>
                    <span className="font-medium text-neutral-700">{a.action}</span>
                    <span className="text-neutral-400"> — {a.entity_type}</span>
                    {a.details_json && (
                      <span className="text-neutral-400"> ({Object.entries(a.details_json).map(([k, v]) => `${k}=${v}`).join(", ")})</span>
                    )}
                  </span>
                  <span className="shrink-0 text-neutral-400">{new Date(a.created_at).toLocaleString()}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </main>
  );
}
