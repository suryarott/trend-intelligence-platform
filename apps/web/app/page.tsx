"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { KPICard } from "@/components/KPICard";
import { GlassCard } from "@/components/GlassCard";
import { ChartCard } from "@/components/ChartCard";
import { TrendingUp, Sparkles, Zap, Bell, ArrowRight, ChevronRight, Flame, Building2 } from "lucide-react";
import { ACTION_STYLES, formatAction } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { getMyOrganization, listAlertHistory, listOpportunities, listTrends, Organization, OpportunitySummary, Trend } from "@/lib/api";

const ACTIONS = ["ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"] as const;

export default function DashboardPage() {
  const { session, ready } = useRequireSession();
  const [org, setOrg] = useState<Organization | null>(null);
  const [trends, setTrends] = useState<Trend[]>([]);
  const [opportunities, setOpportunities] = useState<OpportunitySummary[]>([]);
  const [alertCount, setAlertCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !session) return;
    Promise.all([
      getMyOrganization(session.accessToken),
      listTrends(session.accessToken),
      listOpportunities(session.accessToken, { top: true, limit: 100 }),
      listAlertHistory(session.accessToken),
    ])
      .then(([orgRow, trendRows, oppRows, history]) => {
        setOrg(orgRow);
        setTrends(trendRows);
        setOpportunities(oppRows);
        setAlertCount(history.length);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load dashboard"))
      .finally(() => setLoading(false));
  }, [ready, session]);

  if (!ready) return null;

  const relevantCount = trends.filter((t) => t.relevant).length;
  const openOpportunities = opportunities.filter((o) => o.status === "active");
  const topOpportunities = [...openOpportunities]
    .sort((a, b) => (b.opportunity ?? 0) - (a.opportunity ?? 0))
    .slice(0, 5);

  const actionDistribution = ACTIONS.map((action) => ({
    action,
    count: openOpportunities.filter((o) => o.action === action).length,
  }));
  const maxActionCount = Math.max(1, ...actionDistribution.map((d) => d.count));

  const categoryTally = new Map<string, number>();
  for (const t of trends) {
    for (const cat of t.category ?? []) {
      categoryTally.set(cat, (categoryTally.get(cat) ?? 0) + 1);
    }
  }
  const topCategories = [...categoryTally.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
  const maxCategoryCount = Math.max(1, ...topCategories.map(([, c]) => c));

  return (
    <AppShell>
      <div className="space-y-8 animate-fade-in pb-12">
        {/* Hero Banner */}
        <div className="relative rounded-3xl p-6 lg:p-8 overflow-hidden bg-gradient-to-r from-teal-950/40 via-[#0d1117] to-indigo-950/30 border border-teal-500/20 shadow-[0_0_50px_-15px_rgba(45,212,191,0.15)]">
          <div className="absolute -right-16 -top-16 h-64 w-64 rounded-full bg-teal-500/10 blur-3xl pointer-events-none" />
          <div className="absolute -left-16 -bottom-16 h-64 w-64 rounded-full bg-indigo-500/10 blur-3xl pointer-events-none" />

          <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
            <div className="space-y-2">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-teal-500/10 border border-teal-500/20 text-teal-400 text-xs font-mono">
                <Sparkles className="h-3.5 w-3.5" />
                <span>Trend Intelligence Overview</span>
              </div>
              <h1 className="text-2xl lg:text-4xl font-extrabold tracking-tight text-white">
                {org ? `Welcome, ${org.name}` : "Intelligence Overview"}
              </h1>
              <p className="text-sm text-white/60 max-w-2xl leading-relaxed">
                {loading
                  ? "Loading your workspace..."
                  : `Out of ${trends.length} tracked trend${trends.length === 1 ? "" : "s"} this cycle, ${relevantCount} matter to your catalog.`}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <Link
                href="/opportunities"
                className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-gradient-to-r from-teal-400 to-indigo-500 text-slate-950 font-bold text-xs hover:opacity-90 transition-all shadow-lg shadow-teal-500/25"
              >
                <span>View Opportunities</span>
                <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                href="/trends/relevant"
                className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/[0.04] border border-white/[0.1] text-white text-xs font-medium hover:bg-white/[0.08] transition-all"
              >
                <span>Product Opportunities</span>
              </Link>
            </div>
          </div>
        </div>

        {error && <p className="text-sm text-rose-400">{error}</p>}

        {/* Top Metric Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <KPICard title="Tracked Trends" value={loading ? "—" : trends.length} subtitle="all discovered market trends" icon={<TrendingUp className="h-5 w-5" />} />
          <KPICard
            title="Relevant To You"
            value={loading ? "—" : relevantCount}
            subtitle={trends.length ? `${Math.round((relevantCount / trends.length) * 100)}% of tracked trends` : undefined}
            icon={<Sparkles className="h-5 w-5" />}
            href="/trends/relevant"
          />
          <KPICard
            title="Open Opportunities"
            value={loading ? "—" : openOpportunities.length}
            subtitle={openOpportunities.filter((o) => o.action === "ACT_NOW").length ? `${openOpportunities.filter((o) => o.action === "ACT_NOW").length} act now` : undefined}
            icon={<Zap className="h-5 w-5 text-amber-400" />}
            href="/opportunities"
          />
          <KPICard title="Alert Deliveries" value={loading ? "—" : alertCount} subtitle="all-time" icon={<Bell className="h-5 w-5 text-indigo-400" />} href="/alerts" />
        </div>

        <GlassCard className="p-5 sm:p-6">
          <h2 className="text-sm font-semibold text-white">What are tracked trends?</h2>
          <p className="mt-2 max-w-4xl text-sm leading-relaxed text-white/60">
            A trend is a group of related market signals collected from the platform’s configured sources. The ingestion service gathers new signals and groups related ones into trends. Open a trend from Product Opportunities to inspect its sources, dates, search queries, engagement data, and evidence links. “Relevant to you” means the trend has been matched to your catalog; other tracked trends are platform-wide discoveries.
          </p>
          <Link href="/trends/relevant" className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-teal-400 hover:text-teal-300">
            See the trends matched to your products <ChevronRight className="h-3.5 w-3.5" />
          </Link>
        </GlassCard>

        {/* Charts Row */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <ChartCard
            title="Opportunity Distribution"
            subtitle="Open opportunities grouped by recommended action"
            className="lg:col-span-2"
            height={240}
            actions={
              <Link href="/opportunities" className="text-xs text-teal-400 hover:text-teal-300 font-medium flex items-center gap-1">
                <span>View Kanban</span>
                <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            }
          >
            {loading ? (
              <div className="h-full animate-pulse rounded-xl bg-white/[0.03]" />
            ) : openOpportunities.length === 0 ? (
              <p className="text-sm text-white/40">No open opportunities yet — check back after the next detection cycle.</p>
            ) : (
              <div className="space-y-2 pt-1">
                {actionDistribution.map((d) => (
                  <Link
                    key={d.action}
                    href={`/opportunities#${d.action.toLowerCase()}`}
                    className="block space-y-1.5 p-2 -mx-2 rounded-xl transition-all duration-150 hover:bg-white/[0.04] group cursor-pointer"
                  >
                    <div className="flex justify-between items-center text-xs">
                      <span className="text-white/80 font-medium group-hover:text-teal-300 transition-colors flex items-center gap-1.5">
                        {formatAction(d.action)}
                        <ChevronRight className="h-3 w-3 opacity-0 group-hover:opacity-100 transition-opacity text-teal-400" />
                      </span>
                      <span className="font-mono text-white/50 group-hover:text-white/80 transition-colors">{d.count}</span>
                    </div>
                    <div className="h-1.5 w-full rounded-full bg-white/[0.05] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-teal-400 to-indigo-500 group-hover:brightness-125 transition-all"
                        style={{ width: `${(d.count / maxActionCount) * 100}%` }}
                      />
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </ChartCard>

          <ChartCard
            title="Top Categories"
            subtitle="Tracked trends by category"
            height={240}
            actions={
              <Link href="/trends" className="text-xs text-teal-400 hover:text-teal-300 font-medium flex items-center gap-1">
                <span>Explore trends</span>
                <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            }
          >
            {loading ? (
              <div className="h-full animate-pulse rounded-xl bg-white/[0.03]" />
            ) : topCategories.length === 0 ? (
              <p className="text-sm text-white/40">No categorized trends yet.</p>
            ) : (
              <div className="space-y-2 pt-1">
                {topCategories.map(([name, count]) => (
                  <Link
                    key={name}
                    href={`/trends?category=${encodeURIComponent(name)}`}
                    className="block space-y-1.5 p-2 -mx-2 rounded-xl transition-all duration-150 hover:bg-white/[0.04] group cursor-pointer"
                  >
                    <div className="flex justify-between items-center text-xs">
                      <span className="text-white/80 font-medium group-hover:text-teal-300 transition-colors flex items-center gap-1.5 capitalize">
                        {name.replace(/_/g, " ")}
                        <ChevronRight className="h-3 w-3 opacity-0 group-hover:opacity-100 transition-opacity text-teal-400" />
                      </span>
                      <span className="font-mono text-white/50 group-hover:text-white/80 transition-colors">{count}</span>
                    </div>
                    <div className="h-1.5 w-full rounded-full bg-white/[0.05] overflow-hidden">
                      <div className="h-full rounded-full bg-gradient-to-r from-teal-400 to-indigo-500 group-hover:brightness-125 transition-all" style={{ width: `${(count / maxCategoryCount) * 100}%` }} />
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </ChartCard>
        </div>

        {/* Opportunities & Workspace Grid */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <GlassCard className="lg:col-span-2 p-6 flex flex-col justify-between">
            <div>
              <div className="flex items-center justify-between pb-4 border-b border-white/[0.08]">
                <div className="flex items-center gap-2.5">
                  <div className="p-2 rounded-xl bg-amber-500/10 text-amber-400 border border-amber-500/20">
                    <Flame className="h-4 w-4" />
                  </div>
                  <div>
                    <h3 className="text-base font-semibold text-white">High-Priority Opportunities</h3>
                    <p className="text-xs text-white/40">Sorted by opportunity score, highest first</p>
                  </div>
                </div>
                <Link href="/opportunities" className="text-xs text-teal-400 hover:text-teal-300 font-medium flex items-center gap-1">
                  <span>View all</span>
                  <ChevronRight className="h-3.5 w-3.5" />
                </Link>
              </div>

              <div className="divide-y divide-white/[0.04] mt-2">
                {loading ? (
                  <div className="py-8 text-center text-sm text-white/40">Loading...</div>
                ) : topOpportunities.length === 0 ? (
                  <div className="py-8 text-center text-sm text-white/40">No opportunities yet — check back after your first detection cycle.</div>
                ) : (
                  topOpportunities.map((opp) => {
                    const style = ACTION_STYLES[opp.action] ?? ACTION_STYLES.IGNORE;
                    return (
                      <Link
                        key={opp.id}
                        href={`/opportunities/${opp.id}`}
                        className="py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 group hover:bg-white/[0.02] rounded-xl px-2 -mx-2 transition-all"
                      >
                        <div className="space-y-1">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-sm text-white group-hover:text-teal-300 transition-colors">{opp.trend_name}</span>
                            <span className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded-full border ${style.bg} ${style.text} ${style.border}`}>
                              {formatAction(opp.action)}
                            </span>
                          </div>
                          {opp.lifecycle_stage && <p className="text-xs text-white/60">{opp.lifecycle_stage}</p>}
                        </div>

                        <div className="flex items-center gap-4 shrink-0 sm:text-right">
                          <div>
                            <div className="text-xs font-mono font-bold text-white">
                              Score: {opp.opportunity !== null ? Math.round(opp.opportunity) : "—"}
                            </div>
                            <div className="text-[11px] font-mono text-teal-400">
                              Confidence: {opp.confidence !== null ? `${Math.round(opp.confidence)}%` : "—"}
                            </div>
                          </div>
                          <ChevronRight className="h-4 w-4 text-white/30 group-hover:text-white group-hover:translate-x-0.5 transition-all" />
                        </div>
                      </Link>
                    );
                  })
                )}
              </div>
            </div>
          </GlassCard>

          <GlassCard variant="glow" className="p-6 flex flex-col justify-between">
            <div className="space-y-4">
              <div className="flex items-center gap-2">
                <Building2 className="h-4 w-4 text-teal-400" />
                <h3 className="text-sm font-semibold uppercase tracking-wider text-white/80">Workspace</h3>
              </div>

              {loading ? (
                <div className="h-24 animate-pulse rounded-xl bg-white/[0.03]" />
              ) : (
                <div className="rounded-xl bg-black/40 border border-white/[0.06] p-3.5 space-y-2.5 text-xs">
                  <div className="flex justify-between items-center">
                    <span className="text-white/50">Industry</span>
                    <span className="font-mono text-white/80">{org?.industries?.length ? org.industries.join(", ") : "Not set"}</span>
                  </div>
                  <div className="flex justify-between items-center">
                    <span className="text-white/50">Primary Market</span>
                    <span className="font-mono text-white/80">{org?.primary_market ?? "Not set"}</span>
                  </div>
                  <div className="flex justify-between items-center">
                    <span className="text-white/50">Price Position</span>
                    <span className="font-mono text-white/80">{org?.price_position ?? "Not set"}</span>
                  </div>
                </div>
              )}
            </div>

            <div className="pt-4 mt-4 border-t border-white/[0.06] flex items-center justify-between">
              <Link href="/reports" className="text-xs text-white/50 hover:text-white flex items-center gap-1 font-mono">
                <span>Reports</span>
              </Link>
              <Link href="/onboarding" className="text-xs text-teal-400 hover:text-teal-300 font-medium flex items-center gap-1">
                <span>Edit Profile</span>
                <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </GlassCard>
        </div>
      </div>
    </AppShell>
  );
}
