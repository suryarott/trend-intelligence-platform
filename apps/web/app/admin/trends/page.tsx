"use client";

import React, { useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { AlertTriangle, Check, Eye, GitMerge, Split } from "lucide-react";
import { ApiError, ReviewQueueItem, getReviewQueue, keepSeparateReviewItem, mergeReviewItem } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { cn } from "@/lib/utils";

const REASON_LABEL: Record<string, string> = {
  below_auto_merge_threshold: "below auto-merge threshold",
  category_mismatch: "category mismatch",
  awaiting_classification: "awaiting classification",
};

const primaryBtn =
  "flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-400 text-slate-950 font-bold text-xs hover:bg-teal-300 transition-all shadow-lg shadow-teal-500/20 disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none";
const secondaryBtn =
  "flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-xs font-mono text-white transition-all disabled:opacity-40 disabled:cursor-not-allowed";

/** §27.20 Admin Trend Management — the dedup_trends review queue,
 * [Merge]/[Keep Separate]/[View Evidence]. Distinct from the
 * client-facing Trends Explorer at /trends — this is the platform-admin
 * merge-candidate queue fed by the trend-deduplication job.
 */
export default function AdminTrendsPage() {
  const { session, ready } = useRequireSession({ adminOnly: true });
  const [items, setItems] = useState<ReviewQueueItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  async function refresh(token: string) {
    setItems(await getReviewQueue(token));
  }

  useEffect(() => {
    if (!ready || !session) return;
    refresh(session.accessToken)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load review queue"))
      .finally(() => setLoading(false));
     
  }, [ready, session]);

  async function handleMerge(id: string) {
    if (!session) return;
    setPendingId(id);
    setError(null);
    try {
      await mergeReviewItem(session.accessToken, id);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to merge");
    } finally {
      setPendingId(null);
    }
  }

  async function handleKeepSeparate(id: string) {
    if (!session) return;
    setPendingId(id);
    setError(null);
    try {
      await keepSeparateReviewItem(session.accessToken, id);
      await refresh(session.accessToken);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update");
    } finally {
      setPendingId(null);
    }
  }

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
            <GitMerge className="h-3.5 w-3.5" />
            <span>DEDUPLICATION QUEUE</span>
          </div>
          <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
            Trend Review Queue <span className="text-base font-normal text-white/40">({items.length})</span>
          </h1>
          <p className="text-xs text-white/50">
            Candidate trend pairs flagged by the deduplication job — merge them into one trend or keep them separate.
          </p>
        </div>

        {error && (
          <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
            <AlertTriangle className="h-4 w-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {loading ? (
          <div className="space-y-3">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="h-24 rounded-2xl bg-white/[0.04] animate-pulse" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <GlassCard className="p-8 text-center text-sm text-white/50">No items in review queue.</GlassCard>
        ) : (
          <div className="space-y-3">
            {items.map((item) => {
              const isPending = pendingId === item.id;
              const isExpanded = expanded === item.id;
              return (
                <GlassCard key={item.id} hoverEffect={!isExpanded} className="p-5 space-y-4">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="space-y-1">
                      <p className="text-sm text-white">
                        <span className="font-semibold">{item.trend_name}</span>
                        <span className="text-white/30 mx-2">/</span>
                        <span className="font-semibold">{item.candidate_trend_name}</span>
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge
                          label={`${Math.round(item.similarity * 100)}% similarity`}
                          variant={item.similarity >= 0.85 ? "emerald" : item.similarity >= 0.7 ? "amber" : "neutral"}
                        />
                        <StatusBadge label={REASON_LABEL[item.reason] ?? item.reason} variant="indigo" />
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <button className={primaryBtn} disabled={isPending} onClick={() => handleMerge(item.id)}>
                        <Check className="h-3.5 w-3.5" />
                        Merge
                      </button>
                      <button className={secondaryBtn} disabled={isPending} onClick={() => handleKeepSeparate(item.id)}>
                        <Split className="h-3.5 w-3.5" />
                        Keep Separate
                      </button>
                      <button
                        className={secondaryBtn}
                        onClick={() => setExpanded(isExpanded ? null : item.id)}
                      >
                        <Eye className="h-3.5 w-3.5" />
                        View Evidence
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <div
                      className={cn(
                        "grid grid-cols-1 sm:grid-cols-2 gap-4 border-t border-white/[0.08] pt-4 text-xs text-white/50",
                      )}
                    >
                      <div className="rounded-xl bg-black/30 border border-white/[0.06] p-3">
                        <p className="font-semibold text-white/80">{item.trend_name}</p>
                        <p className="mt-1 font-mono text-white/40">id: {item.trend_id}</p>
                      </div>
                      <div className="rounded-xl bg-black/30 border border-white/[0.06] p-3">
                        <p className="font-semibold text-white/80">{item.candidate_trend_name}</p>
                        <p className="mt-1 font-mono text-white/40">id: {item.candidate_trend_id}</p>
                      </div>
                    </div>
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
