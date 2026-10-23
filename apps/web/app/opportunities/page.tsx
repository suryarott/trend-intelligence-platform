"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { OpportunityExplorer } from "@/components/OpportunityExplorer";
import { Sparkles, ChevronRight } from "lucide-react";
import { ApiError, listOpportunities, actOnOpportunity, dismissOpportunity, OpportunitySummary } from "@/lib/api";
import { ACTION_STYLES, formatPercent } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";

const KANBAN_COLUMNS: Array<{
  action: "ACT_NOW" | "TEST" | "MARKET" | "MONITOR" | "IGNORE";
  title: string;
}> = [
  { action: "ACT_NOW", title: "ACT NOW" },
  { action: "TEST", title: "TEST PILOT" },
  { action: "MARKET", title: "EXPAND MARKET" },
  { action: "MONITOR", title: "MONITOR & WATCH" },
  { action: "IGNORE", title: "DEPRIORITIZE / IGNORE" },
];

function statusBadgeVariant(status: string): "emerald" | "rose" | "neutral" {
  if (status === "acted") return "emerald";
  if (status === "dismissed") return "rose";
  return "neutral";
}

export default function OpportunitiesKanbanPage() {
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [opportunities, setOpportunities] = useState<OpportunitySummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());

  const loadOpportunities = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listOpportunities(session.accessToken, { top: true, limit: 100 });
      setOpportunities(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load opportunities.");
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    if (!ready || !session) return;
    loadOpportunities();
  }, [ready, session, loadOpportunities]);

  if (!ready) return null;

  const setPending = (id: string, isPending: boolean) => {
    setPendingIds((prev) => {
      const next = new Set(prev);
      if (isPending) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const handleAct = async (id: string) => {
    if (!session) return;
    setPending(id, true);
    try {
      const updated = await actOnOpportunity(session.accessToken, id);
      setOpportunities((prev) => prev.map((o) => (o.id === id ? updated : o)));
      setActionNotice("Opportunity marked as Acted: accepted into execution workflow.");
      setTimeout(() => setActionNotice(null), 4000);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to act on opportunity.");
    } finally {
      setPending(id, false);
    }
  };

  const handleDismiss = async (id: string) => {
    if (!session) return;
    setPending(id, true);
    try {
      const updated = await dismissOpportunity(session.accessToken, id);
      setOpportunities((prev) => prev.map((o) => (o.id === id ? updated : o)));
      setActionNotice("Opportunity dismissed.");
      setTimeout(() => setActionNotice(null), 4000);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dismiss opportunity.");
    } finally {
      setPending(id, false);
    }
  };

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Sparkles className="h-3.5 w-3.5" />
              <span>STRATEGIC EXECUTION KANBAN</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Opportunities Board
            </h1>
            <p className="text-xs text-white/50">
              The board below organizes demand signals matched to your catalog. Click <strong>Act</strong> when your team decides to execute (source, test, or launch) an opportunity.
            </p>
          </div>
        </div>

        {session && <OpportunityExplorer token={session.accessToken} />}

        {actionNotice && (
          <div className="rounded-xl bg-emerald-500/10 border border-emerald-500/25 px-4 py-3 text-sm text-emerald-300 flex items-center justify-between">
            <span>{actionNotice}</span>
            <button onClick={() => setActionNotice(null)} className="text-emerald-400/60 hover:text-emerald-300 text-xs">✕</button>
          </div>
        )}

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {/* Horizontal Kanban Columns */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5 gap-4 overflow-x-auto pb-4">
          {KANBAN_COLUMNS.map((col) => {
            const style = ACTION_STYLES[col.action];
            const columnItems = opportunities.filter((o) => o.action === col.action);
            return (
              <div
                key={col.action}
                id={col.action.toLowerCase()}
                className="flex flex-col min-w-[260px] rounded-2xl bg-[#0a0e17]/80 border border-white/[0.08] p-3 space-y-3 scroll-mt-6"
              >
                {/* Column Header */}
                <div className="flex items-center justify-between px-2 py-1.5 border-b border-white/[0.06]">
                  <span
                    className={`text-xs font-mono font-bold px-2.5 py-0.5 rounded-full border ${style.bg} ${style.text} ${style.border}`}
                  >
                    {col.title}
                  </span>
                  <span className="text-xs font-mono text-white/40">{columnItems.length}</span>
                </div>

                {/* Cards List */}
                <div className="flex-1 space-y-3 min-h-[400px]">
                  {loading ? (
                    Array.from({ length: 2 }).map((_, idx) => (
                      <div
                        key={idx}
                        className="h-32 rounded-xl border border-white/[0.06] bg-white/[0.02] animate-pulse"
                      />
                    ))
                  ) : columnItems.length === 0 ? (
                    <div className="h-32 rounded-xl border border-dashed border-white/[0.08] flex items-center justify-center text-xs text-white/30">
                      No items
                    </div>
                  ) : (
                    columnItems.map((opp) => {
                      const isPending = pendingIds.has(opp.id);
                      return (
                        <GlassCard key={opp.id} hoverEffect className="p-4 space-y-3 cursor-pointer">
                          <div
                            onClick={() => router.push(`/opportunities/${opp.id}`)}
                            className="space-y-3"
                          >
                            <div className="flex justify-between items-start">
                              <h4 className="font-bold text-sm text-white hover:text-teal-300 transition-colors line-clamp-2">
                                {opp.trend_name}
                              </h4>
                              {opp.opportunity !== null && (
                                <span className="font-mono text-xs font-bold text-teal-400 shrink-0 ml-2">
                                  {Math.round(opp.opportunity)}pt
                                </span>
                              )}
                            </div>

                            <div className="flex items-center gap-2 flex-wrap text-[11px] font-mono text-white/40">
                              {opp.confidence !== null && <span>Confidence {formatPercent(opp.confidence)}</span>}
                              {opp.lifecycle_stage && (
                                <>
                                  <span>&middot;</span>
                                  <span>{opp.lifecycle_stage}</span>
                                </>
                              )}
                            </div>
                          </div>

                          <div className="pt-2 border-t border-white/[0.06] flex items-center justify-between gap-2">
                            {opp.status === "active" ? (
                              <div className="flex items-center gap-2 w-full">
                                <button
                                  disabled={isPending}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleAct(opp.id);
                                  }}
                                  title="Mark as Acted: accept and execute this recommendation in your merchandising workflow"
                                  className="flex-1 py-1.5 rounded-lg bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-[11px] font-semibold hover:bg-emerald-500/25 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                                >
                                  Act
                                </button>
                                <button
                                  disabled={isPending}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleDismiss(opp.id);
                                  }}
                                  title="Dismiss: mark as not relevant for now"
                                  className="flex-1 py-1.5 rounded-lg bg-white/[0.04] text-white/60 border border-white/[0.1] text-[11px] font-semibold hover:bg-white/[0.08] transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                                >
                                  Dismiss
                                </button>
                              </div>
                            ) : (
                              <div
                                className="flex items-center gap-1.5"
                                title={
                                  opp.status === "acted"
                                    ? "Acted: Your team has accepted this recommendation into execution"
                                    : "Dismissed: Marked as not relevant"
                                }
                              >
                                <StatusBadge
                                  label={opp.status === "acted" ? "Acted" : "Dismissed"}
                                  variant={statusBadgeVariant(opp.status)}
                                />
                                {opp.status === "acted" && (
                                  <span className="text-[10px] text-emerald-400/80 font-mono">In Execution</span>
                                )}
                              </div>
                            )}
                            <ChevronRight
                              onClick={() => router.push(`/opportunities/${opp.id}`)}
                              className="h-3.5 w-3.5 text-white/30 shrink-0 hover:text-white cursor-pointer"
                            />
                          </div>
                        </GlassCard>
                      );
                    })
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </AppShell>
  );
}
