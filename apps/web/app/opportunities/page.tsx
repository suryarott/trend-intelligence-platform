"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { ArrowRight, ChevronRight, Search, Sparkles, TrendingUp, X } from "lucide-react";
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
  const [filterQuery, setFilterQuery] = useState("");

  const filteredOpportunities = useMemo(() => {
    const q = filterQuery.trim().toLowerCase();
    if (!q) return opportunities;
    return opportunities.filter(
      (o) =>
        o.trend_name.toLowerCase().includes(q) ||
        (o.lifecycle_stage && o.lifecycle_stage.toLowerCase().includes(q))
    );
  }, [opportunities, filterQuery]);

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
            <p className="text-xs text-white/50 max-w-2xl">
              Execution board for demand signals matched directly to your catalog products. Click <strong>Act</strong> when your team decides to execute (source, test, or launch) an opportunity. To search and explore wider consumer trends across global markets, visit the Trends Explorer.
            </p>
          </div>
          <Link
            href="/trends"
            className="flex items-center gap-2 rounded-xl border border-white/[0.1] bg-white/[0.04] px-4 py-2 text-xs font-semibold text-white/80 hover:text-white hover:border-teal-500/40 hover:bg-white/[0.07] transition-all shrink-0"
          >
            <TrendingUp className="h-3.5 w-3.5 text-teal-400" />
            <span>Search All Trends</span>
            <ArrowRight className="h-3 w-3 text-white/40" />
          </Link>
        </div>

        {/* In-Board Filter */}
        <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.02] border border-white/[0.06]">
          <div className="flex items-center gap-2 rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-xs text-white max-w-md w-full">
            <Search className="h-3.5 w-3.5 text-white/40 shrink-0" />
            <input
              value={filterQuery}
              onChange={(e) => setFilterQuery(e.target.value)}
              placeholder="Filter board by trend or matched product…"
              className="bg-transparent flex-1 text-xs text-white placeholder:text-white/30 focus:outline-none"
            />
            {filterQuery && (
              <button
                type="button"
                onClick={() => setFilterQuery("")}
                aria-label="Clear filter"
                className="text-white/40 hover:text-white"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
          <div className="text-xs text-white/40 font-mono">
            Showing {filteredOpportunities.length} of {opportunities.length} opportunities
          </div>
        </div>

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
            const columnItems = filteredOpportunities.filter((o) => o.action === col.action);
            return (
              <div
                key={col.action}
                id={col.action.toLowerCase()}
                className="flex flex-col min-w-[260px] rounded-2xl bg-surface-base/80 border border-white/[0.08] p-3 space-y-3 scroll-mt-6"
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
