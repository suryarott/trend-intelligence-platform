"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import { Sparkles, ChevronRight } from "lucide-react";
import { ACTION_STYLES, LIFECYCLE_STYLES, formatAction, formatNumber } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { getRelevantTrends, getYourProductsTrends, ProductDemandTrend, RelevantTrend, ApiError } from "@/lib/api";
import { ProductDemandSection } from "@/components/ProductDemandSection";

const ACTION_OPTIONS = ["ALL", "ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"];

export default function RelevantTrendsPage() {
  const { session, ready } = useRequireSession();

  const [items, setItems] = useState<RelevantTrend[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filterAction, setFilterAction] = useState<string>("ALL");
  const [productDemand, setProductDemand] = useState<ProductDemandTrend[]>([]);

  // The client's own products and where their Google search interest is heading. Independent of the filter below,
  // and a failure here must not hide the matched trends (it is a supplement), so it is best effort.
  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    getYourProductsTrends(session.accessToken)
      .then((data) => {
        if (!cancelled) setProductDemand(data);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [ready, session]);

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    getRelevantTrends(session.accessToken, {
      action: filterAction !== "ALL" ? filterAction : undefined,
    })
      .then((data) => {
        if (!cancelled) setItems(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load relevant trends.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session, filterAction]);

  if (!ready) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-mono text-teal-400 mb-1">
              <Sparkles className="h-3.5 w-3.5" />
              <span>ORGANIZATION FIT MATRIX</span>
            </div>
            <h1 className="text-2xl lg:text-3xl font-extrabold tracking-tight text-white">
              Relevant Trends
            </h1>
            <p className="text-xs text-white/50">
              Personalized trend recommendations tailored to your brand&apos;s market scope, margin goals, and category profile.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {ACTION_OPTIONS.map((act) => (
              <button
                key={act}
                onClick={() => setFilterAction(act)}
                className={`px-3 py-1.5 rounded-xl text-xs font-mono font-medium transition-all ${
                  filterAction === act
                    ? "bg-teal-500/20 text-teal-300 border border-teal-500/40 shadow-sm"
                    : "bg-white/[0.03] text-white/50 border border-white/[0.06] hover:text-white"
                }`}
              >
                {act === "ALL" ? "All Recommendations" : formatAction(act)}
              </button>
            ))}
          </div>
        </div>

        <ProductDemandSection items={productDemand} />

        {/* Content */}
        {productDemand.length > 0 && (
          <div>
            <h2 className="text-base font-semibold text-white">Trends matched to your products</h2>
            <p className="text-xs text-white/50">Outside trends (from news, search and social) that fit something you sell.</p>
          </div>
        )}
        {error ? (
          <GlassCard className="p-8 text-center">
            <p className="text-sm text-rose-400">{error}</p>
          </GlassCard>
        ) : loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Array.from({ length: 4 }).map((_, idx) => (
              <GlassCard key={idx} className="p-6 h-40 animate-pulse"><span /></GlassCard>
            ))}
          </div>
        ) : items.length === 0 ? (
          <GlassCard className="p-10 text-center space-y-2">
            <p className="text-sm text-white/70">
              {filterAction === "ALL" ? "No outside trend has matched your products yet." : "Nothing matches this filter."}
            </p>
            {filterAction === "ALL" && (
              <p className="mx-auto max-w-xl text-xs text-white/40">
                A trend has to be seen by at least two independent sources before we match it against your catalogue, and we check
                every two hours. This is normal for a new account: your catalogue is being searched for now.
                {productDemand.length > 0 ? " Your products' own search demand is shown above in the meantime." : ""}
              </p>
            )}
          </GlassCard>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {items.map((item) => {
              const actionStyle = ACTION_STYLES[item.action] || ACTION_STYLES.IGNORE;
              const lifecycleStyle = item.lifecycle_stage
                ? LIFECYCLE_STYLES[item.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT
                : null;
              return (
                <GlassCard
                  key={item.trend_id}
                  hoverEffect
                  className="p-6 flex flex-col justify-between space-y-4"
                >
                  <div className="space-y-3">
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-2 flex-wrap">
                          {item.trend_type && item.trend_type.length > 0 && (
                            <span className="text-xs font-mono text-white/40 uppercase tracking-wider">
                              {item.trend_type.join(", ")}
                            </span>
                          )}
                          {lifecycleStyle && item.lifecycle_stage && (
                            <span
                              className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-mono font-medium border ${lifecycleStyle.bg} ${lifecycleStyle.text} ${lifecycleStyle.border}`}
                            >
                              {item.lifecycle_stage}
                            </span>
                          )}
                        </div>
                        <h3 className="text-lg font-bold text-white hover:text-teal-300 transition-colors">
                          <Link href={`/trends/${item.trend_id}`}>{item.trend_name}</Link>
                        </h3>
                      </div>
                      <span
                        className={`text-xs font-mono font-bold px-2.5 py-1 rounded-full border shrink-0 ${actionStyle.bg} ${actionStyle.text} ${actionStyle.border}`}
                      >
                        {formatAction(item.action)}
                      </span>
                    </div>

                    <div className="flex items-center gap-2">
                      <StatusBadge label={formatAction(item.opportunity_status)} variant="indigo" size="sm" />
                    </div>
                  </div>

                  <div className="pt-4 border-t border-white/[0.06] flex items-center justify-between flex-wrap gap-3">
                    <div className="flex items-center gap-4 text-xs font-mono flex-wrap">
                      <div>
                        <span className="text-white/40">Strength: </span>
                        <span className="font-bold text-white">{formatNumber(item.trend_strength)}/100</span>
                      </div>
                      <div>
                        <span className="text-white/40">Relevance: </span>
                        <span className="font-bold text-white">{formatNumber(item.client_relevance)}/100</span>
                      </div>
                      {item.opportunity !== null && (
                        <div>
                          <span className="text-white/40">Opportunity: </span>
                          <span className="font-bold text-amber-400">{formatNumber(item.opportunity)}/100</span>
                        </div>
                      )}
                      {item.confidence !== null && (
                        <div>
                          <span className="text-white/40">Confidence: </span>
                          <span className="font-bold text-emerald-400">
                            {Math.round(item.confidence)}%
                          </span>
                        </div>
                      )}
                    </div>

                    <Link
                      href={`/opportunities/${item.opportunity_id}`}
                      className="p-1.5 rounded-lg bg-white/[0.04] text-white/60 hover:text-teal-300 hover:bg-teal-500/20 transition-all"
                    >
                      <ChevronRight className="h-4 w-4" />
                    </Link>
                  </div>
                </GlassCard>
              );
            })}
          </div>
        )}
      </div>
    </AppShell>
  );
}
