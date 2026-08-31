"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  actOnOpportunity,
  dismissOpportunity,
  getOpportunity,
  getRelevantTrends,
  getTrend,
  OpportunityExplanation,
  RelevantTrend,
  TrendDetail,
} from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { actionBadgeClass, button, buttonSecondary, card, formatAction, lifecycleBadgeClass, skeleton } from "@/lib/styles";

/** §27.10 Trend Detail — Scores, Evidence, Affected Products, Risks,
 * Recommended Action. Strength/Relevance/Opportunity/Confidence and the
 * act/dismiss buttons only apply when this org has an active (non-dismissed)
 * Opportunity for the trend — a trend with no product mapping, or one
 * already dismissed, still shows its own fields but skips that section.
 */
export default function TrendDetailPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const [session, setSessionState] = useState<Session | null>(null);
  const [trend, setTrend] = useState<TrendDetail | null>(null);
  const [relevance, setRelevance] = useState<RelevantTrend | null>(null);
  const [explanation, setExplanation] = useState<OpportunityExplanation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionPending, setActionPending] = useState(false);

  const load = useCallback(
    async (token: string) => {
      setLoading(true);
      setError(null);
      try {
        const [trendDetail, relevantRows] = await Promise.all([getTrend(token, params.id), getRelevantTrends(token)]);
        setTrend(trendDetail);
        const match = relevantRows.find((r) => r.trend_id === params.id) ?? null;
        setRelevance(match);
        if (match) {
          const opp = await getOpportunity(token, match.opportunity_id);
          setExplanation(opp.explanation);
        } else {
          setExplanation(null);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Evidence failed to load");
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
    if (!session || !relevance) return;
    setActionPending(true);
    try {
      await actOnOpportunity(session.accessToken, relevance.opportunity_id);
      await load(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update opportunity");
    } finally {
      setActionPending(false);
    }
  }

  async function handleDismiss() {
    if (!session || !relevance) return;
    setActionPending(true);
    try {
      await dismissOpportunity(session.accessToken, relevance.opportunity_id);
      await load(session.accessToken);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update opportunity");
    } finally {
      setActionPending(false);
    }
  }

  if (!session) return null;

  if (loading) {
    return (
      <main className="mx-auto max-w-3xl px-6 py-16">
        <div className={`${skeleton} h-8 w-1/2`} />
        <div className={`${skeleton} mt-4 h-32`} />
      </main>
    );
  }

  if (error && !trend) {
    return (
      <main className="mx-auto max-w-3xl px-6 py-16">
        <Link href="/trends" className="text-sm text-neutral-500 hover:underline">
          &lt; Back
        </Link>
        <p className="mt-6 text-sm text-red-600">Evidence failed to load: {error}</p>
        <button className={`${buttonSecondary} mt-3`} onClick={() => load(session.accessToken)}>
          Retry
        </button>
      </main>
    );
  }

  if (!trend) return null;

  return (
    <main className="mx-auto max-w-3xl px-6 py-16">
      <div className="flex items-center justify-between">
        <Link href="/trends" className="text-sm text-neutral-500 hover:underline">
          &lt; Back
        </Link>
        {trend.lifecycle_stage && <span className={lifecycleBadgeClass(trend.lifecycle_stage)}>{trend.lifecycle_stage}</span>}
      </div>
      <h1 className="mt-3 text-2xl font-semibold">{trend.name}</h1>
      {trend.classification_needs_review && (
        <p className="mt-1 text-xs text-amber-700">Flagged for classification review (low confidence)</p>
      )}

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      {relevance && (
        <section className={`${card} mt-6`}>
          <h2 className="text-sm font-medium text-neutral-700">Scores</h2>
          <div className="mt-2 flex flex-wrap gap-6 text-sm">
            <span>Strength <span className="font-semibold">{Math.round(relevance.trend_strength)}</span></span>
            <span>Relevance <span className="font-semibold">{Math.round(relevance.client_relevance)}</span></span>
            <span>Opportunity <span className="font-semibold">{relevance.opportunity !== null ? Math.round(relevance.opportunity) : "—"}</span></span>
            <span>Confidence <span className="font-semibold">{relevance.confidence !== null ? Math.round(relevance.confidence) : "—"}</span></span>
          </div>
        </section>
      )}

      <section className={`${card} mt-4`}>
        <h2 className="text-sm font-medium text-neutral-700">Evidence</h2>
        {trend.signals.length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">No signals recorded for this trend.</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {trend.signals.map((s) => (
              <li key={s.id} className="text-sm">
                <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs text-neutral-600">{s.source}</span>{" "}
                <span className="text-neutral-700">{s.raw_text}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={`${card} mt-4`}>
        <h2 className="text-sm font-medium text-neutral-700">Affected Products</h2>
        {trend.mapped_products.length === 0 ? (
          <p className="mt-2 text-sm text-neutral-500">No products currently mapped to this trend.</p>
        ) : (
          <ul className="mt-2 flex flex-wrap gap-2">
            {trend.mapped_products.map((p) => (
              <li key={p.product_id}>
                <Link href={`/products/${p.product_id}`} className="rounded-full bg-neutral-100 px-3 py-1 text-sm hover:bg-neutral-200">
                  {p.product_name}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      {explanation && explanation.risks.length > 0 && (
        <section className={`${card} mt-4`}>
          <h2 className="text-sm font-medium text-neutral-700">Risks</h2>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-neutral-700">
            {explanation.risks.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </section>
      )}

      {relevance && (
        <section className={`${card} mt-4 flex flex-wrap items-center gap-3`}>
          <h2 className="text-sm font-medium text-neutral-700">Recommended Action</h2>
          <span className={actionBadgeClass(relevance.action)}>{formatAction(relevance.action)}</span>
          <div className="ml-auto flex gap-2">
            <button className={button} disabled={actionPending} onClick={handleAct}>
              Mark as acted
            </button>
            <button className={buttonSecondary} disabled={actionPending} onClick={handleDismiss}>
              Dismiss
            </button>
          </div>
        </section>
      )}
    </main>
  );
}
