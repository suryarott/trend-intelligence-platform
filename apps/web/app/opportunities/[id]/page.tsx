"use client";

import React, { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ArrowLeft,
  AlertTriangle,
  FileCheck,
  ExternalLink,
  ChevronRight,
  Package,
} from "lucide-react";
import {
  ApiError,
  getOpportunity,
  getOpportunityPurchaseRecommendation,
  getOpportunityFeedback,
  submitOpportunityFeedback,
  actOnOpportunity,
  dismissOpportunity,
  OpportunityDetail,
  PurchaseRecommendation,
  OpportunityFeedback,
} from "@/lib/api";
import { ACTION_STYLES, formatAction, formatPercent } from "@/lib/utils";
import { useRequireSession } from "@/lib/session";

// The API client's OpportunityExplanation.affected_products is typed as
// string[], but the real backend returns objects ({product_id, ...}) — see
// task contract. We can't touch lib/api.ts, so we widen locally to the true
// runtime shape rather than trusting the (incorrect) declared element type.
type AffectedProduct = { product_id: string; product_name?: string; in_catalogue?: boolean; [key: string]: unknown };

function isUrl(value: string): boolean {
  try {
    const u = new URL(value);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

function statusBadgeVariant(status: string): "emerald" | "rose" | "neutral" {
  if (status === "acted") return "emerald";
  if (status === "dismissed") return "rose";
  return "neutral";
}

export default function OpportunityDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const resolvedParams = use(params);
  const router = useRouter();
  const { session, ready } = useRequireSession();

  const [opportunity, setOpportunity] = useState<OpportunityDetail | null>(null);
  const [purchaseRec, setPurchaseRec] = useState<PurchaseRecommendation | null>(null);
  const [feedback, setFeedback] = useState<OpportunityFeedback | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionPending, setActionPending] = useState(false);
  const [feedbackPending, setFeedbackPending] = useState(false);

  const load = useCallback(async () => {
    if (!session) return;
    setLoading(true);
    setError(null);
    try {
      const [detail, rec, fb] = await Promise.all([
        getOpportunity(session.accessToken, resolvedParams.id),
        getOpportunityPurchaseRecommendation(session.accessToken, resolvedParams.id).catch(() => null),
        getOpportunityFeedback(session.accessToken, resolvedParams.id).catch(() => null),
      ]);
      setOpportunity(detail);
      setPurchaseRec(rec);
      setFeedback(fb);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load opportunity.");
    } finally {
      setLoading(false);
    }
  }, [session, resolvedParams.id]);

  useEffect(() => {
    if (!ready || !session) return;
    load();
  }, [ready, session, load]);

  if (!ready) return null;

  const handleAct = async () => {
    if (!session || !opportunity) return;
    setActionPending(true);
    try {
      const updated = await actOnOpportunity(session.accessToken, opportunity.id);
      setOpportunity({ ...opportunity, ...updated });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to act on opportunity.");
    } finally {
      setActionPending(false);
    }
  };

  const handleDismiss = async () => {
    if (!session || !opportunity) return;
    setActionPending(true);
    try {
      const updated = await dismissOpportunity(session.accessToken, opportunity.id);
      setOpportunity({ ...opportunity, ...updated });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dismiss opportunity.");
    } finally {
      setActionPending(false);
    }
  };

  const handleFeedback = async (rating: "accurate" | "inaccurate") => {
    if (!session || !opportunity) return;
    setFeedbackPending(true);
    try {
      const updated = await submitOpportunityFeedback(session.accessToken, opportunity.id, rating);
      setFeedback(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit feedback.");
    } finally {
      setFeedbackPending(false);
    }
  };

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <button
          onClick={() => router.back()}
          className="flex items-center gap-1.5 text-xs text-white/50 hover:text-white transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Back to Opportunities Kanban</span>
        </button>

        {error && (
          <div className="rounded-xl bg-rose-500/10 border border-rose-500/25 px-4 py-3 text-sm text-rose-300">
            {error}
          </div>
        )}

        {loading ? (
          <div className="space-y-6">
            <div className="h-40 rounded-2xl bg-white/[0.02] border border-white/[0.06] animate-pulse" />
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
              <div className="lg:col-span-2 h-64 rounded-2xl bg-white/[0.02] border border-white/[0.06] animate-pulse" />
              <div className="h-64 rounded-2xl bg-white/[0.02] border border-white/[0.06] animate-pulse" />
            </div>
          </div>
        ) : !opportunity ? (
          <div className="rounded-xl bg-white/[0.02] border border-white/[0.06] px-4 py-8 text-center text-sm text-white/50">
            Opportunity not found.
          </div>
        ) : (
          <>
            {(() => {
              const actionStyle = ACTION_STYLES[opportunity.action] ?? ACTION_STYLES.IGNORE;
              const explanation = opportunity.explanation;
              const affectedProducts = (explanation?.affected_products ?? []) as unknown as AffectedProduct[];

              return (
                <>
                  {/* Hero */}
                  <GlassCard variant="glow" className="p-6 lg:p-8 space-y-6">
                    <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                      <div className="space-y-2">
                        <div className="flex items-center gap-3">
                          <span
                            className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-mono font-bold border ${actionStyle.bg} ${actionStyle.text} ${actionStyle.border}`}
                          >
                            {formatAction(opportunity.action)}
                          </span>
                          <StatusBadge
                            label={
                              opportunity.status === "active"
                                ? "Active"
                                : opportunity.status === "acted"
                                ? "Acted"
                                : "Dismissed"
                            }
                            variant={statusBadgeVariant(opportunity.status)}
                          />
                        </div>
                        <h1 className="text-2xl lg:text-4xl font-extrabold text-white">
                          {opportunity.trend_name}
                        </h1>
                        <p className="text-sm text-white/70 max-w-3xl leading-relaxed">
                          {explanation?.why_matched ?? "No rationale has been generated for this opportunity yet."}
                        </p>
                      </div>

                      <div className="flex items-center gap-4 shrink-0">
                        <div className="rounded-2xl bg-black/40 border border-white/[0.08] p-4 text-center min-w-[130px]">
                          <div className="text-[11px] font-mono text-white/40 uppercase">Opportunity</div>
                          <div className="text-3xl font-mono font-extrabold text-teal-400 mt-1">
                            {opportunity.opportunity !== null ? `${Math.round(opportunity.opportunity)}/100` : "—"}
                          </div>
                          {opportunity.confidence !== null && (
                            <div className="text-[11px] font-mono text-white/40 mt-1">
                              Confidence {formatPercent(opportunity.confidence)}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>

                    {opportunity.status === "active" ? (
                      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2 border-t border-white/[0.06]">
                        <div className="flex items-center gap-3">
                          <button
                            disabled={actionPending}
                            onClick={handleAct}
                            title="Mark this opportunity as accepted and actively in execution"
                            className="px-4 py-2 rounded-xl bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-xs font-semibold hover:bg-emerald-500/25 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            Act on Opportunity
                          </button>
                          <button
                            disabled={actionPending}
                            onClick={handleDismiss}
                            title="Dismiss this recommendation"
                            className="px-4 py-2 rounded-xl bg-white/[0.04] text-white/60 border border-white/[0.1] text-xs font-semibold hover:bg-white/[0.08] transition-all disabled:opacity-40 disabled:cursor-not-allowed"
                          >
                            Dismiss
                          </button>
                        </div>
                        <p className="text-[11px] text-white/40">
                          Clicking <strong>Act</strong> confirms your team is executing on this recommendation (testing supply, launching a campaign, or stocking).
                        </p>
                      </div>
                    ) : opportunity.status === "acted" ? (
                      <div className="flex items-center gap-2 pt-2 border-t border-white/[0.06] text-xs text-emerald-300/80">
                        <span className="h-2 w-2 rounded-full bg-emerald-400" />
                        <span>This opportunity is marked as <strong>Acted</strong>: accepted into your team&apos;s execution workflow.</span>
                      </div>
                    ) : null}

                    <div className="flex flex-col sm:flex-row sm:items-center gap-3 pt-4 border-t border-white/[0.06]">
                      <span className="text-xs text-white/50">
                        In hindsight, was this recommendation accurate?
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          disabled={feedbackPending}
                          onClick={() => handleFeedback("accurate")}
                          className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all disabled:opacity-40 disabled:cursor-not-allowed ${
                            feedback?.rating === "accurate"
                              ? "bg-emerald-500/25 text-emerald-300 border-emerald-500/40"
                              : "bg-white/[0.04] text-white/60 border-white/[0.1] hover:bg-white/[0.08]"
                          }`}
                        >
                          Accurate
                        </button>
                        <button
                          disabled={feedbackPending}
                          onClick={() => handleFeedback("inaccurate")}
                          className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all disabled:opacity-40 disabled:cursor-not-allowed ${
                            feedback?.rating === "inaccurate"
                              ? "bg-rose-500/25 text-rose-300 border-rose-500/40"
                              : "bg-white/[0.04] text-white/60 border-white/[0.1] hover:bg-white/[0.08]"
                          }`}
                        >
                          Not Accurate
                        </button>
                      </div>
                      {feedback && (
                        <span className="text-[11px] text-white/40">
                          Feedback recorded {new Date(feedback.submitted_at).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                  </GlassCard>

                  {/* Content Details Grid */}
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    {/* Explanation / evidence */}
                    <GlassCard className="lg:col-span-2 p-6 space-y-6">
                      <div className="flex items-center gap-2.5 pb-4 border-b border-white/[0.08]">
                        <FileCheck className="h-5 w-5 text-teal-400" />
                        <h3 className="text-base font-semibold text-white">Explanation</h3>
                      </div>

                      {!explanation ? (
                        <div className="rounded-xl border border-dashed border-white/[0.1] px-4 py-8 text-center text-sm text-white/40">
                          This opportunity has not been explained yet.
                        </div>
                      ) : (
                        <div className="space-y-6">
                          {explanation.suggested_next_step && (
                            <div className="rounded-xl bg-teal-500/10 border border-teal-500/20 p-4 space-y-1">
                              <div className="text-xs font-bold uppercase tracking-wider text-teal-400">
                                Suggested Next Step
                              </div>
                              <p className="text-xs text-white/70 leading-relaxed">
                                {explanation.suggested_next_step}
                              </p>
                            </div>
                          )}

                          {explanation.affected_products && affectedProducts.length > 0 && (
                            <div className="space-y-2">
                              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-white/50">
                                <Package className="h-3.5 w-3.5" />
                                <span>Affected Products</span>
                              </div>
                              <div className="flex flex-wrap gap-2">
                                {affectedProducts.map((p) =>
                                  p.in_catalogue === false ? (
                                    <span
                                      key={p.product_id}
                                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-500/10 border border-amber-500/25 text-xs text-amber-200"
                                    >
                                      {p.product_name ?? p.product_id}
                                      <span className="text-[10px] text-amber-300/70">market idea, not in your catalogue</span>
                                    </span>
                                  ) : (
                                    <Link
                                      key={p.product_id}
                                      href={`/products/${p.product_id}`}
                                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/[0.04] border border-white/[0.08] text-xs text-white/70 hover:text-teal-300 hover:border-teal-500/30 transition-colors"
                                    >
                                      {p.product_name ?? p.product_id}
                                      <ChevronRight className="h-3 w-3" />
                                    </Link>
                                  ),
                                )}
                              </div>
                            </div>
                          )}

                          {explanation.evidence_links && explanation.evidence_links.length > 0 && (
                            <div className="space-y-2">
                              <div className="text-xs font-bold uppercase tracking-wider text-white/50">
                                Evidence
                              </div>
                              <div className="space-y-1.5">
                                {explanation.evidence_links.map((link, idx) =>
                                  isUrl(link) ? (
                                    <a
                                      key={idx}
                                      href={link}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="flex items-center gap-1.5 text-xs text-teal-400 hover:text-teal-300 transition-colors break-all"
                                    >
                                      <ExternalLink className="h-3.5 w-3.5 shrink-0" />
                                      <span>{link}</span>
                                    </a>
                                  ) : (
                                    <p key={idx} className="text-xs text-white/60 leading-relaxed">
                                      {link}
                                    </p>
                                  )
                                )}
                              </div>
                            </div>
                          )}

                          {/* Risk Assessment */}
                          {explanation.risks && explanation.risks.length > 0 && (
                            <div className="rounded-xl bg-amber-500/10 border border-amber-500/20 p-4 space-y-2">
                              <div className="flex items-center gap-2 text-amber-400 text-xs font-bold uppercase tracking-wider">
                                <AlertTriangle className="h-4 w-4" />
                                <span>AI Risk Assessment</span>
                              </div>
                              <ul className="space-y-1 list-disc list-inside">
                                {explanation.risks.map((risk, idx) => (
                                  <li key={idx} className="text-xs text-white/70 leading-relaxed">
                                    {risk}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </div>
                      )}
                    </GlassCard>

                    {/* Purchase Recommendation Card */}
                    <GlassCard className="p-6 flex flex-col justify-between space-y-6">
                      <div className="space-y-4">
                        <h3 className="text-sm font-semibold uppercase tracking-wider text-white/80">
                          Purchase Recommendation
                        </h3>

                        {!purchaseRec ? (
                          <p className="text-xs text-white/40">
                            No purchase recommendation has been computed yet for this opportunity.
                          </p>
                        ) : (
                          <div className="space-y-3">
                            <div className="flex items-center justify-between">
                              <span className="text-xs text-white/50">Risk Level</span>
                              <StatusBadge
                                label={purchaseRec.risk_level}
                                variant={
                                  purchaseRec.risk_level === "CRITICAL"
                                    ? "rose"
                                    : purchaseRec.risk_level === "WARNING"
                                    ? "amber"
                                    : "emerald"
                                }
                              />
                            </div>
                            <div className="flex items-center justify-between text-xs">
                              <span className="text-white/50">Recommended Qty</span>
                              <span className="font-mono text-white">{purchaseRec.recommended_qty}</span>
                            </div>
                            <div className="flex items-center justify-between text-xs">
                              <span className="text-white/50">Projected Demand</span>
                              <span className="font-mono text-white">{purchaseRec.projected_demand_units}</span>
                            </div>
                            <div className="flex items-center justify-between text-xs">
                              <span className="text-white/50">Safety Stock</span>
                              <span className="font-mono text-white">{purchaseRec.safety_stock_units}</span>
                            </div>
                            <div className="flex items-center justify-between text-xs">
                              <span className="text-white/50">Demand Uplift</span>
                              <span className="font-mono text-white">
                                {purchaseRec.demand_uplift_multiplier.toFixed(2)}x
                              </span>
                            </div>
                            <Link
                              href={`/products/${purchaseRec.product_id}`}
                              className="w-full flex items-center justify-center gap-2 py-2 rounded-xl bg-white/[0.04] text-white/70 border border-white/[0.1] text-xs font-semibold hover:bg-white/[0.08] transition-all"
                            >
                              <span>View Product</span>
                              <ChevronRight className="h-3.5 w-3.5" />
                            </Link>
                          </div>
                        )}
                      </div>

                      <Link
                        href={`/trends/${opportunity.trend_id}`}
                        className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl bg-teal-500/20 text-teal-300 border border-teal-500/30 text-xs font-semibold hover:bg-teal-500/30 transition-all"
                      >
                        <span>View Source Trend Cluster</span>
                        <ChevronRight className="h-4 w-4" />
                      </Link>
                    </GlassCard>
                  </div>
                </>
              );
            })()}
          </>
        )}
      </div>
    </AppShell>
  );
}
