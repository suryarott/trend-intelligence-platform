"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  actOnOpportunity,
  dismissOpportunity,
  getOpportunity,
  getOpportunityPurchaseRecommendation,
  getRelevantTrends,
  OpportunityDetail,
  PurchaseRecommendation,
  RelevantTrend,
} from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { actionBadgeClass, button, buttonSecondary, card, errorText, formatAction, riskBadgeClass } from "@/lib/styles";

/** §27.11 Opportunity Detail — score breakdown, generated explanation,
 * suggested next step, and the act/dismiss actions.
 *
 * The wireframe's bar chart is literally "Strength/Relevance/Timing", but
 * §20's timing_multiplier is a transient factor inside score_opportunities
 * — it's baked into the final Opportunity number, never persisted as its
 * own column, so there's nothing numeric to expose for a third bar
 * without another migration. Shown instead: Strength/Relevance/Opportunity
 * as real bars, with lifecycle stage labeled next to Opportunity as the
 * qualitative stand-in for "timing" the wireframe is pointing at.
 */
export default function OpportunityDetailPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const [session, setSessionState] = useState<Session | null>(null);
  const [opp, setOpp] = useState<OpportunityDetail | null>(null);
  const [relevance, setRelevance] = useState<RelevantTrend | null>(null);
  const [purchaseRec, setPurchaseRec] = useState<PurchaseRecommendation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const load = useCallback(
    async (token: string) => {
      setLoading(true);
      setError(null);
      try {
        const detail = await getOpportunity(token, params.id);
        setOpp(detail);
        const relevantRows = await getRelevantTrends(token);
        setRelevance(relevantRows.find((r) => r.opportunity_id === params.id) ?? null);
        // Addendum §42.5 — null (not an error) when no mapped product has
        // inventory data yet.
        setPurchaseRec(await getOpportunityPurchaseRecommendation(token, params.id));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load opportunity");
      } finally {
        setLoading(false);
      }
    },
    [params.id],
  );

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    load(s.accessToken);
  }, [router, load]);

  async function handleAct() {
    if (!session) return;
    setPending(true);
    try {
      await actOnOpportunity(session.accessToken, params.id);
      await load(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to act on opportunity");
    } finally {
      setPending(false);
    }
  }

  async function handleDismiss() {
    if (!session) return;
    setPending(true);
    try {
      await dismissOpportunity(session.accessToken, params.id);
      await load(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to dismiss opportunity");
    } finally {
      setPending(false);
    }
  }

  function handleExport() {
    if (!opp) return;
    const payload = JSON.stringify(opp, null, 2);
    navigator.clipboard?.writeText(payload).catch(() => {});
  }

  if (!session) return null;
  if (loading) return <main className="mx-auto max-w-2xl px-6 py-16 text-sm text-neutral-500">Loading...</main>;
  if (!opp) return <main className="mx-auto max-w-2xl px-6 py-16 text-sm text-red-600">{error ?? "Opportunity not found"}</main>;

  const firstProduct = opp.explanation?.affected_products?.[0];
  const title = firstProduct ? `${opp.trend_name} x ${firstProduct}` : opp.trend_name;

  return (
    <main className="mx-auto max-w-2xl px-6 py-16">
      <Link href="/trends/relevant" className="text-sm text-neutral-500 hover:underline">
        &lt; Back
      </Link>
      <h1 className="mt-3 text-2xl font-semibold">Opportunity: {title}</h1>
      <div className="mt-2 flex items-center gap-2">
        <span className={actionBadgeClass(opp.action)}>{formatAction(opp.action)}</span>
        {opp.status !== "active" && (
          <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs text-neutral-500">{opp.status}</span>
        )}
      </div>

      {error && <p className={`${errorText} mt-4`}>{error}</p>}

      {relevance && (
        <section className={`${card} mt-6`}>
          <h2 className="text-sm font-medium text-neutral-700">
            Score breakdown{opp.lifecycle_stage ? ` (lifecycle: ${opp.lifecycle_stage})` : ""}
          </h2>
          <div className="mt-3 space-y-2">
            {[
              { label: "Strength", value: relevance.trend_strength },
              { label: "Relevance", value: relevance.client_relevance },
              { label: "Opportunity", value: relevance.opportunity ?? 0 },
            ].map((bar) => (
              <div key={bar.label} className="flex items-center gap-3 text-sm">
                <span className="w-24 shrink-0 text-neutral-600">{bar.label}</span>
                <div className="h-4 flex-1 rounded bg-neutral-100">
                  <div className="h-4 rounded bg-neutral-700" style={{ width: `${Math.min(100, bar.value)}%` }} />
                </div>
                <span className="w-8 shrink-0 text-right text-neutral-500">{Math.round(bar.value)}</span>
              </div>
            ))}
          </div>
        </section>
      )}

      {purchaseRec && (
        <section className={`${card} mt-4`}>
          <h2 className="text-sm font-medium text-neutral-700">Recommended purchase quantity</h2>
          <div className="mt-3 flex items-center gap-3">
            <span className="text-lg font-semibold text-neutral-900">{purchaseRec.recommended_qty} units</span>
            <span className={riskBadgeClass(purchaseRec.risk_level)}>{purchaseRec.risk_level}</span>
            {!purchaseRec.trend_driven && (
              <span className="text-xs text-neutral-400">routine reorder — not trend-driven</span>
            )}
          </div>
          <p className="mt-2 text-sm text-neutral-600">
            Projected demand of {purchaseRec.projected_demand_units} units plus {purchaseRec.safety_stock_units} units
            of safety stock over the trend window, MOQ-rounded (§42.2/BR-020).
          </p>
        </section>
      )}

      {opp.explanation && (
        <>
          <section className={`${card} mt-4`}>
            <h2 className="text-sm font-medium text-neutral-700">Why this matched</h2>
            <p className="mt-2 text-sm text-neutral-700">{opp.explanation.why_matched}</p>
          </section>

          <section className={`${card} mt-4`}>
            <h2 className="text-sm font-medium text-neutral-700">Suggested next step</h2>
            <p className="mt-2 text-sm text-neutral-700">&ldquo;{opp.explanation.suggested_next_step}&rdquo;</p>
          </section>
        </>
      )}

      <div className="mt-6 flex flex-wrap gap-2">
        <button className={button} disabled={pending} onClick={handleAct}>
          Mark Acting On This
        </button>
        <button className={buttonSecondary} disabled={pending} onClick={handleDismiss}>
          Not Relevant
        </button>
        <button className={buttonSecondary} onClick={handleExport}>
          Export
        </button>
      </div>
    </main>
  );
}
