"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AlertHistoryItem, listAlertHistory, listOpportunities, OpportunitySummary } from "@/lib/api";
import { getSession, Session } from "@/lib/session";
import { actionBadgeClass, card, formatAction, skeleton } from "@/lib/styles";

const ACTIONS = ["ACT_NOW", "TEST", "MARKET", "MONITOR", "IGNORE"] as const;

/** §27.7 Dashboard (Home) — "Top Relevant Trends This Week" cards +
 * an Opportunity-distribution chart. There's no actual "This Week" time
 * window in the API yet (opportunities aren't filtered by created_at
 * here) — every active, non-IGNORE opportunity sorted by Opportunity
 * desc, same set /trends/relevant shows, just capped to 3 cards for the
 * home screen per the wireframe. [NOT YET IMPLEMENTED]: a true weekly
 * window once there's enough history to make one meaningful.
 */
export default function DashboardPage() {
  const router = useRouter();
  const [session, setSessionState] = useState<Session | null>(null);
  const [top, setTop] = useState<OpportunitySummary[]>([]);
  const [all, setAll] = useState<OpportunitySummary[]>([]);
  const [alertCount, setAlertCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const s = getSession();
    if (!s) {
      router.push("/login");
      return;
    }
    setSessionState(s);
    Promise.all([
      listOpportunities(s.accessToken, { top: true, limit: 3 }),
      listOpportunities(s.accessToken, { top: true, limit: 100 }),
      listAlertHistory(s.accessToken),
    ])
      .then(([topRows, allRows, history]: [OpportunitySummary[], OpportunitySummary[], AlertHistoryItem[]]) => {
        setTop(topRows);
        setAll(allRows);
        // "Alerts bell: N" (§27.7 header) — no read/unread tracking exists
        // yet, so this is a count of everything in alert_history, not
        // "unseen" alerts specifically. Documented rather than faked.
        setAlertCount(history.length);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load dashboard"))
      .finally(() => setLoading(false));
  }, [router]);

  if (!session) return null;

  const distribution = ACTIONS.map((action) => ({
    action,
    count: all.filter((o) => o.action === action).length,
  }));
  const maxCount = Math.max(1, ...distribution.map((d) => d.count));

  return (
    <main className="mx-auto max-w-5xl px-6 py-16">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Dashboard</h1>
        <Link href="/alerts" className="flex items-center gap-1.5 text-sm text-neutral-600 hover:text-neutral-900">
          <span aria-hidden>🔔</span> Alerts{alertCount > 0 && <span className="font-medium">: {alertCount}</span>}
        </Link>
      </div>

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}

      <section className="mt-6">
        <h2 className="text-sm font-medium text-neutral-700">Top Relevant Trends This Week</h2>
        {loading ? (
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className={`${skeleton} h-28`} />
            ))}
          </div>
        ) : top.length === 0 ? (
          <p className="mt-3 text-sm text-neutral-500">
            No opportunities yet — check back after your first detection cycle.
          </p>
        ) : (
          <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {top.map((o) => (
              <Link key={o.id} href={`/opportunities/${o.id}`} className={`${card} block hover:border-neutral-400`}>
                <p className="font-medium">{o.trend_name}</p>
                <p className="mt-2 text-sm text-neutral-500">
                  Opp: {o.opportunity !== null ? Math.round(o.opportunity) : "—"}
                </p>
                <span className={`${actionBadgeClass(o.action)} mt-2 inline-block`}>{formatAction(o.action)}</span>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section className="mt-8">
        <h2 className="text-sm font-medium text-neutral-700">Opportunity distribution</h2>
        {!loading && (
          <div className={`${card} mt-3 space-y-2`}>
            {distribution.map((d) => (
              <div key={d.action} className="flex items-center gap-3 text-sm">
                <span className="w-20 shrink-0 text-neutral-600">{formatAction(d.action)}</span>
                <div className="h-4 flex-1 rounded bg-neutral-100">
                  <div
                    className="h-4 rounded bg-neutral-700"
                    style={{ width: `${(d.count / maxCount) * 100}%` }}
                  />
                </div>
                <span className="w-6 shrink-0 text-right text-neutral-500">{d.count}</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="mt-8 flex gap-3 text-sm">
        <Link href="/trends" className="underline">
          All Trends
        </Link>
        <Link href="/trends/relevant" className="underline">
          Relevant Trends
        </Link>
        <Link href="/catalog" className="underline">
          Products
        </Link>
        <Link href="/alerts" className="underline">
          Alerts
        </Link>
      </div>
    </main>
  );
}
