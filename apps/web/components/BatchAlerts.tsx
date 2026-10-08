"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, BellRing, Check } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { AdminAlert, ApiError, acknowledgeAdminAlert, acknowledgeAllAdminAlerts, listAdminAlerts } from "@/lib/api";
import { formatRelativeTime, plural } from "@/lib/utils";

export const KIND_LABEL: Record<AdminAlert["kind"], string> = {
  job_failed: "Job failed",
  job_missed: "Did not run",
  paid_skipped: "Paid call skipped",
  daily_summary: "Daily summary",
};
const KIND_STYLE: Record<AdminAlert["kind"], string> = {
  job_failed: "bg-rose-500/15 text-rose-200",
  job_missed: "bg-amber-500/15 text-amber-200",
  paid_skipped: "bg-amber-500/15 text-amber-200",
  daily_summary: "bg-white/[0.06] text-white/60",
};

/** What the platform admins are told about the batch jobs: the open alerts to acknowledge, and the last week's rest. */
export function BatchAlerts({ token }: { token: string }) {
  const [open, setOpen] = useState<AdminAlert[] | null>(null);
  const [recent, setRecent] = useState<AdminAlert[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await listAdminAlerts(token);
      setOpen(data.open);
      setRecent(data.recent);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load the alerts.");
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (key: string, run: () => Promise<unknown>) => {
    setPending(key);
    try {
      await run();
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update the alert.");
    } finally {
      setPending(null);
    }
  };

  if (open === null && !error) return null;
  return (
    <GlassCard variant={open && open.length > 0 ? "glow" : "default"} className="p-6 space-y-4" aria-label="Batch job alerts">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-mono text-amber-300">
          <BellRing className="h-3.5 w-3.5" />
          <span>BATCH JOB ALERTS</span>
        </div>
        {open && open.length > 1 && (
          <button
            onClick={() => act("all", () => acknowledgeAllAdminAlerts(token))}
            disabled={pending !== null}
            className="px-3 py-1 rounded-lg border border-white/[0.12] text-xs text-white/70 hover:bg-white/[0.06] disabled:opacity-40 cursor-pointer"
          >
            Acknowledge all
          </button>
        )}
      </div>
      <p className="text-xs text-white/40 -mt-2">
        A job that fails, does not run when it should, or has a paid call skipped for a budget, a switch or a missing key. Admins are emailed
        about new ones, and a morning summary of what ran and what it cost. An alert closes by itself when the job next runs well.
      </p>
      {error && <div className="text-sm text-rose-300">{error}</div>}
      {open && open.length === 0 && !error && <p className="text-sm text-emerald-300/80">No open alerts: every batch job is running as expected.</p>}
      {open && open.length > 0 && (
        <ul className="space-y-2">
          {open.map((a) => (
            <li key={a.id} className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-white/[0.08] bg-white/[0.02] p-3">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className={`rounded-lg px-2 py-0.5 ${KIND_STYLE[a.kind]}`}>
                    <AlertTriangle className="inline h-3 w-3 mr-1 -mt-0.5" />
                    {KIND_LABEL[a.kind]}
                  </span>
                  <span className="font-mono font-semibold text-white">{a.job_name}</span>
                  {a.count > 1 && <span className="text-white/50">{plural(a.count, "run")}</span>}
                  <span className="text-white/40">last {formatRelativeTime(a.last_seen_at)}</span>
                  {!a.emailed && <span className="text-white/30">not emailed</span>}
                </div>
                <p className="text-sm text-white/80 break-words">{a.message}</p>
              </div>
              <button
                onClick={() => act(a.id, () => acknowledgeAdminAlert(token, a.id))}
                disabled={pending !== null}
                className="flex items-center gap-1.5 px-3 py-1 rounded-lg bg-white/[0.04] border border-white/[0.08] text-xs font-semibold text-white/80 hover:bg-white/[0.08] disabled:opacity-40 cursor-pointer"
              >
                <Check className="h-3.5 w-3.5" /> Acknowledge
              </button>
            </li>
          ))}
        </ul>
      )}
      {recent.length > 0 && (
        <details className="text-xs text-white/50">
          <summary className="cursor-pointer hover:text-white/80">Last 7 days ({recent.length})</summary>
          <ul className="mt-2 space-y-1.5">
            {recent.map((a) => (
              <li key={a.id} className="flex flex-wrap items-baseline gap-x-2">
                <span className={`rounded px-1.5 py-0.5 ${KIND_STYLE[a.kind]}`}>{KIND_LABEL[a.kind]}</span>
                {a.job_name && <span className="font-mono text-white/70">{a.job_name}</span>}
                <span className="text-white/60 break-words">{a.message}</span>
                <span className="text-white/30">
                  {a.state === "resolved" ? "closed itself" : a.state === "acknowledged" ? "acknowledged" : ""} {formatRelativeTime(a.last_seen_at)}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </GlassCard>
  );
}
