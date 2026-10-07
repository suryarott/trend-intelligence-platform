"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { PlatformSwitches } from "@/components/PlatformSwitches";
import { StatusBadge } from "@/components/StatusBadge";
import { Radio, RotateCw, Lock } from "lucide-react";
import { useRequireSession } from "@/lib/session";
import { ApiError, AdminSource, listAdminSources, updateAdminSource, retryAdminSource } from "@/lib/api";
import { formatRelativeTime } from "@/lib/utils";
import { describeSource, formatErrorRate, sourceInfo, summarizeSources, SourceState } from "@/lib/sources";

const STATE_WORD: Record<SourceState, string> = { failing: "failing", waiting: "waiting for data", collecting: "collecting", paused: "paused" };
const STATE_DOT: Record<SourceState, string> = { failing: "bg-rose-400", waiting: "bg-amber-400", collecting: "bg-emerald-400", paused: "bg-white/30" };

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
            Where our trend data comes from. Each source shows one clear state; pause one to stop collecting from it (and stop any spend).
          </p>
          {!loading && sources.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2" aria-label="Source summary">
              {summarizeSources(sources).map(({ state, count }) => (
                <span key={state} className="inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-xs text-white/80">
                  <span className={`h-2 w-2 rounded-full ${STATE_DOT[state]}`} />
                  <span className="font-semibold text-white">{count}</span> {STATE_WORD[state]}
                </span>
              ))}
            </div>
          )}
        </div>

        {session && <PlatformSwitches token={session.accessToken} />}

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
              const info = sourceInfo(s.name);
              const state = describeSource(s);
              return (
                <GlassCard key={s.id} className="p-6 flex flex-col justify-between space-y-4">
                  <div className="space-y-3">
                    <div className="flex items-start justify-between">
                      <div className="h-10 w-10 rounded-xl bg-teal-500/10 border border-teal-500/20 flex items-center justify-center text-teal-400">
                        <Radio className="h-5 w-5" />
                      </div>
                      <div className="flex flex-col items-end gap-1.5">
                        <StatusBadge label={state.label} variant={state.variant} />
                        {s.toggleable ? (
                          <button
                            onClick={() => handleToggle(s)}
                            disabled={isPending}
                            className="px-2.5 py-0.5 rounded-full text-xs font-medium border border-white/[0.12] text-white/70 hover:bg-white/[0.06] hover:text-white transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                          >
                            {isPending ? "Working…" : s.enabled ? "Pause" : "Resume"}
                          </button>
                        ) : (
                          <span
                            title={s.legal_basis ?? "This source cannot be switched here"}
                            className="flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-medium border bg-white/[0.04] text-white/40 border-white/[0.08]"
                          >
                            <Lock className="h-3 w-3" />
                            {s.enabled ? "Always on" : "Always off"}
                          </span>
                        )}
                      </div>
                    </div>
                    <div>
                      <h3 className="font-bold text-base text-white">{info.label}</h3>
                      {info.purpose && <p className="text-xs text-white/50 mt-0.5">{info.purpose}</p>}
                    </div>
                    <p className={`text-sm ${state.state === "failing" ? "text-rose-300" : state.state === "waiting" ? "text-amber-200/90" : "text-white/70"}`}>
                      {state.line}
                    </p>
                  </div>

                  <div className="pt-3 border-t border-white/[0.06] space-y-1.5 text-xs">
                    <div className="flex justify-between text-white/50">
                      <span>Last data</span>
                      <span className="text-white/80">{s.last_success_at ? formatRelativeTime(s.last_success_at) : "never"}</span>
                    </div>
                    <div className="flex justify-between text-white/50">
                      <span>Share of runs that failed</span>
                      <span className={s.error_rate && s.error_rate > 0 ? "text-amber-300" : "text-white/80"}>{formatErrorRate(s.error_rate)}</span>
                    </div>
                    {s.legal_basis && (
                      <details className="text-white/50">
                        <summary className="cursor-pointer hover:text-white/80">Why we may use this source</summary>
                        <p className="mt-1 text-white/60">{s.legal_basis}</p>
                      </details>
                    )}
                  </div>

                  {hasFailures && (
                    <button
                      onClick={() => handleRetry(s)}
                      disabled={isPending}
                      className="flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-amber-500/10 text-amber-300 border border-amber-500/25 hover:bg-amber-500/20 text-xs font-semibold transition-all disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                    >
                      <RotateCw className={`h-3.5 w-3.5 ${isPending ? "animate-spin" : ""}`} />
                      <span>{isPending ? "Retrying…" : "Reset and retry"}</span>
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
