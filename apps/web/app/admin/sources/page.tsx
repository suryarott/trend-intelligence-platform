"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge, StatusVariant } from "@/components/StatusBadge";
import { Radio, RotateCw, Lock } from "lucide-react";
import { useRequireSession } from "@/lib/session";
import { ApiError, AdminSource, listAdminSources, updateAdminSource, retryAdminSource } from "@/lib/api";
import { formatRelativeTime, formatPercent } from "@/lib/utils";

function statusVariant(status: string): StatusVariant {
  const s = status.toLowerCase();
  if (s === "healthy" || s === "ok" || s === "active") return "emerald";
  if (s === "degraded" || s === "warning") return "amber";
  if (s === "failing" || s === "error" || s === "down") return "rose";
  return "neutral";
}

export default function AdminSourcesPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });

  const [sources, setSources] = useState<AdminSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());

  const loadSources = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listAdminSources(session.accessToken);
      setSources(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load ingestion sources.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!ready || !session) return;
    loadSources();
  }, [ready, session, loadSources]);

  if (!ready) return null;

  const setPending = (id: string, isPending: boolean) => {
    setPendingIds((prev) => {
      const next = new Set(prev);
      if (isPending) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const handleToggle = async (source: AdminSource) => {
    if (!session) return;
    setPending(source.id, true);
    setError(null);
    try {
      const updated = await updateAdminSource(session.accessToken, source.id, !source.enabled);
      setSources((prev) => prev.map((s) => (s.id === source.id ? updated : s)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update source.");
    } finally {
      setPending(source.id, false);
    }
  };

  const handleRetry = async (source: AdminSource) => {
    if (!session) return;
    setPending(source.id, true);
    setError(null);
    try {
      const updated = await retryAdminSource(session.accessToken, source.id);
      setSources((prev) => prev.map((s) => (s.id === source.id ? updated : s)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to retry source.");
    } finally {
      setPending(source.id, false);
    }
  };

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <Radio className="h-3.5 w-3.5" />
            <span>EXTERNAL DATA HARVESTERS</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
            Ingestion Sources
          </h1>
          <p className="text-xs text-white/50">
            Enable or disable external signal endpoints and retry sources that are currently failing.
          </p>
        </div>

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {loading ? (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {Array.from({ length: 3 }).map((_, idx) => (
              <GlassCard key={idx} className="p-6 h-48 animate-pulse"><span /></GlassCard>
            ))}
          </div>
        ) : sources.length === 0 ? (
          <GlassCard className="p-12 text-center text-white/40 text-sm">No ingestion sources configured.</GlassCard>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {sources.map((s) => {
              const isPending = pendingIds.has(s.id);
              const hasFailures = s.consecutive_failures > 0;
              return (
                <GlassCard key={s.id} className="p-6 flex flex-col justify-between space-y-4">
                  <div className="space-y-3">
                    <div className="flex items-start justify-between">
                      <div className="h-10 w-10 rounded-xl bg-teal-500/10 border border-teal-500/20 flex items-center justify-center text-teal-400">
                        <Radio className="h-5 w-5" />
                      </div>
                      <div className="flex flex-col items-end gap-1.5">
                        <StatusBadge label={s.status} variant={statusVariant(s.status)} />
                        {s.toggleable ? (
                          <button
                            onClick={() => handleToggle(s)}
                            disabled={isPending}
                            className={`px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer ${
                              s.enabled
                                ? "bg-emerald-500/15 text-emerald-400 border-emerald-500/30"
                                : "bg-white/[0.04] text-white/40 border-white/[0.08]"
                            }`}
                          >
                            {isPending ? "..." : s.enabled ? "ENABLED" : "PAUSED"}
                          </button>
                        ) : (
                          <span
                            title={s.legal_basis ?? "This source cannot be toggled"}
                            className="flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border bg-white/[0.04] text-white/40 border-white/[0.08]"
                          >
                            <Lock className="h-3 w-3" />
                            {s.enabled ? "LOCKED ON" : "LOCKED OFF"}
                          </span>
                        )}
                      </div>
                    </div>
                    <div>
                      <h3 className="font-bold text-base text-white">{s.name}</h3>
                      <p className="text-xs text-white/40 font-mono mt-0.5">{s.category}</p>
                    </div>
                  </div>

                  <div className="pt-3 border-t border-white/[0.06] space-y-1.5 text-xs font-mono">
                    <div className="flex justify-between text-white/60">
                      <span>Last Success:</span>
                      <span className="text-teal-400">{formatRelativeTime(s.last_success_at)}</span>
                    </div>
                    <div className="flex justify-between text-white/60">
                      <span>Error Rate:</span>
                      <span className={s.error_rate && s.error_rate > 0 ? "text-amber-400" : "text-white"}>
                        {s.error_rate !== null ? formatPercent(s.error_rate) : "—"}
                      </span>
                    </div>
                    <div className="flex justify-between text-white/60">
                      <span>Consecutive Failures:</span>
                      <span className={hasFailures ? "text-rose-400 font-bold" : "text-white"}>
                        {s.consecutive_failures}
                      </span>
                    </div>
                    {s.legal_basis && (
                      <div className="flex justify-between text-white/60">
                        <span>Legal Basis:</span>
                        <span className="text-white/70 text-right">{s.legal_basis}</span>
                      </div>
                    )}
                  </div>

                  {hasFailures && (
                    <button
                      onClick={() => handleRetry(s)}
                      disabled={isPending}
                      className="flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-amber-500/10 text-amber-300 border border-amber-500/25 hover:bg-amber-500/20 text-xs font-semibold transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                    >
                      <RotateCw className={`h-3.5 w-3.5 ${isPending ? "animate-spin" : ""}`} />
                      <span>{isPending ? "Retrying..." : "Retry Source"}</span>
                    </button>
                  )}
                </GlassCard>
              );
            })}
          </div>
        )}
      </div>
    </AppShell>
  );
}
