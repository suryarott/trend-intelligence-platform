"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { getRelevantTrends, RelevantTrend } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { actionBadgeClass, formatAction, input, label, skeleton } from "@/lib/styles";

const ACTIONS = ["ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"];
const LIFECYCLE_STAGES = ["EMERGING", "ACCELERATING", "PEAK", "DECLINING", "DORMANT"];

/** §27.9 Relevant Trends — one card per trend this org has an active
 * (non-dismissed) Opportunity for, sorted by Opportunity desc, with the
 * Action/Lifecycle filters the wireframe specifies. */
export default function RelevantTrendsPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [rows, setRows] = useState<RelevantTrend[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [action, setAction] = useState("");
  const [lifecycleStage, setLifecycleStage] = useState("");

  async function refresh(token: string, a: string, l: string) {
    const data = await getRelevantTrends(token, { action: a || undefined, lifecycle_stage: l || undefined });
    setRows(data);
  }

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    refresh(s.accessToken, "", "")
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load relevant trends"))
      .finally(() => setLoading(false));
  }, [router]);

  async function applyFilters(a: string, l: string) {
    if (!session) return;
    setAction(a);
    setLifecycleStage(l);
    setLoading(true);
    setError(null);
    try {
      await refresh(session.accessToken, a, l);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load relevant trends");
    } finally {
      setLoading(false);
    }
  }

  if (!session) return null;

  return (
    <main className="mx-auto max-w-3xl px-6 py-16">
      <h1 className="text-2xl font-semibold">Relevant Trends</h1>
      <p className="mt-1 text-sm text-neutral-500">Sorted by Opportunity, highest first.</p>

      <div className="mt-6 flex flex-wrap items-end gap-3">
        <div>
          <label className={label} htmlFor="action-filter">
            Action
          </label>
          <select
            id="action-filter"
            className={input}
            value={action}
            onChange={(e) => applyFilters(e.target.value, lifecycleStage)}
          >
            <option value="">Any</option>
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {formatAction(a)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className={label} htmlFor="lifecycle-filter">
            Lifecycle
          </label>
          <select
            id="lifecycle-filter"
            className={input}
            value={lifecycleStage}
            onChange={(e) => applyFilters(action, e.target.value)}
          >
            <option value="">Any</option>
            {LIFECYCLE_STAGES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      <div className="mt-6 space-y-3">
        {loading ? (
          [0, 1, 2].map((i) => <div key={i} className={`${skeleton} h-20`} />)
        ) : rows.length === 0 ? (
          <p className="text-sm text-neutral-500">No relevant trends match your filters.</p>
        ) : (
          rows.map((r) => (
            <Link
              key={r.trend_id}
              href={`/trends/${r.trend_id}`}
              className="flex items-center justify-between rounded-lg border border-neutral-200 bg-white p-4 hover:border-neutral-400"
            >
              <div>
                <p className="font-medium">{r.trend_name}</p>
                {r.lifecycle_stage && <p className="mt-1 text-xs text-neutral-500">{r.lifecycle_stage}</p>}
              </div>
              <div className="flex items-center gap-3">
                <span className="text-sm text-neutral-500">
                  Opp {r.opportunity !== null ? Math.round(r.opportunity) : "—"}
                </span>
                <span className={actionBadgeClass(r.action)}>{formatAction(r.action)}</span>
                <span aria-hidden className="text-neutral-300">
                  &gt;
                </span>
              </div>
            </Link>
          ))
        )}
      </div>
    </main>
  );
}
