"use client";

import React, { use, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { TimelineItem } from "@/components/TimelineItem";
import { StatusBadge } from "@/components/StatusBadge";
import { ArrowLeft, Radio, ExternalLink, Package, AlertTriangle } from "lucide-react";
import { LIFECYCLE_STYLES, formatNumber } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";
import { getTrend, TrendDetail, ApiError } from "@/lib/api";

// Signal URLs come from scraped third-party data — only ever link out to
// http(s), never a javascript:/data: URL.
function safeExternalUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

export default function TrendDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const resolvedParams = use(params);
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [trend, setTrend] = useState<TrendDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || !session) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    getTrend(session.accessToken, resolvedParams.id)
      .then((data) => {
        if (!cancelled) setTrend(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load trend.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ready, session, resolvedParams.id]);

  if (!ready) return null;
  const hasCatalogMatch = trend?.mapped_products.some((product) => product.in_catalogue) ?? false;
  const hasIndustryIdeaMatch = trend?.mapped_products.some((product) => !product.in_catalogue) ?? false;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        {/* Back Link */}
        <button
          onClick={() => router.back()}
          className="flex items-center gap-1.5 text-xs text-white/50 hover:text-white transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Back to Trends Explorer</span>
        </button>

        {error ? (
          <GlassCard className="p-8 text-center">
            <p className="text-sm text-rose-400">{error}</p>
          </GlassCard>
        ) : loading || !trend ? (
          <GlassCard className="p-8">
            <div className="space-y-3">
              <div className="h-6 w-1/3 rounded bg-white/[0.06] animate-pulse" />
              <div className="h-10 w-2/3 rounded bg-white/[0.06] animate-pulse" />
              <div className="h-4 w-full rounded bg-white/[0.04] animate-pulse" />
            </div>
          </GlassCard>
        ) : (
          <>
            {/* Hero Card */}
            <GlassCard variant="glow" className="p-6 lg:p-8 space-y-6">
              <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                <div className="space-y-2">
                  <div className="flex items-center gap-3 flex-wrap">
                    <span className="text-xs font-mono text-teal-400 uppercase tracking-wider">
                      {trend.category && trend.category.length > 0 ? trend.category.join(", ") : "Uncategorized"}
                    </span>
                    {trend.lifecycle_stage && (
                      <span
                        className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border ${
                          (LIFECYCLE_STYLES[trend.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT).bg
                        } ${(LIFECYCLE_STYLES[trend.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT).text} ${
                          (LIFECYCLE_STYLES[trend.lifecycle_stage] || LIFECYCLE_STYLES.DORMANT).border
                        }`}
                      >
                        {trend.lifecycle_stage}
                      </span>
                    )}
                    <StatusBadge
                      label={
                        hasCatalogMatch && hasIndustryIdeaMatch
                          ? "Catalog + industry match"
                          : hasCatalogMatch
                          ? "Catalog match"
                          : hasIndustryIdeaMatch
                          ? "Industry idea match"
                          : "No product match"
                      }
                      variant={hasCatalogMatch ? "emerald" : hasIndustryIdeaMatch ? "indigo" : "neutral"}
                    />
                    {trend.classification_needs_review && (
                      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-mono font-medium border bg-amber-500/15 text-amber-400 border-amber-500/30">
                        <AlertTriangle className="h-3 w-3" />
                        Needs review
                      </span>
                    )}
                  </div>
                  <h1 className="text-2xl lg:text-4xl font-extrabold tracking-tight text-white">
                    {trend.name}
                  </h1>
                  {trend.trend_type && trend.trend_type.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {trend.trend_type.map((t) => (
                        <span
                          key={t}
                          className="text-[11px] font-mono px-2 py-0.5 rounded bg-white/[0.04] border border-white/[0.06] text-white/60"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  )}
                  {trend.aliases && trend.aliases.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      <span className="text-[11px] text-white/40 font-mono">Also known as:</span>
                      {trend.aliases.map((alias) => (
                        <span
                          key={alias}
                          className="text-[11px] font-mono px-2 py-0.5 rounded-full bg-white/[0.03] border border-white/[0.06] text-white/50"
                        >
                          {alias}
                        </span>
                      ))}
                    </div>
                  )}
                  {trend.merged_into_id && (
                    <p className="text-xs text-amber-400">
                      This trend has been merged into{" "}
                      <Link href={`/trends/${trend.merged_into_id}`} className="underline hover:text-amber-300">
                        another trend
                      </Link>
                      .
                    </p>
                  )}
                </div>

                <div className="flex items-center gap-4 shrink-0">
                  <div className="rounded-2xl bg-black/40 border border-white/[0.08] p-4 text-center min-w-[120px]">
                    <div className="text-[11px] font-mono text-white/40 uppercase">Trend Strength</div>
                    <div className="text-3xl font-mono font-extrabold text-teal-400 mt-1">
                      {trend.trend_strength === null ? "—" : formatNumber(trend.trend_strength)}
                      {trend.trend_strength !== null && <span className="text-xs text-white/40">/100</span>}
                    </div>
                  </div>
                  <div className="rounded-2xl bg-black/40 border border-white/[0.08] p-4 text-center min-w-[120px]">
                    <div className="text-[11px] font-mono text-white/40 uppercase">Confidence</div>
                    <div className="text-3xl font-mono font-extrabold text-emerald-400 mt-1">
                      {trend.classification_confidence === null
                        ? "—"
                        : `${Math.round(trend.classification_confidence * 100)}%`}
                    </div>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-2 border-t border-white/[0.08]">
                <div className="text-xs">
                  <div className="text-white/40 font-mono uppercase text-[10px]">Status</div>
                  <div className="text-white/80 font-mono mt-0.5">{trend.status}</div>
                </div>
                <div className="text-xs">
                  <div className="text-white/40 font-mono uppercase text-[10px]">Sources</div>
                  <div className="text-white/80 font-mono mt-0.5">{formatNumber(trend.source_count)}</div>
                </div>
                <div className="text-xs">
                  <div className="text-white/40 font-mono uppercase text-[10px]">Signals</div>
                  <div className="text-white/80 font-mono mt-0.5">{formatNumber(trend.signal_count)}</div>
                </div>
                <div className="text-xs">
                  <div className="text-white/40 font-mono uppercase text-[10px]">Total Engagement</div>
                  <div className="text-white/80 font-mono mt-0.5">{formatNumber(trend.total_engagement)}</div>
                </div>
              </div>
            </GlassCard>

            {/* Signals Timeline & Linked Products */}
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              {/* Timeline */}
              <GlassCard className="lg:col-span-2 p-6">
                <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08] mb-6">
                  <Radio className="h-4 w-4 text-teal-400" />
                  <h3 className="text-base font-semibold text-white">Ingestion Signal Evidence Trail</h3>
                </div>
                {trend.signals.length === 0 ? (
                  <p className="text-sm text-white/40 text-center py-8">No signals captured yet.</p>
                ) : (
                  <div>
                    {trend.signals.map((sig, idx) => {
                      const href = safeExternalUrl(sig.url);
                      const when = sig.published_at ?? sig.ingested_at;
                      const tags = [
                        ...(sig.query ? [`query: ${sig.query}`] : []),
                        ...Object.entries(sig.metrics ?? {}).map(([k, v]) => `${k}: ${formatNumber(v)}`),
                        ...(sig.language ? [sig.language] : []),
                      ];
                      return (
                        <TimelineItem
                          key={sig.id}
                          title={sig.source}
                          badge={
                            href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer nofollow"
                                className="inline-flex items-center gap-1 text-[11px] text-teal-300 hover:text-teal-200"
                              >
                                View post <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : undefined
                          }
                          timestamp={[
                            when ? `${sig.published_at ? "posted" : "seen"} ${new Date(when).toLocaleDateString()}` : null,
                            sig.engagement !== null ? `${formatNumber(sig.engagement)} engagement` : "engagement n/a",
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                          description={sig.raw_text}
                          tags={tags.length ? tags : undefined}
                          isLast={idx === trend.signals.length - 1}
                        />
                      );
                    })}
                  </div>
                )}
              </GlassCard>

              {/* Linked Products */}
              <GlassCard className="p-6">
                <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08] mb-4">
                  <Package className="h-4 w-4 text-indigo-400" />
                  <h3 className="text-base font-semibold text-white">Matched Products</h3>
                </div>

                {trend.mapped_products.length === 0 ? (
                  <p className="text-sm text-white/40 text-center py-8">No direct product matches yet.</p>
                ) : (
                  <div className="space-y-3">
                    {trend.mapped_products.map((prod) => {
                      const card = (
                        <>
                          <div className="flex justify-between items-start">
                            <span className="font-semibold text-xs text-white">{prod.product_name}</span>
                            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-white/[0.04] text-white/60">
                              {Math.round(prod.match_score * 100)}% match
                            </span>
                          </div>
                          {!prod.in_catalogue && (
                            <p className="text-[11px] text-amber-300/80">
                              Market idea from your industries: you don&apos;t sell this yet.
                            </p>
                          )}
                        </>
                      );
                      const box = "block p-3.5 rounded-xl bg-white/[0.02] border border-white/[0.06] space-y-2";
                      return prod.in_catalogue ? (
                        <Link key={prod.product_id} href={`/products/${prod.product_id}`} className={`${box} hover:bg-white/[0.04] transition-all`}>
                          {card}
                        </Link>
                      ) : (
                        <div key={prod.product_id} className={box}>{card}</div>
                      );
                    })}
                  </div>
                )}

                <Link
                  href="/catalog"
                  className="w-full flex items-center justify-center gap-1.5 py-2 mt-4 rounded-xl bg-white/[0.02] border border-white/[0.06] text-xs text-white/60 hover:text-white transition-all"
                >
                  <span>View Product Catalog</span>
                </Link>
              </GlassCard>
            </div>

            <GlassCard className="p-6 flex items-center justify-between gap-4">
              <p className="text-xs text-white/60">
                Track and act on this trend from the Opportunities workspace.
              </p>
              <Link
                href="/opportunities"
                className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-xs font-medium text-white transition-all shrink-0"
              >
                <span>Manage in Opportunities</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </Link>
            </GlassCard>
          </>
        )}
      </div>
    </AppShell>
  );
}
